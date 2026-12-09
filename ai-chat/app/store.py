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
                SELECT thread_id, title, updated_at FROM conversation
                WHERE user_id = :u AND deleted_at IS NULL ORDER BY updated_at DESC LIMIT :n
            """), {"u": user_id, "n": limit}).mappings().all()
        return [{**r, "updated_at": r["updated_at"].isoformat()} for r in rows]

    def is_deleted(self, thread_id: str) -> bool:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT deleted_at IS NOT NULL FROM conversation WHERE thread_id = :t"),
                                {"t": thread_id}).scalar() == 1

    def soft_delete(self, thread_id: str, user_id: str) -> bool:
        """사용자 화면에서만 지운다 (대화·실행 이력·평가는 그대로 - 평가 분석·감사용)."""
        with self.engine.begin() as conn:
            res = conn.execute(text("""
                UPDATE conversation SET deleted_at = CURRENT_TIMESTAMP(3)
                WHERE thread_id = :t AND user_id = :u AND deleted_at IS NULL"""), {"t": thread_id, "u": user_id})
            return res.rowcount == 1

    def touch(self, thread_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("UPDATE conversation SET updated_at = CURRENT_TIMESTAMP(3) WHERE thread_id = :t"),
                         {"t": thread_id})

    def messages(self, thread_id: str, limit: int = 200) -> list[dict]:
        with self.engine.connect() as conn:
            rows = conn.execute(text("""
                SELECT m.turn_no, m.role, m.content, m.run_id, r.executed_sql, r.row_count, m.created_at,
                       f.liked AS my_feedback
                FROM chat_message m
                LEFT JOIN sql_run r ON r.run_id = m.run_id
                LEFT JOIN feedback f ON f.run_id = m.run_id AND f.user_id = r.user_id
                WHERE m.thread_id = :t ORDER BY m.turn_no, m.message_id LIMIT :n
            """), {"t": thread_id, "n": limit}).mappings().all()
        return [{**r, "created_at": r["created_at"].isoformat(),
                 "my_feedback": None if r["my_feedback"] is None else ("like" if r["my_feedback"] else "dislike")}
                for r in rows]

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
    def save_feedback(self, run_id: int, user_id: str, liked: bool, comment: str | None) -> bool | None:
        """평가 저장 (사용자·답변당 1건, 바꾸면 덮어씀). 이전 평가(좋아요 True / 별로예요 False, 처음이면 None).

        실행 이력 행을 먼저 잠가 같은 답변의 평가 요청을 한 줄로 세운다 - 연속 클릭·동시 요청이 둘 다
        '처음 평가'로 읽혀 두 번 반영되는 것을 막는다 (없는 행의 FOR UPDATE 는 서로 막지 못함).
        """
        with self.engine.begin() as conn:
            conn.execute(text("SELECT run_id FROM sql_run WHERE run_id = :r FOR UPDATE"), {"r": run_id})
            prev = conn.execute(text("SELECT liked FROM feedback WHERE run_id = :r AND user_id = :u"),
                                {"r": run_id, "u": user_id}).scalar()
            conn.execute(text("""
                INSERT INTO feedback (run_id, user_id, liked, comment) VALUES (:r, :u, :l, :c)
                ON DUPLICATE KEY UPDATE liked = VALUES(liked), comment = VALUES(comment)
            """), {"r": run_id, "u": user_id, "l": int(liked), "c": comment})
        return None if prev is None else bool(prev)

    def upsert_vetted_meta(self, vetted_id: str, question: str, sql: str, tables: list[str], trust: str,
                           schema_hash: str, user_id: str, like_delta: int = 0, dislike_delta: int = 0) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("""
                INSERT INTO vetted_sql_meta (vetted_id, question, sql_text, tables_csv, trust, like_count, dislike_count,
                                             schema_hash, created_by)
                VALUES (:id, :q, :s, :t, :trust, GREATEST(:lk, 0), GREATEST(:dk, 0), :h, :u)
                ON DUPLICATE KEY UPDATE question = VALUES(question), sql_text = VALUES(sql_text),
                                        tables_csv = VALUES(tables_csv), trust = VALUES(trust),
                                        like_count = GREATEST(like_count + :lk, 0),
                                        dislike_count = GREATEST(dislike_count + :dk, 0)
            """), {"id": vetted_id, "q": question, "s": sql, "t": ",".join(tables), "trust": trust,
                   "lk": like_delta, "dk": dislike_delta, "h": schema_hash, "u": user_id})

    def delete_vetted_meta(self, vetted_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM vetted_sql_meta WHERE vetted_id = :id"), {"id": vetted_id})

    # ------------------------------------------------------------------ 평가 분석 (관리자)
    def feedback_summary(self, days: int) -> dict:
        p = {"d": days}
        since = "f.created_at >= NOW() - INTERVAL :d DAY"
        with self.engine.connect() as conn:
            total = conn.execute(text(f"""
                SELECT COUNT(*) AS total, COALESCE(SUM(f.liked), 0) AS likes, COUNT(DISTINCT f.user_id) AS users
                FROM feedback f WHERE {since}"""), p).mappings().one()
            runs = conn.execute(text("""
                SELECT COUNT(*) AS runs, COUNT(f.feedback_id) AS rated
                FROM sql_run r LEFT JOIN feedback f ON f.run_id = r.run_id
                WHERE r.created_at >= NOW() - INTERVAL :d DAY AND r.executed_sql IS NOT NULL"""), p).mappings().one()
            daily = conn.execute(text(f"""
                SELECT DATE(f.created_at) AS day, SUM(f.liked) AS likes, SUM(1 - f.liked) AS dislikes
                FROM feedback f WHERE {since} GROUP BY DATE(f.created_at) ORDER BY day"""), p).mappings().all()
            by_path = conn.execute(text(f"""
                SELECT r.path AS name, SUM(f.liked) AS likes, SUM(1 - f.liked) AS dislikes
                FROM feedback f JOIN sql_run r ON r.run_id = f.run_id WHERE {since}
                GROUP BY r.path ORDER BY COUNT(*) DESC"""), p).mappings().all()
            by_approval = conn.execute(text(f"""
                SELECT r.approval AS name, SUM(f.liked) AS likes, SUM(1 - f.liked) AS dislikes
                FROM feedback f JOIN sql_run r ON r.run_id = f.run_id WHERE {since}
                GROUP BY r.approval ORDER BY COUNT(*) DESC"""), p).mappings().all()
            by_table = conn.execute(text(f"""
                SELECT r.executed_sql AS sql_text, f.liked FROM feedback f JOIN sql_run r ON r.run_id = f.run_id
                WHERE {since} AND r.executed_sql IS NOT NULL"""), p).mappings().all()
        return {
            "days": days, "total": int(total["total"]), "likes": int(total["likes"]),
            "dislikes": int(total["total"]) - int(total["likes"]), "users": int(total["users"]),
            "runs": int(runs["runs"]), "rated_runs": int(runs["rated"]),
            "daily": [{"day": r["day"].isoformat(), "likes": int(r["likes"] or 0), "dislikes": int(r["dislikes"] or 0)}
                      for r in daily],
            "by_path": [_counts(r) for r in by_path],
            "by_approval": [_counts(r) for r in by_approval],
            "_sql_rows": [dict(r) for r in by_table],  # 테이블별 집계는 SQL 파싱이 필요해 호출부에서
        }

    def feedback_list(self, liked: bool | None, page: int, size: int) -> dict:
        where = "" if liked is None else "WHERE f.liked = :l"
        p = {"l": int(bool(liked)), "n": size, "o": page * size}
        with self.engine.connect() as conn:
            total = conn.execute(text(f"SELECT COUNT(*) FROM feedback f {where}"), p).scalar_one()
            rows = conn.execute(text(f"""
                SELECT f.feedback_id, f.run_id, f.user_id, f.liked, f.comment, f.created_at,
                       r.question, r.executed_sql, r.generated_sql, r.path, r.approval, r.row_count, r.vetted_id
                FROM feedback f JOIN sql_run r ON r.run_id = f.run_id {where}
                ORDER BY f.created_at DESC LIMIT :n OFFSET :o"""), p).mappings().all()
        return {"total": int(total), "page": page, "size": size,
                "items": [{**r, "liked": bool(r["liked"]), "created_at": r["created_at"].isoformat()} for r in rows]}


def _counts(row) -> dict:
    likes, dislikes = int(row["likes"] or 0), int(row["dislikes"] or 0)
    return {"name": row["name"], "likes": likes, "dislikes": dislikes,
            "like_rate": round(100 * likes / (likes + dislikes), 1) if likes + dislikes else None}
