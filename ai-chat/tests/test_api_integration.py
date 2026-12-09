"""API 통합 테스트 - local 인프라(MySQL·ES·Redis, infra/docker-compose) 필요. 없으면 건너뜀.

- LLM 은 가짜(LLM_PROVIDER=fake), ES 인덱스는 테스트 전용(gsre-test-*), MySQL 데이터는 pytest- 로 시작
- 평가 규칙 : 사용자·답변당 1건, 같은 평가 반복은 변화 없음, 좋아요↔별로예요 전환은 ±2, 동시 클릭도 1번만
- 관리자 API : 권한, 검증 SQL 등록·수정(지문 변경)·삭제, SQL 검사, 실행 이력 등록, 평가 요약
"""

import os
import uuid
from concurrent.futures import ThreadPoolExecutor

os.environ.update(APP_ENV="local", LLM_PROVIDER="fake", ES_INDEX_PREFIX="gsre-test", ADMIN_USERS="pytest-admin",
                  CHECKPOINTER="memory")

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app.config import get_settings  # noqa: E402

get_settings.cache_clear()

from app import sqlguard  # noqa: E402

SQL = ("SELECT h.hostname, ROUND(AVG(m.cpu_usage_pct), 1) AS avg_cpu FROM os_health_metrics m "
       "JOIN hosts h ON h.host_id = m.host_id WHERE m.ts >= NOW() - INTERVAL 1 HOUR GROUP BY h.hostname")
SQL2 = "SELECT hostname, cluster FROM hosts WHERE env = 'prod'"
SQL3 = "SELECT hostname, cluster, status FROM hosts WHERE env = 'stg'"


@pytest.fixture(scope="module")
def client():
    try:
        from fastapi.testclient import TestClient

        from app.main import app
        from app.search import Search

        search = Search(get_settings())
        search.es.info()
        search.ensure_indices(recreate=True)
        with TestClient(app) as c:
            yield c
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"local 인프라 없음: {e}")
    finally:
        _cleanup()


def _cleanup():
    try:
        from app.main import app

        d = app.state.deps
        with d.store.engine.begin() as conn:
            conn.execute(text("DELETE f FROM feedback f JOIN sql_run r ON r.run_id = f.run_id WHERE r.thread_id LIKE 'pytest-%'"))
            for t in ("sql_run", "chat_message", "conversation"):
                conn.execute(text(f"DELETE FROM {t} WHERE thread_id LIKE 'pytest-%'"))
            conn.execute(text("DELETE FROM vetted_sql_meta WHERE created_by LIKE 'pytest-%'"))
        d.search.es.indices.delete(index="gsre-test-*", ignore_unavailable=True)
    except Exception:  # noqa: BLE001
        pass


def _run(client, user: str, sql: str = SQL, question: str = "CPU 높은 서버") -> int:
    d = client.app.state.deps
    thread = "pytest-" + uuid.uuid4().hex[:8]
    d.store.ensure_conversation(thread, user, question)
    checked = sqlguard.check(sql, d.catalog, 1000)
    return d.store.save_run(thread_id=thread, turn_no=1, user_id=user, question=question, generated_sql=sql,
                            executed_sql=checked.sql, path="generate", vetted_id=None, approval="approved",
                            row_count=1, duration_ms=1, error=None)


def _like_count(client, sql: str):
    doc = client.app.state.deps.search.get_vetted(sqlguard.fingerprint(sql))
    return None if doc is None else (doc["like_count"], doc["trust"])


def _fb(client, run_id, user, liked):
    return client.post(f"/api/runs/{run_id}/feedback", json={"liked": liked}, headers={"X-User-Id": user})


def test_평가는_사용자_답변당_1번_같은_평가_반복은_변화없음(client):
    run_id = _run(client, "pytest-u1")
    first = _fb(client, run_id, "pytest-u1", True).json()
    again = _fb(client, run_id, "pytest-u1", True).json()
    assert first["changed"] and first["previous"] is None and first["in_rag"]
    assert not again["changed"] and again["previous"] is True
    assert _like_count(client, SQL) == (1, "user_liked")


