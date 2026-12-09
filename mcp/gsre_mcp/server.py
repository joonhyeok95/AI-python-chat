"""GSRE MCP 서버 - Claude Code·Claude Desktop 같은 MCP 클라이언트에서 운영 지표 DB 를 쓰게 한다.

도구는 ai-chat 의 /internal API 를 부른다 → SQL 검사(SELECT 만·시계열 기간 조건·LIMIT)와 읽기 전용 실행이
ai-chat 한 곳에만 있다 (MCP 가 DB 에 직접 붙지 않음).

  search_vetted_sql  : 검증된 질문-SQL 검색 (먼저 찾아보고 있으면 그대로 쓰기)
  search_schema      : 질문과 관련된 테이블·컬럼 설명
  run_sql            : SELECT 실행 (검사 통과한 것만, 결과 상위 행)

실행 : APP_ENV=local python -m gsre_mcp.server            (stdio - Claude Code 등록용)
       APP_ENV=dev MCP_TRANSPORT=streamable-http python -m gsre_mcp.server
"""

from __future__ import annotations

import httpx
from mcp.server.mcpserver import MCPServer

from gsre_mcp.config import get_settings

settings = get_settings()
server = MCPServer(
    name="gsre",
    instructions=(
        "GSRE 운영 지표 DB(MySQL: 호스트 OS 헬스, 쿠버네티스 노드·파드·이벤트, 로드밸런서, 스토리지 볼륨, 알림) 조회 도구. "
        "질문을 받으면 search_vetted_sql 로 검증된 SQL 을 먼저 찾고, 없으면 search_schema 로 컬럼을 확인한 뒤 SQL 을 써서 run_sql 로 실행하세요. "
        "시계열 테이블은 WHERE 에 ts 기간 조건이 필수입니다."
    ),
    log_level=settings.log_level,
)


def _post(path: str, text: str) -> dict | list:
    resp = httpx.post(
        settings.ai_chat_url.rstrip("/") + path,
        json={"text": text},
        headers={"Authorization": f"Bearer {settings.ai_chat_internal_token.get_secret_value()}"},
        timeout=30,
    )
    resp.raise_for_status()
    return resp.json()


@server.tool(description="질문과 비슷한 검증된 SQL(사람이 검증했거나 좋아요를 받은 것)을 찾는다. 새 SQL 을 쓰기 전에 먼저 호출.")
def search_vetted_sql(question: str) -> list[dict]:
    hits = _post("/internal/vetted/search", question)
    return [{"question": h["question"], "sql": h["sql"], "trust": h["trust"], "score": round(h["score"], 2)} for h in hits]


@server.tool(description="질문과 관련된 테이블·컬럼 설명(단위·값 목록·조인 경로·시계열 여부)을 돌려준다.")
def search_schema(question: str) -> str:
    return _post("/internal/schema/search", question)["schema"]


@server.tool(description="SELECT 문을 읽기 전용으로 실행한다. 검사(단일 SELECT, 허용 테이블, 시계열 ts 기간 조건, LIMIT 상한)를 통과해야 실행된다.")
def run_sql(sql: str) -> dict:
    out = _post("/internal/sql/run", sql)
    if not out.get("ok"):
        return {"ok": False, "errors": out.get("errors")}
    rows = out["rows"][: settings.max_rows_to_client]
    return {"ok": True, "sql": out["sql"], "columns": out["columns"], "rows": rows,
            "row_count": out["row_count"], "shown": len(rows), "truncated": out["truncated"] or len(rows) < out["row_count"]}


def main() -> None:
    server.run(transport=settings.mcp_transport)


if __name__ == "__main__":
    main()
