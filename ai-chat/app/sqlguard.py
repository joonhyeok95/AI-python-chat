"""모델이 만든 SQL 정적 검사 (LLM 에 맡기지 않는 안전장치).

- SELECT / WITH … SELECT / UNION 단일 문장만
- 카탈로그에 있는 테이블만 (다른 스키마·information_schema 금지)
- 위험 함수 금지 (SLEEP, BENCHMARK, LOAD_FILE …), SELECT … INTO 금지
- 시계열 테이블을 읽는 SELECT 는 WHERE 에 시간 컬럼 조건 필수
- 바깥 LIMIT 이 없거나 상한보다 크면 상한으로 맞춤
- 지문(fingerprint) : 값(리터럴)을 지운 정규화 SQL 의 해시 → 검증 SQL 재사용 판단·중복 합치기
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from app.catalog import Catalog

DIALECT = "mysql"
FORBIDDEN_FUNCS = {"SLEEP", "BENCHMARK", "LOAD_FILE", "GET_LOCK", "RELEASE_LOCK", "SYS_EXEC", "SYS_EVAL"}
FORBIDDEN_NODES = (
    exp.Insert, exp.Update, exp.Delete, exp.Drop, exp.Create, exp.Alter, exp.Command,
    exp.Into, exp.Merge, exp.TruncateTable, exp.Grant, exp.Use, exp.Set,
)


@dataclass
class GuardResult:
    ok: bool
    sql: str | None = None             # 실행할 SQL (LIMIT 반영)
    errors: list[str] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    fingerprint: str | None = None


def check(sql: str, catalog: Catalog, max_rows: int) -> GuardResult:
    text = sql.strip().rstrip(";").strip()
    try:
        statements = [s for s in sqlglot.parse(text, read=DIALECT) if s is not None]
    except ParseError as e:
        return GuardResult(False, errors=[f"SQL 문법 오류: {str(e).splitlines()[0]}"])
    if len(statements) != 1:
        return GuardResult(False, errors=["SQL 은 한 문장만 허용됩니다"])
    tree = statements[0]
    if not isinstance(tree, (exp.Select, exp.Union)):
        return GuardResult(False, errors=["SELECT 조회만 허용됩니다"])

    errors: list[str] = []
    for node in tree.walk():
        if isinstance(node, FORBIDDEN_NODES):
            errors.append(f"허용되지 않는 구문: {type(node).__name__}")
        if isinstance(node, exp.Func):
            name = (node.sql_name() if not isinstance(node, exp.Anonymous) else node.name).upper()
            if name in FORBIDDEN_FUNCS:
                errors.append(f"허용되지 않는 함수: {name}")

    cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    tables: set[str] = set()
    for t in tree.find_all(exp.Table):
        name = t.name.lower()
        if name in cte_names:
            continue
        db = (t.db or "").lower()
        if db and db != catalog.database.lower():
            errors.append(f"다른 스키마 접근 금지: {db}.{name}")
        if name not in catalog.tables:
            errors.append(f"없는 테이블: {name}")
        tables.add(name)

    errors.extend(_time_filter_errors(tree, catalog, cte_names))
    if errors:
        return GuardResult(False, errors=sorted(set(errors)), tables=sorted(tables))

    tree = _apply_limit(tree, max_rows)
    return GuardResult(
        True, sql=tree.sql(dialect=DIALECT, pretty=True), tables=sorted(tables),
        fingerprint=fingerprint(tree),
    )


def _time_filter_errors(tree: exp.Expression, catalog: Catalog, cte_names: set[str]) -> list[str]:
    errors = []
    for select in tree.find_all(exp.Select):
        # 이 SELECT 가 직접 읽는 테이블 (FROM / JOIN, 서브쿼리 안은 그 SELECT 가 따로 검사)
        sources = []
        from_ = select.args.get("from_") or select.args.get("from")  # sqlglot 버전에 따라 키 이름이 다름
        if from_ is not None:
            sources.append(from_.this)
        sources.extend(j.this for j in select.args.get("joins") or [])
        direct = [s for s in sources if isinstance(s, exp.Table) and s.name.lower() not in cte_names]
        where = select.args.get("where")
        where_cols = {c.name.lower() for c in where.find_all(exp.Column)} if where else set()
        for t in direct:
            table = catalog.tables.get(t.name.lower())
            if table and table.time_column and table.time_column.lower() not in where_cols:
                errors.append(
                    f"{table.name} 는 시계열 테이블이라 WHERE 에 {table.time_column} 기간 조건이 필요합니다"
                )
    return errors


def _apply_limit(tree: exp.Expression, max_rows: int) -> exp.Expression:
    limit = tree.args.get("limit")
    current = None
    if limit is not None:
        value = limit.args.get("expression")
        if isinstance(value, exp.Literal) and value.is_int:
            current = int(value.this)
    if current is None or current > max_rows:
        tree = tree.limit(max_rows)  # 기존 LIMIT 을 바꾸거나 새로 붙임
    return tree


def fingerprint(sql_or_tree: str | exp.Expression) -> str:
    """값을 지운 정규화 SQL 해시. 같은 의도(값만 다름)의 SQL 은 같은 지문."""
    tree = sqlglot.parse_one(sql_or_tree, read=DIALECT) if isinstance(sql_or_tree, str) else sql_or_tree.copy()
    if tree.args.get("limit") is not None:
        tree.set("limit", None)
    tree = tree.transform(lambda n: exp.Placeholder() if isinstance(n, exp.Literal) else n)
    normalized = tree.sql(dialect=DIALECT, normalize=True, pretty=False).lower()
    return hashlib.sha1(normalized.encode()).hexdigest()
