import pytest

from app import sqlguard
from app.catalog import load_catalog, load_seed_vetted

CAT = load_catalog()


@pytest.mark.parametrize("item", load_seed_vetted(), ids=lambda i: i["question"])
def test_초기_검증_SQL_은_모두_통과(item):
    assert sqlguard.check(item["sql"], CAT, 1000).ok


@pytest.mark.parametrize("sql, reason", [
    ("DELETE FROM hosts", "SELECT"),
    ("SELECT 1; SELECT 2", "한 문장"),
    ("SELECT * FROM mysql.user", "다른 스키마"),
    ("SELECT * FROM information_schema.tables", "다른 스키마"),
    ("SELECT SLEEP(10) FROM hosts", "SLEEP"),
    ("SELECT BENCHMARK(1000000, MD5('a')) FROM hosts", "BENCHMARK"),
    ("SELECT * FROM os_health_metrics", "시계열"),
    ("SELECT h.hostname FROM hosts h JOIN lb_metrics l ON 1=1 WHERE h.host_id = 1", "시계열"),
    ("SELECT * FROM unknown_table", "없는 테이블"),
    ("SELECT * INTO OUTFILE '/tmp/x' FROM hosts", ""),
])
def test_위험하거나_규칙에_어긋난_SQL_은_거부(sql, reason):
    result = sqlguard.check(sql, CAT, 1000)
    assert not result.ok
    assert any(reason in e for e in result.errors)


def test_LIMIT_이_없거나_상한보다_크면_상한으로():
    assert sqlguard.check("SELECT * FROM hosts", CAT, 100).sql.endswith("LIMIT 100")
    assert sqlguard.check("SELECT * FROM hosts LIMIT 99999", CAT, 100).sql.endswith("LIMIT 100")
    assert sqlguard.check("SELECT * FROM hosts LIMIT 5", CAT, 100).sql.endswith("LIMIT 5")


def test_CTE_와_서브쿼리도_시간_조건을_각각_검사():
    ok = "WITH x AS (SELECT host_id FROM os_health_metrics WHERE ts > NOW() - INTERVAL 1 HOUR) SELECT * FROM x"
    bad = "SELECT * FROM hosts WHERE host_id IN (SELECT host_id FROM os_health_metrics)"
    assert sqlguard.check(ok, CAT, 10).ok
    assert not sqlguard.check(bad, CAT, 10).ok


def test_값만_다른_SQL_은_같은_지문():
    a = sqlguard.fingerprint("SELECT * FROM hosts WHERE cluster = 'prod-a' LIMIT 5")
    b = sqlguard.fingerprint("select * from hosts where cluster='stg'")
    c = sqlguard.fingerprint("SELECT * FROM hosts WHERE env = 'prod-a'")
    assert a == b
    assert a != c
