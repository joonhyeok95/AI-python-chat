"""FastAPI 앱.

  POST /api/chat/{thread_id}          질문 → SSE (진행·추천·승인 요청·결과·답변)
  POST /api/chat/{thread_id}/resume   추천 선택 / 승인·수정·반려 → SSE (이어서 진행)
  POST /api/runs/{run_id}/feedback    좋아요·싫어요 → 좋아요면 검증 SQL(ES)에 적재
  GET  /api/threads/{thread_id}/messages  전체 대화 (MySQL)
  /internal/*                         MCP 서버용 (토큰)
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import Any, Iterator

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from langgraph.types import Command
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse
from starlette.concurrency import iterate_in_threadpool

from app import sqlguard
from app.admin import router as admin_router
from app.auth import current_user, deps_of, is_admin
from app.catalog import load_catalog
from app.config import Settings, get_settings
from app.feedback import apply_feedback
from app.executor import OpsExecutor, SqlExecutionError
from app.graph.build import build_graph, create_checkpointer
from app.graph.nodes import Deps
from app.graph.state import initial_state
from app.llm import LLMError, create_llm
from app.memory import ChatMemory
from app.schemas import ApprovalChoice, SuggestChoice
from app.search import Search
from app.store import AppStore

log = logging.getLogger("gsre")

# 노드 이름 → 화면 진행 표시
STEP_LABELS = {
    "load_context": "대화 맥락 불러오는 중", "rewrite": "질문 이해하는 중", "retrieve": "검증된 SQL·스키마 찾는 중",
    "assess": "질문 판단 중", "generate_sql": "SQL 만드는 중", "validate": "SQL 검사 중", "execute": "조회 중",
    "answer": "답변 쓰는 중",
}


@asynccontextmanager
async def lifespan(app: FastAPI):
    s = get_settings()
    logging.basicConfig(level=s.log_level)
    store = AppStore(s)
    search = Search(s)
    deps = Deps(settings=s, llm=create_llm(s), catalog=load_catalog(), search=search, executor=OpsExecutor(s),
                store=store, memory=ChatMemory(s, store), background=ThreadPoolExecutor(max_workers=4))
    checkpointer, cm = create_checkpointer(s)
    app.state.deps = deps
    app.state.graph = build_graph(deps, checkpointer)
    model = s.gemini_model_main if s.llm_provider == "gemini" else s.llm_model_main
    log.info("GSRE ai-chat 시작 env=%s llm=%s/%s checkpointer=%s", s.app_env, s.llm_provider, model, s.checkpointer)
    yield
    deps.background.shutdown(wait=False)
    if cm is not None:
        cm.__exit__(None, None, None)


settings = get_settings()
app = FastAPI(title="GSRE AI Chat", lifespan=lifespan,
              docs_url=None if settings.app_env == "prod" else "/docs", redoc_url=None)
app.include_router(admin_router)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["GET", "POST", "DELETE"],
                   allow_headers=["Content-Type", "X-User-Id"], allow_credentials=True)


# ---------------------------------------------------------------- 채팅 (SSE)
class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class ResumeBody(BaseModel):
    suggest: SuggestChoice | None = None
    approval: ApprovalChoice | None = None


def _sse(event: str, data: Any) -> dict:
    return {"event": event, "data": json.dumps(data, ensure_ascii=False, default=str)}


def _run_graph(graph, payload, config) -> Iterator[dict]:
    """그래프를 한 번 진행시키며 SSE 이벤트를 만든다 (동기 - 스레드풀에서 실행)."""
    interrupts: list = []
    try:
        # durability="sync" : 단계마다 체크포인트 저장을 마친 뒤 진행 → 화면이 확인 요청을 받자마자
        # /resume 을 보내도 대기 상태가 이미 저장돼 있다 (기본 async 는 저장이 뒤따라와 경쟁이 생김)
        for chunk in graph.stream(payload, config, stream_mode="updates", durability="sync"):
            for node, update in chunk.items():
                if node == "__interrupt__":
                    interrupts.extend(update)  # 스트림이 끝난 뒤 보냄
                    continue
                if node in STEP_LABELS:
                    yield _sse("step", {"node": node, "label": STEP_LABELS[node]})
                if not isinstance(update, dict):
                    continue
                if node == "rewrite" and update.get("rewritten"):
                    yield _sse("rewritten", {"question": update["rewritten"],
                                             "assumed_defaults": update.get("assumed_defaults") or []})
                if node == "execute" and update.get("result"):
                    yield _sse("result", update["result"])
        state = graph.get_state(config)
        for it in interrupts:
            yield _sse("interrupt", it.value)
        if not state.next:  # 끝까지 진행됨 (승인 대기가 아님)
            v = state.values
            yield _sse("answer", {"answer": v.get("answer"), "sql": v.get("final_sql") if v.get("result") else None,
                                  "run_id": v.get("run_id"), "path": v.get("path"), "approval": v.get("approval")})
    except LLMError as e:
        yield _sse("error", {"message": f"AI 응답 실패: {e}"})
    except Exception:  # noqa: BLE001 - 사용자에게는 일반 메시지, 상세는 로그
        log.exception("그래프 실행 실패")
        yield _sse("error", {"message": "처리 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})


@app.post("/api/chat/{thread_id}")
async def ask(thread_id: str, body: AskBody, request: Request, user: str = Depends(current_user)):
    d = deps_of(request)
    _not_deleted(d, thread_id)
    owner = d.store.ensure_conversation(thread_id, user, body.question)
    if owner != user:
        raise HTTPException(403, "다른 사용자의 대화입니다")
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": thread_id}}
    # 승인·선택 카드가 실제로 걸려 있을 때만 막는다. 오류·연결 끊김으로 중간에 멈춘 실행(next 는 남았지만
    # interrupt 없음)은 새 질문으로 덮어쓴다 - 새 입력을 주면 LangGraph 는 처음부터 다시 실행한다
    if _waiting(graph, config):
        raise HTTPException(409, "확인을 기다리는 단계가 있습니다. 먼저 승인하거나 선택해 주세요")
    d.store.touch(thread_id)
    payload = initial_state(thread_id, user, d.store.next_turn_no(thread_id), body.question.strip())
    return EventSourceResponse(iterate_in_threadpool(_run_graph(graph, payload, config)))


@app.post("/api/chat/{thread_id}/resume")
async def resume(thread_id: str, body: ResumeBody, request: Request, user: str = Depends(current_user)):
    d = deps_of(request)
    _not_deleted(d, thread_id)
    if d.store.owner(thread_id) != user:  # 승인자 = 질문한 사람 본인
        raise HTTPException(403, "질문한 사람만 승인·선택할 수 있습니다")
    graph = request.app.state.graph
    config = {"configurable": {"thread_id": thread_id}}
    waiting = _waiting(graph, config)
    if waiting is None:
        raise HTTPException(409, "확인을 기다리는 단계가 없습니다")
    value = body.suggest if waiting == "suggest" else body.approval
    if value is None:
        raise HTTPException(400, f"'{waiting}' 단계에 맞는 응답이 필요합니다")
    return EventSourceResponse(iterate_in_threadpool(
        _run_graph(graph, Command(resume=value.model_dump()), config)))


def _not_deleted(d, thread_id: str) -> None:
    if d.store.is_deleted(thread_id):
        raise HTTPException(404, "삭제된 대화입니다")


def _waiting(graph, config) -> str | None:
    """승인·선택을 기다리는 노드 이름 (없으면 None)."""
    state = graph.get_state(config)
    return next((t.name for t in state.tasks if t.interrupts), None)


@app.get("/api/chat/{thread_id}/pending")
def pending(thread_id: str, request: Request, user: str = Depends(current_user)):
    """다시 연 대화에 걸려 있는 승인·선택 카드 (없으면 null) - 화면이 카드를 다시 보여준다."""
    d = deps_of(request)
    if d.store.owner(thread_id) not in (None, user):
        raise HTTPException(403, "다른 사용자의 대화입니다")
    _not_deleted(d, thread_id)
    state = request.app.state.graph.get_state({"configurable": {"thread_id": thread_id}})
    for task in state.tasks:
        for it in task.interrupts:
            return {"node": task.name, "payload": it.value, "question": state.values.get("question")}
    return None


@app.get("/api/threads")
def threads(request: Request, user: str = Depends(current_user)):
    return deps_of(request).store.threads(user)


@app.get("/api/threads/{thread_id}/messages")
def messages(thread_id: str, request: Request, user: str = Depends(current_user)):
    d = deps_of(request)
    if d.store.owner(thread_id) not in (None, user):
        raise HTTPException(403, "다른 사용자의 대화입니다")
    _not_deleted(d, thread_id)
    return d.store.messages(thread_id)


@app.delete("/api/threads/{thread_id}")
def delete_thread(thread_id: str, request: Request, user: str = Depends(current_user)):
    """채팅 삭제 (soft delete) - 목록·조회·새 질문에서 숨김. DB 의 대화·실행 이력·평가는 보존."""
    d = deps_of(request)
    if d.store.owner(thread_id) != user:
        raise HTTPException(404, "대화가 없습니다")
    if not d.store.soft_delete(thread_id, user):
        raise HTTPException(404, "이미 삭제된 대화입니다")
    d.memory.clear(thread_id)
    return {"deleted": thread_id}


# ---------------------------------------------------------------- 평가 → 검증 SQL
class FeedbackBody(BaseModel):
    liked: bool
    comment: str | None = Field(default=None, max_length=1000)


@app.post("/api/runs/{run_id}/feedback")
def feedback(run_id: int, body: FeedbackBody, request: Request, user: str = Depends(current_user)):
    """좋아요 → 검증 SQL(ES)에 적재(+1), 별로예요 → 이미 있으면 점수 -1 (0 이하면 검색 제외).

    평가를 바꾸면(좋아요↔별로예요) 차이만큼(±2) 반영한다. 같은 평가를 다시 누르면 변화 없음.
    """
    d = deps_of(request)
    run = d.store.get_run(run_id)
    if not run or run["user_id"] != user:
        raise HTTPException(404, "실행 이력이 없습니다")
    return apply_feedback(d, run, user, body.liked, body.comment)


@app.get("/api/me")
def me(user: str = Depends(current_user)):
    return {"user": user, "admin": is_admin(user)}


# ---------------------------------------------------------------- 내부 (MCP 서버용)
def internal_token(authorization: str | None = Header(default=None)) -> None:
    token = get_settings().internal_api_token
    if token is None or authorization != f"Bearer {token.get_secret_value()}":
        raise HTTPException(401, "internal token 이 필요합니다")


class TextBody(BaseModel):
    text: str = Field(min_length=1, max_length=5000)


@app.post("/internal/vetted/search", dependencies=[Depends(internal_token)])
def internal_search_vetted(body: TextBody, request: Request):
    d = deps_of(request)
    return [h.__dict__ for h in d.search.search_vetted([body.text], d.catalog.schema_hash, k=5)]


@app.post("/internal/schema/search", dependencies=[Depends(internal_token)])
def internal_search_schema(body: TextBody, request: Request):
    d = deps_of(request)
    keys = d.search.search_columns([body.text], k=25)
    return {"columns": keys, "schema": d.catalog.render(set(keys))}


@app.post("/internal/sql/run", dependencies=[Depends(internal_token)])
def internal_run_sql(body: TextBody, request: Request):
    """검사를 통과한 SELECT 만 실행 (시계열 기간 조건·LIMIT 강제)."""
    d = deps_of(request)
    checked = sqlguard.check(body.text, d.catalog, d.settings.sql_max_rows)
    if not checked.ok:
        return {"ok": False, "errors": checked.errors}
    try:
        res = d.executor.run(checked.sql)
    except SqlExecutionError as e:
        return {"ok": False, "errors": [str(e)]}
    return {"ok": True, "sql": checked.sql, **res.__dict__}


@app.get("/health")
def health():
    return {"status": "ok", "env": get_settings().app_env}
