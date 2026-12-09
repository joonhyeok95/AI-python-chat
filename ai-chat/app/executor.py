"""질의 대상 DB 실행 (SELECT 전용 계정 + 세션 읽기 전용 + 실행 시간 상한)."""

from __future__ import annotations

import datetime as dt
import decimal
import time
from dataclasses import dataclass

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError

from app.config import Settings


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[list]
    row_count: int
    truncated: bool
    duration_ms: int


class SqlExecutionError(RuntimeError):
    pass


def _json_safe(value):
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat(sep=" ") if isinstance(value, dt.datetime) else value.isoformat()
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return value


class OpsExecutor:
    def __init__(self, settings: Settings, engine: Engine | None = None) -> None:
        self.s = settings
        self.engine = engine or create_engine(
            settings.ops_db_url.get_secret_value(), pool_pre_ping=True, pool_size=5, max_overflow=5,
            pool_recycle=1800,
        )

    def _session(self, conn) -> None:
        conn.exec_driver_sql(f"SET SESSION max_execution_time = {int(self.s.sql_timeout_ms)}")
        conn.exec_driver_sql("SET SESSION TRANSACTION READ ONLY")

    def explain_rows(self, sql: str) -> int:
        """EXPLAIN 예상 스캔 행수 합계 (실행 전 비용 확인)."""
        try:
            with self.engine.connect() as conn:
                self._session(conn)
                rows = conn.execute(text("EXPLAIN " + sql)).mappings().all()
        except DBAPIError as e:
            raise SqlExecutionError(_db_message(e)) from e
        return int(sum((r.get("rows") or 0) for r in rows))

    def run(self, sql: str) -> QueryResult:
        started = time.perf_counter()
        try:
            with self.engine.connect() as conn:
                self._session(conn)
                result = conn.execute(text(sql))
                columns = list(result.keys())
                fetched = result.fetchmany(self.s.sql_max_rows + 1)
        except DBAPIError as e:
            raise SqlExecutionError(_db_message(e)) from e
        truncated = len(fetched) > self.s.sql_max_rows
        rows = [[_json_safe(v) for v in row] for row in fetched[: self.s.sql_max_rows]]
        return QueryResult(columns, rows, len(rows), truncated, int((time.perf_counter() - started) * 1000))


def _db_message(e: DBAPIError) -> str:
    orig = getattr(e, "orig", None)
    args = getattr(orig, "args", None)
    if args and len(args) >= 2:
        return f"MySQL {args[0]}: {args[1]}"
    return str(orig or e).splitlines()[0]
