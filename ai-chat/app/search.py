"""Elasticsearch 검색 - 검증 SQL(vetted_sql) · 컬럼 카탈로그(schema_columns) · 용어집(glossary).

- 한국어 BM25 (nori). 벡터 검색은 임베딩 모델을 정하면 dense_vector 필드 + 하이브리드로 추가
- 인덱스 이름에 환경 접두어 (ES_INDEX_PREFIX : gsre-local / gsre-dev / gsre-prod)
- 질문 변형 여러 개로 검색해 문서별 최고 점수로 합친다
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from elasticsearch import Elasticsearch, NotFoundError

from app.catalog import Catalog, load_glossary
from app.config import Settings

ANALYSIS = {
    "analyzer": {
        "ko": {"type": "custom", "tokenizer": "ko_tok", "filter": ["lowercase", "nori_part_of_speech"]},
    },
    "tokenizer": {"ko_tok": {"type": "nori_tokenizer", "decompound_mode": "mixed"}},
}

MAPPINGS = {
    "vetted_sql": {
        "properties": {
            "question": {"type": "text", "analyzer": "ko"},
            "paraphrases": {"type": "text", "analyzer": "ko"},
            "sql": {"type": "text", "index": False},
            "tables": {"type": "keyword"},
            "trust": {"type": "keyword"},          # verified / user_liked / demoted
            "like_count": {"type": "integer"},
            "schema_hash": {"type": "keyword"},
            "updated_at": {"type": "date"},
        }
    },
    "schema_columns": {
        "properties": {
            "table": {"type": "keyword"},
            "column": {"type": "keyword"},
            "text": {"type": "text", "analyzer": "ko"},   # 테이블 설명 + 컬럼 설명 + 동의어 + 값
        }
    },
    "glossary": {
        "properties": {
            "term": {"type": "keyword"},
            "aliases": {"type": "keyword"},
            "text": {"type": "text", "analyzer": "ko"},
        }
    },
}

TRUST_BOOST = {"verified": 2.0, "user_liked": 1.0}


@dataclass
class VettedHit:
    vetted_id: str
    question: str
    sql: str
    tables: list[str]
    trust: str
    score: float


class Search:
    def __init__(self, settings: Settings, client: Elasticsearch | None = None) -> None:
        self.s = settings
        self.es = client or Elasticsearch(
            settings.es_url,
            api_key=settings.es_api_key.get_secret_value() if settings.es_api_key else None,
            verify_certs=settings.es_verify_certs,
            request_timeout=10,
        )
        self._glossary: list[dict] | None = None

    # ------------------------------------------------------------------ 인덱스
    def ensure_indices(self, recreate: bool = False) -> None:
        for name, mapping in MAPPINGS.items():
            index = self.s.index(name)
            if recreate:
                self.es.indices.delete(index=index, ignore_unavailable=True)
            if not self.es.indices.exists(index=index):
                self.es.indices.create(index=index, settings={"analysis": ANALYSIS}, mappings=mapping)

    def load_catalog(self, catalog: Catalog) -> int:
        index = self.s.index("schema_columns")
        count = 0
        for col in catalog.all_columns():
            table = catalog.tables[col.table]
            text = " ".join([table.name, table.desc, col.name, col.desc, " ".join(col.syn), " ".join(col.values)])
            self.es.index(index=index, id=col.key, document={"table": col.table, "column": col.name, "text": text})
            count += 1
        self.es.indices.refresh(index=index)
        return count

    def load_glossary(self) -> int:
        index = self.s.index("glossary")
        items = load_glossary()
        for item in items:
            aliases = [str(a) for a in item.get("aliases", [])]
            self.es.index(index=index, id=item["term"], document={
                "term": item["term"], "aliases": aliases,
                "text": " ".join([item["term"], *aliases, item.get("note", "")]),
            })
        self.es.indices.refresh(index=index)
        return len(items)

    # ------------------------------------------------------------------ 검색
    def search_vetted(self, queries: list[str], schema_hash: str, k: int = 3) -> list[VettedHit]:
        best: dict[str, VettedHit] = {}
        for q in queries:
            resp = self.es.search(index=self.s.index("vetted_sql"), size=k, query={
                "function_score": {
                    "query": {"bool": {
                        "must": [{"multi_match": {"query": q, "fields": ["question^2", "paraphrases"]}}],
                        "filter": [{"term": {"schema_hash": schema_hash}}],
                        "must_not": [{"term": {"trust": "demoted"}}],
                    }},
                    "functions": [
                        {"filter": {"term": {"trust": t}}, "weight": w} for t, w in TRUST_BOOST.items()
                    ],
                    "score_mode": "max", "boost_mode": "multiply",
                }
            })
            for h in resp["hits"]["hits"]:
                src = h["_source"]
                hit = VettedHit(h["_id"], src["question"], src["sql"], src.get("tables", []), src.get("trust", ""), h["_score"])
                if h["_id"] not in best or best[h["_id"]].score < hit.score:
                    best[h["_id"]] = hit
        return sorted(best.values(), key=lambda x: x.score, reverse=True)[:k]

    def search_columns(self, queries: list[str], k: int = 25) -> list[str]:
        scores: dict[str, float] = {}
        for q in queries:
            resp = self.es.search(index=self.s.index("schema_columns"), size=k, query={"match": {"text": q}})
            for h in resp["hits"]["hits"]:
                scores[h["_id"]] = max(scores.get(h["_id"], 0.0), h["_score"])
        return [key for key, _ in sorted(scores.items(), key=lambda x: x[1], reverse=True)[:k]]

    def glossary_hints(self, text: str) -> list[str]:
        """질문에 나온 용어의 동의어 (질문 보완·검색 확장 힌트)."""
        if self._glossary is None:
            self._glossary = load_glossary()
        lowered = text.lower()
        hints = []
        for item in self._glossary:
            words = [item["term"], *[str(a) for a in item.get("aliases", [])]]
            if any(w.lower() in lowered for w in words):
                note = f" ({item['note']})" if item.get("note") else ""
                hints.append(f"{item['term']} = {', '.join(words[1:])}{note}")
        return hints

    # ------------------------------------------------------------------ 검증 SQL 관리 (관리자 화면)
    def list_vetted(self, q: str | None, trust: str | None, page: int, size: int) -> dict:
        # 질문·바꿔 말한 질문(nori) + 테이블 이름 (sql 원문은 색인하지 않음)
        must = [{"bool": {"should": [
            {"multi_match": {"query": q, "fields": ["question^2", "paraphrases"]}},
            {"term": {"tables": q.strip().lower()}},
        ], "minimum_should_match": 1}}] if q else [{"match_all": {}}]
        filters = [{"term": {"trust": trust}}] if trust else []
        resp = self.es.search(
            index=self.s.index("vetted_sql"), from_=page * size, size=size, track_total_hits=True,
            query={"bool": {"must": must, "filter": filters}},
            sort=None if q else [{"updated_at": {"order": "desc"}}],
        )
        items = [{"vetted_id": h["_id"], **h["_source"]} for h in resp["hits"]["hits"]]
        counts = self.es.search(index=self.s.index("vetted_sql"), size=0,
                                aggs={"trust": {"terms": {"field": "trust"}}})["aggregations"]["trust"]["buckets"]
        return {"total": resp["hits"]["total"]["value"], "page": page, "size": size, "items": items,
                "trust_counts": {b["key"]: b["doc_count"] for b in counts}}

    def save_vetted(self, vetted_id: str, doc: dict) -> None:
        doc = {**doc, "updated_at": dt.datetime.now(dt.timezone.utc).isoformat()}
        self.es.index(index=self.s.index("vetted_sql"), id=vetted_id, document=doc, refresh="wait_for")

    def delete_vetted(self, vetted_id: str) -> bool:
        try:
            self.es.delete(index=self.s.index("vetted_sql"), id=vetted_id, refresh="wait_for")
            return True
        except NotFoundError:
            return False

    # ------------------------------------------------------------------ 검증 SQL 적재
    def get_vetted(self, vetted_id: str) -> dict | None:
        try:
            return self.es.get(index=self.s.index("vetted_sql"), id=vetted_id)["_source"]
        except NotFoundError:
            return None

    def upsert_vetted(self, vetted_id: str, question: str, sql: str, tables: list[str], trust: str,
                      schema_hash: str, like_delta: int = 1) -> dict:
        """같은 지문이면 질문을 바꿔 말한 표현에 추가하고 좋아요 수를 올린다."""
        index = self.s.index("vetted_sql")
        now = dt.datetime.now(dt.timezone.utc).isoformat()
        existing = self.get_vetted(vetted_id)
        if existing:
            paraphrases = existing.get("paraphrases", [])
            if question != existing["question"] and question not in paraphrases:
                paraphrases.append(question)
            doc = {**existing, "paraphrases": paraphrases[-20:],
                   "like_count": existing.get("like_count", 0) + like_delta, "updated_at": now}
            if existing.get("trust") == "verified":
                doc["trust"] = "verified"
            elif doc["like_count"] <= 0:
                doc["trust"] = "demoted"
            else:
                doc["trust"] = trust
        else:
            doc = {"question": question, "paraphrases": [], "sql": sql, "tables": tables, "trust": trust,
                   "like_count": like_delta, "schema_hash": schema_hash, "updated_at": now}
        self.es.index(index=index, id=vetted_id, document=doc, refresh="wait_for")
        return doc
