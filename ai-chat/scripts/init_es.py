"""ES 인덱스 생성 + 컬럼 카탈로그·용어집·초기 검증 SQL 적재.

  APP_ENV=local python scripts/init_es.py            # 없으면 만들고 적재 (여러 번 실행해도 됨)
  APP_ENV=local python scripts/init_es.py --recreate # 인덱스를 지우고 다시 (검증 SQL 도 지워짐 - 주의)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import sqlguard  # noqa: E402
from app.catalog import load_catalog, load_seed_vetted  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.search import Search  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--recreate", action="store_true", help="인덱스 삭제 후 다시 만들기")
    args = parser.parse_args()
    s = get_settings()
    if args.recreate and s.app_env == "prod":
        sys.exit("prod 에서는 --recreate 를 쓰지 않습니다 (좋아요로 쌓인 검증 SQL 이 사라짐)")
    search = Search(s)
    catalog = load_catalog()
    search.ensure_indices(recreate=args.recreate)
    print(f"[{s.app_env}] 컬럼 {search.load_catalog(catalog)}개, 용어 {search.load_glossary()}개 적재 (schema_hash {catalog.schema_hash})")
    seeded = 0
    for item in load_seed_vetted():
        checked = sqlguard.check(item["sql"], catalog, s.sql_max_rows)
        if not checked.ok:
            print(f"  ! 검증 SQL 검사 실패 - 건너뜀: {item['question']} {checked.errors}")
            continue
        fp = sqlguard.fingerprint(item["sql"])
        if search.get_vetted(fp) is None:
            search.upsert_vetted(fp, item["question"], item["sql"].strip(), checked.tables, "verified", catalog.schema_hash, 0)
            seeded += 1
    print(f"  초기 검증 SQL {seeded}건 추가")


if __name__ == "__main__":
    main()