def test_좋아요에서_별로예요로_바꾸면_이전_평가를_대체(client):
    run_id = _run(client, "pytest-u2", SQL2, "prod 서버")
    _fb(client, run_id, "pytest-u2", True)
    switched = _fb(client, run_id, "pytest-u2", False).json()
    again = _fb(client, run_id, "pytest-u2", False).json()
    assert switched["changed"] and switched["previous"] is True and not switched["in_rag"]
    assert not again["changed"]
    assert _like_count(client, SQL2) == (-1, "demoted")   # +1 → -1 (좋아요 지우고 별로예요)
    back = _fb(client, run_id, "pytest-u2", True).json()
    assert back["changed"] and back["in_rag"]
    assert _like_count(client, SQL2) == (1, "user_liked")
    with client.app.state.deps.store.engine.connect() as conn:
        n = conn.execute(text("SELECT COUNT(*) FROM feedback WHERE run_id = :r"), {"r": run_id}).scalar_one()
    assert n == 1


def test_동시에_여러번_눌러도_한번만_반영(client):
    run_id = _run(client, "pytest-u3", SQL3, "stg 서버")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda _: _fb(client, run_id, "pytest-u3", True).json(), range(6)))
    assert sum(r["changed"] for r in results) == 1
    assert _like_count(client, SQL3) == (1, "user_liked")


def test_다른_사용자의_답변은_평가할_수_없음(client):
    run_id = _run(client, "pytest-u4")
    assert _fb(client, run_id, "pytest-other", True).status_code == 404


def test_관리자가_아니면_관리자_API_403(client):
    r = client.get("/api/admin/vetted", headers={"X-User-Id": "pytest-u1"})
    assert r.status_code == 403
    me = client.get("/api/me", headers={"X-User-Id": "pytest-admin"}).json()
    assert me == {"user": "pytest-admin", "admin": True}


def test_검증_SQL_등록_수정_삭제(client):
    h = {"X-User-Id": "pytest-admin"}
    created = client.post("/api/admin/vetted", headers=h, json={
        "question": "prod-b 호스트", "sql": "SELECT hostname FROM hosts WHERE cluster = 'prod-b'", "paraphrases": ["prod-b 서버 목록"]})
    assert created.status_code == 201
    vid = created.json()["vetted_id"]
    dup = client.post("/api/admin/vetted", headers=h, json={"question": "중복", "sql": "SELECT hostname FROM hosts WHERE cluster = 'x'"})
    assert dup.status_code == 409   # 값만 다른 SQL 은 같은 지문
    bad = client.post("/api/admin/vetted", headers=h, json={"question": "위험", "sql": "SELECT * FROM os_health_metrics"})
    assert bad.status_code == 400

    same = client.put(f"/api/admin/vetted/{vid}", headers=h, json={
        "question": "prod-b 호스트 목록", "sql": "SELECT hostname FROM hosts WHERE cluster = 'prod-b'", "trust": "verified"})
    assert same.json()["vetted_id"] == vid and same.json()["previous_id"] is None
    moved = client.put(f"/api/admin/vetted/{vid}", headers=h, json={
        "question": "prod-b 호스트 목록", "sql": "SELECT hostname, zone FROM hosts WHERE cluster = 'prod-b'"})
    new_id = moved.json()["vetted_id"]
    assert new_id != vid and moved.json()["previous_id"] == vid
    assert client.app.state.deps.search.get_vetted(vid) is None

    listed = client.get("/api/admin/vetted", headers=h, params={"q": "prod-b"}).json()
    assert any(i["vetted_id"] == new_id and not i["stale"] for i in listed["items"])
    assert client.delete(f"/api/admin/vetted/{new_id}", headers=h).status_code == 200
    assert client.delete(f"/api/admin/vetted/{new_id}", headers=h).status_code == 404


def test_SQL_검사와_미리보기(client):
    h = {"X-User-Id": "pytest-admin"}
    ok = client.post("/api/admin/sql/check", headers=h, json={"sql": SQL2}).json()
    bad = client.post("/api/admin/sql/check", headers=h, json={"sql": "DELETE FROM hosts"}).json()
    assert ok["ok"] and ok["preview"]["columns"] == ["hostname", "cluster"]
    assert not bad["ok"] and bad["errors"]


