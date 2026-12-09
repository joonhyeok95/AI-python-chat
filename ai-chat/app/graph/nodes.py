"""그래프 노드.

load_context → rewrite ─(잡담)→ chat_reply → persist
                       └→ retrieve → assess ─(모호)→ suggest[HITL] ─(검증 SQL 선택)→ validate
                                            ├(재사용)→ validate                └(다른 질문)→ rewrite
                                            └(생성)→ generate_sql → validate ─(위반)→ generate_sql
                                                                              └→ gate ─(검증 SQL 과 같은 구조·직접 수정)→ execute
                                                                                      └→ approve[HITL] ─(승인)→ execute
                                                                                                       ├(수정)→ validate
                                                                                                       └(반려)→ generate_sql
execute ─(DB 오류)→ generate_sql / → answer → persist
재시도(생성·검사·실행 오류)는 합쳐서 MAX_ATTEMPTS 번까지, 넘으면 give_up → persist
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Literal

from langgraph.types import Command, interrupt

from app import sqlguard
from app.catalog import Catalog
from app.config import Settings
from app.executor import OpsExecutor, SqlExecutionError
from app.graph import prompts
from app.graph.state import ChatState
from app.llm import LLM, LLMError
from app.memory import ChatMemory
from app.schemas import (
    ApprovalChoice, AssessOut, ConversationSummary, RewriteOut, SqlCandidate, SuggestChoice, SummaryOut, Turn,
)
from app.search import Search
from app.store import AppStore

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


@dataclass
class Deps:
    settings: Settings
    llm: LLM
    catalog: Catalog
    search: Search
    executor: OpsExecutor
    store: AppStore
    memory: ChatMemory
    background: ThreadPoolExecutor


def make_nodes(d: Deps) -> dict:
    s = d.settings

    # ------------------------------------------------------------------ 맥락·보완
    def load_context(state: ChatState) -> dict:
        turns, summary = d.memory.load(state["thread_id"])
        return {"recent_turns": [t.model_dump() for t in turns], "summary": summary.model_dump()}

    def rewrite(state: ChatState) -> Command[Literal["retrieve", "chat_reply"]]:
        summary = ConversationSummary.model_validate(state["summary"])
        turns = [Turn.model_validate(t) for t in state["recent_turns"]]
        hints = d.search.glossary_hints(state["question"])
        user = "\n\n".join([
            prompts.context_block(summary, turns),
            "[용어 힌트]\n" + ("\n".join(hints) if hints else "없음"),
            f"[이번 질문]\n{state['question']}",
        ])
        out = d.llm.structured("fast", prompts.REWRITE_SYSTEM, user, RewriteOut)
        if not out.is_data_question:
            return Command(goto="chat_reply", update={"rewritten": out.standalone_question,
                                                      "answer": out.chat_reply or "무엇을 조회할지 알려 주세요."})
        queries = [out.standalone_question, *out.search_queries][:4]
        return Command(goto="retrieve", update={
            "rewritten": out.standalone_question, "search_queries": queries, "assumed_defaults": out.assumed_defaults,
        })

    def chat_reply(state: ChatState) -> dict:
        return {"path": "chat"}

    def retrieve(state: ChatState) -> dict:
        hits = d.search.search_vetted(state["search_queries"], d.catalog.schema_hash, k=3)
        columns = d.search.search_columns(state["search_queries"], k=25)
        return {"vetted_hits": [h.__dict__ for h in hits], "columns": columns}

    def assess(state: ChatState) -> Command[Literal["suggest", "validate", "generate_sql"]]:
        hits = state["vetted_hits"]
        user = "\n\n".join([prompts.vetted_block(hits), f"[질문]\n{state['rewritten']}"])
        out = d.llm.structured("fast", prompts.ASSESS_SYSTEM, user, AssessOut)
        if out.decision == "reuse" and out.reuse_index is not None and 0 <= out.reuse_index < len(hits):
            hit = hits[out.reuse_index]
            return Command(goto="validate", update={
                "path": "reuse", "vetted_id": hit["vetted_id"],
                "candidate": {"sql": hit["sql"], "explanation": f"검증된 질문 '{hit['question']}' 의 SQL 을 그대로 씁니다.",
                              "assumptions": [], "confidence": "high"},
            })
        if out.decision == "ambiguous":
            return Command(goto="suggest", update={"clarify_reason": out.reason,
                                                   "clarifying_options": out.clarifying_options[:3]})
        return Command(goto="generate_sql", update={"path": "adapt" if hits else "generate"})

    # ------------------------------------------------------------------ HITL : 비슷한 질문 제시
    def suggest(state: ChatState) -> Command[Literal["rewrite", "validate", "generate_sql"]]:
        options = [{"kind": "vetted", "vetted_id": h["vetted_id"], "question": h["question"]}
                   for h in state["vetted_hits"]]
        options += [{"kind": "question", "question": q} for q in state.get("clarifying_options") or []]
        options.append({"kind": "proceed", "question": state["rewritten"]})
        raw = interrupt({"type": "suggest", "reason": state.get("clarify_reason"), "question": state["rewritten"],
                         "options": options})
        choice = SuggestChoice.model_validate(raw)
        if choice.kind == "vetted" and choice.vetted_id:
            hit = next((h for h in state["vetted_hits"] if h["vetted_id"] == choice.vetted_id), None)
            if hit:
                return Command(goto="validate", update={
                    "path": "reuse", "vetted_id": hit["vetted_id"], "rewritten": hit["question"],
                    "candidate": {"sql": hit["sql"], "explanation": f"선택한 질문 '{hit['question']}' 의 검증된 SQL 입니다.",
                                  "assumptions": [], "confidence": "high"},
                })
        if choice.kind == "question" and choice.question:
            return Command(goto="rewrite", update={"question": choice.question})
        return Command(goto="generate_sql", update={"path": "generate"})

    # ------------------------------------------------------------------ 생성·검사
    def generate_sql(state: ChatState) -> Command[Literal["validate", "give_up"]]:
        attempts = state.get("attempts", 0) + 1
        if attempts > MAX_ATTEMPTS:
            return Command(goto="give_up", update={"attempts": attempts})
        summary = ConversationSummary.model_validate(state["summary"])
        turns = [Turn.model_validate(t) for t in state["recent_turns"]]
        parts = [
            "[스키마]\n" + d.catalog.render(set(state.get("columns") or [])),
            prompts.vetted_block(state.get("vetted_hits") or []),
            prompts.context_block(summary, turns),
            f"[질문]\n{state['rewritten']}",
        ]
        if state.get("assumed_defaults"):
            parts.append("[기본값으로 채운 조건]\n" + "\n".join(state["assumed_defaults"]))
        if state.get("retry_feedback"):
            parts.append("[이전 시도에서 고칠 점]\n" + state["retry_feedback"])
        try:
            out = d.llm.structured("main", prompts.SQL_SYSTEM, "\n\n".join(parts), SqlCandidate)
        except LLMError as e:
            return Command(goto="give_up", update={"attempts": attempts, "error": str(e)})
        return Command(goto="validate", update={"candidate": out.model_dump(), "attempts": attempts,
                                                "retry_feedback": None})

    def validate(state: ChatState) -> Command[Literal["gate", "generate_sql", "give_up"]]:
        result = sqlguard.check(state["candidate"]["sql"], d.catalog, s.sql_max_rows)
        if not result.ok:
            feedback = "검사 실패:\n- " + "\n- ".join(result.errors)
            if state.get("approval") == "edited":  # 사용자가 직접 고친 SQL 은 사용자에게 다시 묻는다
                return Command(goto="gate", update={"guard_errors": result.errors, "approval": None, "final_sql": None})
            return Command(goto="generate_sql", update={"retry_feedback": feedback, "guard_errors": result.errors})
        try:
            est = d.executor.explain_rows(result.sql)
        except SqlExecutionError as e:
            if state.get("approval") == "edited":
                return Command(goto="gate", update={"guard_errors": [str(e)], "approval": None, "final_sql": None})
            return Command(goto="generate_sql", update={"retry_feedback": f"EXPLAIN 오류: {e}"})
        return Command(goto="gate", update={
            "final_sql": result.sql, "fingerprint": result.fingerprint, "tables": result.tables,
            "est_rows": est, "guard_errors": [],
        })

    def gate(state: ChatState) -> Command[Literal["execute", "approve"]]:
        # 검증 SQL 과 구조가 같으면(값만 다름) 승인 생략. 사용자가 직접 고친 SQL 도 생략
        vetted_fps = {sqlguard.fingerprint(h["sql"]) for h in state.get("vetted_hits") or []}
        if state.get("approval") == "edited" and not state.get("guard_errors"):
            return Command(goto="execute")
        if state.get("fingerprint") in vetted_fps and not state.get("guard_errors"):
            return Command(goto="execute", update={"approval": "auto", "path": "reuse"})
        return Command(goto="approve")

    # ------------------------------------------------------------------ HITL : 질문자 승인
    def approve(state: ChatState) -> Command[Literal["execute", "validate", "generate_sql"]]:
        cand = state["candidate"]
        raw = interrupt({
            "type": "approval", "question": state["rewritten"], "sql": state.get("final_sql") or cand["sql"],
            "explanation": cand["explanation"], "assumptions": cand["assumptions"] + (state.get("assumed_defaults") or []),
            "confidence": cand["confidence"], "est_rows": state.get("est_rows"),
            "warn_large": (state.get("est_rows") or 0) > s.sql_explain_rows_approval,
            "errors": state.get("guard_errors") or [],
        })
        choice = ApprovalChoice.model_validate(raw)
        if choice.action == "approve" and not state.get("guard_errors"):
            return Command(goto="execute", update={"approval": "approved"})
        if choice.action == "edit" and choice.sql:
            return Command(goto="validate", update={"approval": "edited", "candidate": {**cand, "sql": choice.sql}})
        comment = choice.comment or "사용자가 이 SQL 을 반려했습니다. 다른 방식으로 다시 만드세요."
        return Command(goto="generate_sql", update={
            "retry_feedback": f"사용자 의견: {comment}\n반려된 SQL:\n{state.get('final_sql') or cand['sql']}",
            "attempts": max(0, state.get("attempts", 0) - 1),  # 사람 피드백은 재시도 횟수에서 빼지 않음
        })

    # ------------------------------------------------------------------ 실행·답변
    def execute(state: ChatState) -> Command[Literal["answer", "generate_sql"]]:
        try:
            res = d.executor.run(state["final_sql"])
        except SqlExecutionError as e:
            return Command(goto="generate_sql", update={"retry_feedback": f"실행 오류: {e}", "error": str(e)})
        return Command(goto="answer", update={"result": res.__dict__, "error": None})

    def answer(state: ChatState) -> dict:
        r = state["result"]
        user = "\n\n".join([f"[질문]\n{state['rewritten']}", "[조회 결과]\n" + prompts.result_block(r["columns"], r["rows"])])
        try:
            text = d.llm.text("fast", prompts.ANSWER_SYSTEM, user)
        except LLMError:
            text = f"조회 결과 {r['row_count']}행입니다."
        return {"answer": text}

    def give_up(state: ChatState) -> dict:
        reason = state.get("error") or "; ".join(state.get("guard_errors") or []) or "알 수 없는 오류"
        return {"answer": f"SQL 을 만들지 못했습니다 ({reason}). 질문을 조금 더 구체적으로 바꿔 주세요.",
                "path": state.get("path") or "generate"}

    # ------------------------------------------------------------------ 저장 (MySQL 전체, Redis 3턴, 요약)
    def persist(state: ChatState) -> dict:
        thread_id, turn_no = state["thread_id"], state["turn_no"]
        run_id = None
        result = state.get("result")
        if state.get("candidate"):
            run_id = d.store.save_run(
                thread_id=thread_id, turn_no=turn_no, user_id=state["user_id"], question=state.get("rewritten") or state["question"],
                generated_sql=state["candidate"]["sql"], executed_sql=state.get("final_sql") if result else None,
                path=state.get("path") or "generate", vetted_id=state.get("vetted_id"),
                approval=state.get("approval") or ("auto" if state.get("path") == "reuse" else "none"),
                row_count=result["row_count"] if result else None, duration_ms=result["duration_ms"] if result else None,
                error=state.get("error") if not result else None,
            )
        d.store.save_turn(thread_id, turn_no, state["question"], state.get("rewritten"), state.get("answer") or "", run_id)
        brief = f"{result['row_count']}행" if result else ""
        if result and result["rows"]:
            brief += " - 첫 행 " + ", ".join(f"{c}={v}" for c, v in zip(result["columns"], result["rows"][0]))
        evicted = d.memory.push_turn(thread_id, Turn(
            turn_no=turn_no, question=state.get("rewritten") or state["question"],
            sql=state.get("final_sql") if result else None, result_brief=brief[:300], answer=(state.get("answer") or "")[:500],
        ))
        if evicted:
            d.background.submit(_fold_summary, d, thread_id, ConversationSummary.model_validate(state["summary"]), evicted)
        return {"run_id": run_id}

    return {
        "load_context": load_context, "rewrite": rewrite, "chat_reply": chat_reply, "retrieve": retrieve,
        "assess": assess, "suggest": suggest, "generate_sql": generate_sql, "validate": validate, "gate": gate,
        "approve": approve, "execute": execute, "answer": answer, "give_up": give_up, "persist": persist,
    }


def _fold_summary(d: Deps, thread_id: str, summary: ConversationSummary, evicted: Turn) -> None:
    """밀려난 턴을 누적 요약에 합친다 (응답 뒤 백그라운드)."""
    try:
        user = f"[기존 요약]\n{summary.model_dump_json()}\n\n[밀려난 대화 턴]\n{evicted.model_dump_json()}"
        out = d.llm.structured("fast", prompts.SUMMARY_SYSTEM, user, SummaryOut)
        d.memory.save_summary(thread_id, out.summary)
    except Exception:  # 요약 실패는 대화를 막지 않는다 (다음에 밀려나는 턴과 함께 다시 시도되지 않음 - 로그로 확인)
        log.exception("대화 요약 갱신 실패 thread=%s", thread_id)


