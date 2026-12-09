"""관리자 API - RAG(검증 SQL, Elasticsearch) 조회·수정 · 평가(좋아요/별로예요) 분석.

  GET    /api/admin/vetted                 검증 SQL 목록·검색 (q, trust, page, size)
  POST   /api/admin/vetted                 직접 등록 (기본 verified)
  PUT    /api/admin/vetted/{id}            수정 (질문·바꿔 말한 질문·SQL·등급). SQL 이 바뀌면 지문(ID)도 바뀐다
  DELETE /api/admin/vetted/{id}            삭제
  POST   /api/admin/sql/check              SQL 검사 + 미리보기 (상위 20행)
  GET    /api/admin/feedback/summary       평가 요약 (기간)
  GET    /api/admin/feedback               평가 목록 (liked 필터)
  POST   /api/admin/runs/{run_id}/promote  실행 이력(고친 SQL 포함)을 검증 SQL 로 등록
"""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import sqlguard
from app.auth import admin_user, deps_of
from app.executor import SqlExecutionError

router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin_user)])
Trust = Literal["verified", "user_liked", "demoted"]


# ---------------------------------------------------------------- RAG (검증 SQL)
class VettedBody(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    paraphrases: list[str] = Field(default_factory=list, max_length=50)
    sql: str = Field(min_length=6, max_length=20000)
    trust: Trust = "verified"


def _checked(d, sql: str) -> sqlguard.GuardResult:
    result = sqlguard.check(sql, d.catalog, d.settings.sql_max_rows)
    if not result.ok:
        raise HTTPException(400, {"message": "SQL 검사 실패", "errors": result.errors})
    return result


def _doc(body: VettedBody, checked: sqlguard.GuardResult, schema_hash: str, like_count: int) -> dict:
    paraphrases = list(dict.fromkeys(p.strip() for p in body.paraphrases if p.strip() and p.strip() != body.question.strip()))
    return {"question": body.question.strip(), "paraphrases": paraphrases, "sql": body.sql.strip().rstrip(";"),
            "tables": checked.tables, "trust": body.trust, "like_count": like_count, "schema_hash": schema_hash}


@router.get("/vetted")
def list_vetted(request: Request, q: str | None = None, trust: Trust | None = None,
                page: int = Query(0, ge=0), size: int = Query(20, ge=1, le=100)):
    d = deps_of(request)
    out = d.search.list_vetted(q.strip() if q else None, trust, page, size)
    for item in out["items"]:
        item["stale"] = item.get("schema_hash") != d.catalog.schema_hash  # 스키마가 바뀌어 검색에서 빠짐
    out["schema_hash"] = d.catalog.schema_hash
    return out


@router.post("/vetted", status_code=201)
def create_vetted(body: VettedBody, request: Request, user: str = Depends(admin_user)):
    d = deps_of(request)
    checked = _checked(d, body.sql)
    vid = sqlguard.fingerprint(body.sql)
    if d.search.get_vetted(vid):
        raise HTTPException(409, {"message": "같은 구조의 SQL 이 이미 있습니다", "vetted_id": vid})
    doc = _doc(body, checked, d.catalog.schema_hash, 0)
    d.search.save_vetted(vid, doc)
    d.store.upsert_vetted_meta(vid, doc["question"], doc["sql"], doc["tables"], doc["trust"], d.catalog.schema_hash, user)
    return {"vetted_id": vid, **doc}


@router.put("/vetted/{vetted_id}")
def update_vetted(vetted_id: str, body: VettedBody, request: Request, user: str = Depends(admin_user)):
    d = deps_of(request)
    current = d.search.get_vetted(vetted_id)
    if current is None:
        raise HTTPException(404, "검증 SQL 이 없습니다")
    checked = _checked(d, body.sql)
    new_id = sqlguard.fingerprint(body.sql)
    if new_id != vetted_id and d.search.get_vetted(new_id):
        raise HTTPException(409, {"message": "수정한 SQL 과 같은 구조의 검증 SQL 이 이미 있습니다", "vetted_id": new_id})
    doc = _doc(body, checked, d.catalog.schema_hash, current.get("like_count", 0))
    d.search.save_vetted(new_id, doc)
    d.store.upsert_vetted_meta(new_id, doc["question"], doc["sql"], doc["tables"], doc["trust"], d.catalog.schema_hash, user)
    if new_id != vetted_id:  # SQL 구조가 바뀌면 지문(ID)이 바뀐다 → 이전 문서 정리
        d.search.delete_vetted(vetted_id)
        d.store.delete_vetted_meta(vetted_id)
    return {"vetted_id": new_id, "previous_id": vetted_id if new_id != vetted_id else None, **doc}


@router.delete("/vetted/{vetted_id}")
def delete_vetted(vetted_id: str, request: Request):
    d = deps_of(request)
    if not d.search.delete_vetted(vetted_id):
        raise HTTPException(404, "검증 SQL 이 없습니다")
    d.store.delete_vetted_meta(vetted_id)
    return {"deleted": vetted_id}


class SqlBody(BaseModel):
    sql: str = Field(min_length=1, max_length=20000)
    preview: bool = True


@router.post("/sql/check")
def check_sql(body: SqlBody, request: Request):
    d = deps_of(request)
    result = sqlguard.check(body.sql, d.catalog, 20 if body.preview else d.settings.sql_max_rows)
    out: dict = {"ok": result.ok, "errors": result.errors, "sql": result.sql, "tables": result.tables,
                 "vetted_id": result.fingerprint}
    if result.ok and body.preview:
        try:
            res = d.executor.run(result.sql)
            out["preview"] = {"columns": res.columns, "rows": res.rows, "duration_ms": res.duration_ms}
        except SqlExecutionError as e:
            out.update(ok=False, errors=[str(e)])
    return out


# ---------------------------------------------------------------- 평가 분석
@router.get("/feedback/summary")
def feedback_summary(request: Request, days: int = Query(30, ge=1, le=365)):
    d = deps_of(request)
    summary = d.store.feedback_summary(days)
    by_table: dict[str, dict[str, int]] = defaultdict(lambda: {"likes": 0, "dislikes": 0})
    for row in summary.pop("_sql_rows")[:5000]:
        result = sqlguard.check(row["sql_text"], d.catalog, d.settings.sql_max_rows)
        for t in result.tables or ["(알 수 없음)"]:
            by_table[t]["likes" if row["liked"] else "dislikes"] += 1
    summary["by_table"] = sorted(
        ({"name": t, **c, "like_rate": round(100 * c["likes"] / (c["likes"] + c["dislikes"]), 1)} for t, c in by_table.items()),
        key=lambda x: x["likes"] + x["dislikes"], reverse=True)
    total = summary["total"]
    summary["like_rate"] = round(100 * summary["likes"] / total, 1) if total else None
    summary["rating_rate"] = round(100 * summary["rated_runs"] / summary["runs"], 1) if summary["runs"] else None
    summary["vetted_counts"] = d.search.list_vetted(None, None, 0, 1)["trust_counts"]
    return summary


@router.get("/feedback")
def feedback_list(request: Request, liked: bool | None = None,
                  page: int = Query(0, ge=0), size: int = Query(20, ge=1, le=100)):
    d = deps_of(request)
    out = d.store.feedback_list(liked, page, size)
    for item in out["items"]:
        sql = item.get("executed_sql")
        item["in_rag"] = bool(sql) and d.search.get_vetted(sqlguard.fingerprint(sql)) is not None
    return out


class PromoteBody(BaseModel):
    question: str | None = Field(default=None, max_length=500)
    sql: str | None = Field(default=None, max_length=20000)   # 별로예요 받은 SQL 을 고쳐서 등록할 때
    trust: Trust = "verified"


@router.post("/runs/{run_id}/promote", status_code=201)
def promote_run(run_id: int, body: PromoteBody, request: Request, user: str = Depends(admin_user)):
    d = deps_of(request)
    run = d.store.get_run(run_id)
    if not run:
        raise HTTPException(404, "실행 이력이 없습니다")
    sql = body.sql or run["executed_sql"] or run["generated_sql"]
    if not sql:
        raise HTTPException(400, "등록할 SQL 이 없습니다")
    question = (body.question or run["question"]).strip()
    checked = _checked(d, sql)
    vid = sqlguard.fingerprint(sql)
    existing = d.search.get_vetted(vid)
    doc = _doc(VettedBody(question=question, sql=sql, trust=body.trust,
                          paraphrases=(existing or {}).get("paraphrases", []) + ([existing["question"]] if existing else [])),
               checked, d.catalog.schema_hash, (existing or {}).get("like_count", 0))
    d.search.save_vetted(vid, doc)
    d.store.upsert_vetted_meta(vid, doc["question"], doc["sql"], doc["tables"], doc["trust"], d.catalog.schema_hash, user)
    return {"vetted_id": vid, "merged": existing is not None, **doc}
