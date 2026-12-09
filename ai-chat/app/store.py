"""애플리케이션 DB (gsre_app) - 전체 대화·SQL 실행 이력·평가·검증 SQL 원본."""

from __future__ import annotations

import json

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from app.config import Settings
from app.schemas import ConversationSummary, Turn


class AppStore:
    def __init__(self, settings: Settings, engine: Engine | None = None) -> None:
        self.engine = engine or create_engine(
            settings.app_db_url.get_secret_value(), pool_pre_ping=True, pool_size=5, max_overflow=5, pool_recycle=1800,
        )

    # ------------------------------------------------------------------ 대화
    def ensure_conversation(self, thread_id: str, user_id: str, title: str) -> str:
        """대화가 없으면 만들고, 소유자(질문자 = 승인자) 반환."""
        with self.engine.begin() as conn:
            row = conn.execute(text("SELECT user_id FROM conversation WHERE thread_id = :t"), {"t": thread_id}).first()
            if row:
                return row.user_id
            conn.execute(text("INSERT INTO conversation (thread_id, user_id, title) VALUES (:t, :u, :title)"),
                         {"t": thread_id, "u": user_id, "title": title[:200]})
            return user_id

    def owner(self, thread_id: str) -> str | None:
        with self.engine.connect() as conn:
            row = conn.execute(text("SELECT user_id FROM conversation WHERE thread_id = :t"), {"t": thread_id}).first()
        return row.user_id if row else None

    def next_turn_no(self, thread_id: str) -> int:
        with self.engine.connect() as conn:
            n = conn.execute(text("SELECT COALESCE(MAX(turn_no), 0) FROM chat_message WHERE thread_id = :t"),
                             {"t": thread_id}).scalar_one()
        return int(n) + 1

    def save_turn(self, thread_id: str, turn_no: int, question: str, rewritten: str | None,
                  answer: str, run_id: int | None) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO chat_message (thread_id, turn_no, role, content, rewritten) VALUES (:t, :n, 'user', :c, :r)"
            ), {"t": thread_id, "n": turn_no, "c": question, "r": rewritten})
            conn.execute(text(
                "INSERT INTO chat_message (thread_id, turn_no, role, content, run_id) VALUES (:t, :n, 'assistant', :c, :run)"
            ), {"t": thread_id, "n": turn_no, "c": answer, "run": run_id})

    def save_summary(self, thread_id: str, summary: ConversationSummary) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE conversation SET summary_json = :s WHERE thread_id = :t"),
                         {"s": summary.model_dump_json(), "t": thread_id})

    def load_for_recovery(self, thread_id: str, recent: int) -> tuple[list[Turn], ConversationSummary | None]:
        """Redis 가 비었을 때 최근 n턴과 요약을 다시 채운다."""
        with self.engine.connect() as conn:
            summary_raw = conn.execute(text("SELECT summary_json FROM conversation WHERE thread_id = :t"),
                                       {"t": thread_id}).scalar()
            rows = conn.execute(text("""
                SELECT u.turn_no, COALESCE(u.rewritten, u.content) AS q, a.content AS answer, r.executed_sql, r.row_count
                FROM chat_message u
                JOIN chat_message a ON a.thread_id = u.thread_id AND a.turn_no = u.turn_no AND a.role = 'assistant'
                LEFT JOIN sql_run r ON r.run_id = a.run_id
                WHERE u.thread_id = :t AND u.role = 'user'
                ORDER BY u.turn_no DESC LIMIT :n
            """), {"t": thread_id, "n": recent}).all()
        turns = [Turn(turn_no=r.turn_no, question=r.q, sql=r.executed_sql,
                      result_brief=f"{r.row_count}행" if r.row_count is not None else "", answer=r.answer)
                 for r in reversed(rows)]
        summary = ConversationSummary.model_validate(
            json.loads(summary_raw) if isinstance(summary_raw, str) else summary_raw
        ) if summary_raw else None
        return turns, summary

    def threads(self, user_id: str, limit: int = 50) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT thread_id, title, updated_at FROM conversation WHERE user_id = :u ORDER BY updated_at DESC LIMIT :n
            """), {"u": user_id, "n": limit}).mappings().all()
        return [{**r, "updated_at": r["updated_at"].isoformat()} for r in rows]

    def touch(self, thread_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE conversation SET updated_at = CURRENT_TIMESTAMP(3) WHERE thread_id = :t"),
                         {"t": thread_id})

    def messages(self, thread_id: str, limit: int = 200) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT m.turn_no, m.role, m.content, m.run_id, r.executed_sql, r.row_count, m.created_at
                FROM chat_message m LEFT JOIN sql_run r ON r.run_id = m.run_id
                WHERE m.thread_id = :t ORDER BY m.turn_no, m.message_id LIMIT :n
            """), {"t": thread_id, "n": limit}).mappings().all()
        return [{**r, "created_at": r["created_at"].isoformat()} for r in rows]

    # ------------------------------------------------------------------ SQL 실행 이력
    def save_run(self, **row) -> int:
        cols = ["thread_id", "turn_no", "user_id", "question", "generated_sql", "executed_sql", "path",
                "vetted_id", "approval", "row_count", "duration_ms", "error"]
        with self.engine.begin() as conn:
            res = conn.execute(text(
                f"INSERT INTO sql_run ({', '.join(cols)}) VALUES ({', '.join(':' + c for c in cols)})"
            ), {c: row.get(c) for c in cols})
            return int(res.lastrowid)

    def get_run(self, run_id: int) -> dict | None:
        with self.engine.connect() as conn:
            row = conn.execute(text("SELECT * FROM sql_run WHERE run_id = :r"), {"r": run_id}).mappings().first()
        return dict(row) if row else None

    # ------------------------------------------------------------------ 평가·검증 SQL
    def save_feedback(self, run_id: int, user_id: str, liked: bool, comment: str | None) -> bool:
        """처음 평가면 True. 같은 사용자의 재평가는 덮어쓰고 False."""
        with self.engine.begin() as conn:
            res = conn.execute(text("""
                INSERT INTO feedback (run_id, user_id, liked, comment) VALUES (:r, :u, :l, :c)
                ON DUPLICATE KEY UPDATE liked = VALUES(liked), comment = VALUES(comment)
            """), {"r": run_id, "u": user_id, "l": int(liked), "c": comment})
            return res.rowcount == 1

    def upsert_vetted_meta(self, vetted_id: str, question: str, sql: str, tables: list[str], trust: str,
                           liked: bool, schema_hash: str, user_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO vetted_sql_meta (vetted_id, question, sql_text, tables_csv, trust, like_count, dislike_count,
                                             schema_hash, created_by)
                VALUES (:id, :q, :s, :t, :trust, :lk, :dk, :h, :u)
                ON DUPLICATE KEY UPDATE trust = VALUES(trust), like_count = like_count + VALUES(like_count),
                                        dislike_count = dislike_count + VALUES(dislike_count)
            """), {"id": vetted_id, "q": question, "s": sql, "t": ",".join(tables), "trust": trust,
                   "lk": int(liked), "dk": int(not liked), "h": schema_hash, "u": user_id})