def test_별로예요_받은_실행을_고쳐서_검증_SQL_로_등록(client):
    run_id = _run(client, "pytest-u5", "SELECT hostname FROM hosts", "모든 서버")
    _fb(client, run_id, "pytest-u5", False)
    h = {"X-User-Id": "pytest-admin"}
    r = client.post(f"/api/admin/runs/{run_id}/promote", headers=h,
                    json={"sql": "SELECT hostname, cluster, status FROM hosts ORDER BY hostname"})
    assert r.status_code == 201 and r.json()["trust"] == "verified"
    items = client.get("/api/admin/feedback", headers=h, params={"liked": False}).json()["items"]
    assert any(i["run_id"] == run_id and i["comment"] is None for i in items)


def test_평가_요약(client):
    s = client.get("/api/admin/feedback/summary", headers={"X-User-Id": "pytest-admin"}, params={"days": 30}).json()
    assert s["total"] >= 4 and s["likes"] >= 2 and s["dislikes"] >= 1
    assert {"daily", "by_path", "by_approval", "by_table", "like_rate", "vetted_counts"} <= set(s)
    assert any(t["name"] == "hosts" for t in s["by_table"])


def _sse_events(client, path, body, user):
    with client.stream("POST", path, json=body, headers={"X-User-Id": user}) as r:
        if r.status_code != 200:
            return r.status_code, []
        return 200, [line[6:].strip() for line in r.iter_lines() if line.startswith("event:")]


def test_중간에_멈춘_대화는_새_질문을_막지_않고_진짜_승인_대기만_막음(client, monkeypatch):
    from app.fake_llm import FakeLLM
    from app.llm import LLMError

    thread = "pytest-" + uuid.uuid4().hex[:8]
    calls = {"n": 0}
    original = FakeLLM.structured

    def flaky(self, role, system, user, out):
        calls["n"] += 1
        if calls["n"] == 1:
            raise LLMError("혼잡 (테스트)")
        return original(self, role, system, user, out)

    monkeypatch.setattr(FakeLLM, "structured", flaky)
    status, events = _sse_events(client, f"/api/chat/{thread}", {"question": "볼륨 사용량"}, "pytest-u6")
    assert status == 200 and "error" in events                       # 첫 실행은 LLM 오류로 중간에 멈춤
    assert client.get(f"/api/chat/{thread}/pending", headers={"X-User-Id": "pytest-u6"}).json() is None

    status, events = _sse_events(client, f"/api/chat/{thread}", {"question": "볼륨 사용량"}, "pytest-u6")
    assert status == 200 and "interrupt" in events                    # 막히지 않고 승인 카드까지 진행
    pending = client.get(f"/api/chat/{thread}/pending", headers={"X-User-Id": "pytest-u6"}).json()
    assert pending["node"] == "approve" and pending["payload"]["type"] == "approval"

    status, _ = _sse_events(client, f"/api/chat/{thread}", {"question": "다른 질문"}, "pytest-u6")
    assert status == 409                                              # 진짜 승인 대기는 막음
    status, events = _sse_events(client, f"/api/chat/{thread}/resume", {"approval": {"action": "approve"}}, "pytest-u6")
    assert "answer" in events


def test_채팅_삭제는_사용자에게만_숨기고_DB_에는_남김(client):
    user = "pytest-u7"
    run_id = _run(client, user, SQL3, "stg 서버 삭제 테스트")
    d = client.app.state.deps
    thread = d.store.get_run(run_id)["thread_id"]
    h = {"X-User-Id": user}
    assert any(t["thread_id"] == thread for t in client.get("/api/threads", headers=h).json())
    assert client.delete(f"/api/threads/{thread}", headers={"X-User-Id": "pytest-other"}).status_code == 404
    assert client.delete(f"/api/threads/{thread}", headers=h).status_code == 200
    assert client.delete(f"/api/threads/{thread}", headers=h).status_code == 404       # 두 번째는 이미 삭제
    assert not any(t["thread_id"] == thread for t in client.get("/api/threads", headers=h).json())
    assert client.get(f"/api/threads/{thread}/messages", headers=h).status_code == 404
    status, _ = _sse_events(client, f"/api/chat/{thread}", {"question": "다시"}, user)
    assert status == 404
    with d.store.engine.connect() as conn:  # DB 에는 남아 있음
        row = conn.execute(text("SELECT deleted_at FROM conversation WHERE thread_id = :t"), {"t": thread}).one()
        runs = conn.execute(text("SELECT COUNT(*) FROM sql_run WHERE thread_id = :t"), {"t": thread}).scalar_one()
    assert row.deleted_at is not None and runs == 1
