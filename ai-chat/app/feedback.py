"""답변 평가(좋아요/별로예요) → 검증 SQL(RAG) 반영. API 와 시드 스크립트가 같은 규칙을 쓴다.

규칙 (사용자·답변당 평가 1건):
  - 같은 평가를 다시 누름        → 변화 없음
  - 처음 좋아요                  → 검증 SQL 적재(없으면 생성) 점수 +1
  - 처음 별로예요                → 이미 검증 SQL 이면 점수 -1 (0 이하면 demoted - 검색 제외)
  - 좋아요 ↔ 별로예요 로 바꿈     → 차이만큼 ±2 (이전 평가를 지우고 새 평가를 넣은 것과 같음)
  - verified(사람이 검증) 등급은 점수가 내려가도 유지
"""

from __future__ import annotations

from app import sqlguard
from app.graph.nodes import Deps


def apply_feedback(d: Deps, run: dict, user: str, liked: bool, comment: str | None) -> dict:
    prev = d.store.save_feedback(run["run_id"], user, liked, comment)
    changed = prev is not liked
    in_rag = False
    sql = run.get("executed_sql")
    if sql and not run.get("error"):
        fp = sqlguard.fingerprint(sql)
        existing = d.search.get_vetted(fp)
        if changed and (liked or existing):
            tables = sqlguard.check(sql, d.catalog, d.settings.sql_max_rows).tables
            score = (1 if prev is None else 2) * (1 if liked else -1)
            doc = d.search.upsert_vetted(fp, run["question"], sql, tables, "user_liked", d.catalog.schema_hash, score)
            d.store.upsert_vetted_meta(fp, run["question"], sql, tables, doc["trust"], d.catalog.schema_hash, user,
                                       like_delta=int(liked) - int(prev is True),
                                       dislike_delta=int(not liked) - int(prev is False))
            in_rag = doc["trust"] != "demoted"
        else:
            in_rag = existing is not None and existing.get("trust") != "demoted"
    return {"saved": True, "changed": changed, "previous": prev, "promoted": liked and in_rag, "in_rag": in_rag}
