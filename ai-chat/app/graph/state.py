"""그래프 상태. 체크포인터(Redis)에 저장되므로 JSON 으로 바꿀 수 있는 값만 둔다."""

from __future__ import annotations

from typing import Any, TypedDict


class ChatState(TypedDict, total=False):
    # 입력 (턴마다 initial_state 로 전부 다시 채움 - 같은 thread 의 이전 턴 값이 남지 않게)
    thread_id: str
    user_id: str
    turn_no: int
    question: str                       # 사용자가 입력한 그대로 (추천 질문을 고르면 바뀜)
    # 맥락
    recent_turns: list[dict]            # Turn
    summary: dict                       # ConversationSummary
    # 보완·검색
    rewritten: str | None
    search_queries: list[str]
    assumed_defaults: list[str]
    vetted_hits: list[dict]             # VettedHit
    columns: list[str]                  # table.column
    clarify_reason: str | None
    clarifying_options: list[str]
    # SQL
    path: str | None                    # reuse / adapt / generate / chat
    vetted_id: str | None
    candidate: dict | None              # SqlCandidate
    final_sql: str | None               # 검사 통과 + LIMIT
    fingerprint: str | None
    tables: list[str]
    est_rows: int | None
    guard_errors: list[str]
    retry_feedback: str | None
    attempts: int
    approval: str | None                # auto / approved / edited
    # 결과
    result: dict | None                 # QueryResult
    answer: str | None
    error: str | None
    run_id: int | None


def initial_state(thread_id: str, user_id: str, turn_no: int, question: str) -> dict[str, Any]:
    return {
        "thread_id": thread_id, "user_id": user_id, "turn_no": turn_no, "question": question,
        "recent_turns": [], "summary": {}, "rewritten": None, "search_queries": [], "assumed_defaults": [],
        "vetted_hits": [], "columns": [], "clarify_reason": None, "clarifying_options": [],
        "path": None, "vetted_id": None, "candidate": None, "final_sql": None, "fingerprint": None, "tables": [],
        "est_rows": None, "guard_errors": [], "retry_feedback": None, "attempts": 0, "approval": None,
        "result": None, "answer": None, "error": None, "run_id": None,
    }
