"""질의 대상 스키마 카탈로그 (catalog/schema_catalog.yaml).

SQL 생성 프롬프트에는 질문과 관련된 컬럼 + 항상 넣는 컬럼(키·시간·조인)만 넣는다 (컬럼이 많아서).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

CATALOG_DIR = Path(__file__).resolve().parent.parent / "catalog"


@dataclass(frozen=True)
class Column:
    table: str
    name: str
    desc: str
    unit: str | None = None
    syn: tuple[str, ...] = ()
    values: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.table}.{self.name}"

    def line(self) -> str:
        parts = [f"{self.name} -- {self.desc}"]
        if self.unit:
            parts.append(f"단위 {self.unit}")
        if self.values:
            parts.append("값: " + ", ".join(self.values))
        return " | ".join(parts)


@dataclass(frozen=True)
class Table:
    name: str
    desc: str
    time_column: str | None
    always: tuple[str, ...]
    joins: tuple[str, ...]
    columns: dict[str, Column] = field(default_factory=dict)


@dataclass(frozen=True)
class Catalog:
    database: str
    tables: dict[str, Table]
    schema_hash: str

    def all_columns(self) -> list[Column]:
        return [c for t in self.tables.values() for c in t.columns.values()]

    def render(self, column_keys: set[str]) -> str:
        """선택된 컬럼(+항상 넣는 컬럼)으로 프롬프트용 스키마 설명을 만든다.

        선택 컬럼이 하나도 없는 테이블은 이름·설명만 (다른 테이블이 있다는 것은 알게).
        """
        out: list[str] = []
        for t in self.tables.values():
            picked = [c for c in t.columns.values() if c.key in column_keys or c.name in t.always]
            has_selected = any(c.key in column_keys for c in t.columns.values())
            header = f"TABLE {t.name} -- {t.desc}"
            if t.time_column:
                header += f" [시계열: WHERE 에 {t.time_column} 조건 필수]"
            out.append(header)
            if has_selected:
                out.extend(f"  {c.line()}" for c in picked)
                out.extend(f"  JOIN {j}" for j in t.joins)
            else:
                out.append(f"  (관련 컬럼 없음 - 필요하면 {', '.join(t.always)} 등)")
        return "\n".join(out)


@lru_cache
def load_catalog() -> Catalog:
    raw = yaml.safe_load((CATALOG_DIR / "schema_catalog.yaml").read_text(encoding="utf-8"))
    tables: dict[str, Table] = {}
    for tname, t in raw["tables"].items():
        cols = {
            cname: Column(
                table=tname, name=cname, desc=c.get("desc", ""), unit=c.get("unit"),
                syn=tuple(c.get("syn", [])), values=tuple(str(v) for v in c.get("values", [])),
            )
            for cname, c in t["columns"].items()
        }
        tables[tname] = Table(
            name=tname, desc=t.get("desc", ""), time_column=t.get("time_column"),
            always=tuple(t.get("always", [])), joins=tuple(t.get("joins", [])), columns=cols,
        )
    # 구조(테이블·컬럼 이름)가 바뀔 때만 바뀌는 해시 - 설명 수정은 검증 SQL 을 무효화하지 않음
    shape = {t.name: sorted(t.columns) for t in tables.values()}
    schema_hash = hashlib.sha1(json.dumps(shape, sort_keys=True).encode()).hexdigest()[:16]
    return Catalog(database=raw["database"], tables=tables, schema_hash=schema_hash)


def load_glossary() -> list[dict]:
    return yaml.safe_load((CATALOG_DIR / "glossary.yaml").read_text(encoding="utf-8")) or []


def load_seed_vetted() -> list[dict]:
    return yaml.safe_load((CATALOG_DIR / "seed_vetted.yaml").read_text(encoding="utf-8")) or []
