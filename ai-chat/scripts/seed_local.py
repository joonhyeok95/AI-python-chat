"""(local·dev 전용) 최소 테스트 데이터 - 대화·SQL 실행 이력·평가(좋아요/별로예요)·검증 SQL.

평가 분석·RAG 관리 화면과 통합 테스트가 바로 돌 수 있게 한다.
  - 사용자 kim·lee·park, 대화 6개, 실행 12건 (지난 14일에 분산), 평가 10건 (좋아요 6 · 별로예요 4, 코멘트 포함)
  - SQL 은 실제로 실행해 행 수·시간을 채우고, 평가는 화면과 같은 규칙(app/feedback.py)으로 RAG 에 반영
  - 대화 ID 는 seed- 로 시작. 이미 있으면 건너뛴다 (--reset : seed- 데이터를 지우고 다시)

  APP_ENV=local python scripts/seed_local.py [--reset]
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from app import sqlguard  # noqa: E402
from app.catalog import load_catalog  # noqa: E402
from app.config import get_settings  # noqa: E402
from app.executor import OpsExecutor  # noqa: E402
from app.fake_llm import FakeLLM  # noqa: E402
from app.feedback import apply_feedback  # noqa: E402
from app.graph.nodes import Deps  # noqa: E402
from app.memory import ChatMemory  # noqa: E402
from app.search import Search  # noqa: E402
from app.store import AppStore  # noqa: E402

CPU_TOP = ("SELECT h.hostname, h.cluster, ROUND(AVG(m.cpu_usage_pct), 1) AS avg_cpu_pct FROM os_health_metrics m "
           "JOIN hosts h ON h.host_id = m.host_id WHERE m.ts >= NOW() - INTERVAL 1 HOUR "
           "GROUP BY h.hostname, h.cluster ORDER BY avg_cpu_pct DESC LIMIT 5")
CPU_MEM_PRODA = ("SELECT h.hostname, ROUND(AVG(m.cpu_usage_pct), 1) AS avg_cpu_pct, ROUND(AVG(m.mem_used_pct), 1) AS avg_mem_pct "
                 "FROM os_health_metrics m JOIN hosts h ON h.host_id = m.host_id "
                 "WHERE m.ts >= NOW() - INTERVAL 1 HOUR AND h.cluster = 'prod-a' GROUP BY h.hostname ORDER BY avg_cpu_pct DESC")
POD_RESTART = ("SELECT namespace, pod_name, MAX(restart_count) - MIN(restart_count) AS restarts FROM k8s_pod_metrics "
               "WHERE ts >= NOW() - INTERVAL 6 HOUR GROUP BY namespace, pod_name HAVING restarts > 0 ORDER BY restarts DESC")
POD_RESTART_WRONG = ("SELECT namespace, pod_name, MAX(restart_count) AS restarts FROM k8s_pod_metrics "
                     "WHERE ts >= NOW() - INTERVAL 6 HOUR GROUP BY namespace, pod_name ORDER BY restarts DESC")
LB_5XX = ("SELECT lb_name, SUM(http_5xx) AS errors_5xx, ROUND(100 * SUM(http_5xx) / NULLIF(SUM(http_2xx + http_3xx + http_4xx + http_5xx), 0), 2) "
          "AS error_rate_pct FROM lb_metrics WHERE ts >= CURDATE() AND lb_type = 'L7' GROUP BY lb_name ORDER BY error_rate_pct DESC")
LB_LATENCY = ("SELECT lb_name, ROUND(AVG(latency_p95_ms), 1) AS p95_ms, MAX(latency_p99_ms) AS max_p99_ms FROM lb_metrics "
              "WHERE ts >= NOW() - INTERVAL 3 HOUR GROUP BY lb_name ORDER BY p95_ms DESC")
VOLUME_FULL = ("SELECT volume_name, cluster, MAX(used_gb) AS used_gb, MAX(capacity_gb) AS capacity_gb, "
               "ROUND(100 * MAX(used_gb) / MAX(capacity_gb), 1) AS used_pct FROM storage_volume_metrics "
               "WHERE ts >= NOW() - INTERVAL 1 HOUR GROUP BY volume_name, cluster ORDER BY used_pct DESC")
ALERTS_FIRING = ("SELECT ts, source, target, severity, summary FROM alerts WHERE ts >= NOW() - INTERVAL 1 DAY "
                 "AND status = 'firing' ORDER BY ts DESC")
NODES_NOT_READY = "SELECT node_name, cluster, status, last_heartbeat FROM k8s_nodes WHERE status <> 'Ready'"
IOWAIT = ("SELECT h.hostname, MAX(m.cpu_iowait_pct) AS max_iowait_pct FROM os_health_metrics m JOIN hosts h ON h.host_id = m.host_id "
          "WHERE m.ts >= NOW() - INTERVAL 1 DAY GROUP BY h.hostname ORDER BY max_iowait_pct DESC LIMIT 5")

# (thread, user, days_ago, [(question, sql, path, approval, feedback(None/True/False), comment)])
SEED = [
    ("seed-kim-1", "kim", 13, [
        ("최근 1시간 CPU 사용률 높은 서버 5개", CPU_TOP, "adapt", "approved", True, None),
        ("최근 1시간 prod-a 클러스터 서버의 CPU 와 메모리 사용률", CPU_MEM_PRODA, "generate", "approved", True, "후속 질문도 잘 이해함"),
    ]),
    ("seed-kim-2", "kim", 9, [
        ("재시작 많은 파드", POD_RESTART_WRONG, "generate", "approved", False, "재시작 '증가량'이 아니라 누적값이 나옴"),
        ("최근 6시간 재시작이 늘어난 파드", POD_RESTART, "generate", "edited", True, "직접 고친 SQL"),
    ]),
    ("seed-lee-1", "lee", 7, [
        ("오늘 LB 5xx 오류율", LB_5XX, "reuse", "auto", True, None),
        ("최근 3시간 LB 응답 지연 p95", LB_LATENCY, "generate", "approved", None, None),
    ]),
    ("seed-lee-2", "lee", 4, [
        ("가득 찬 볼륨", VOLUME_FULL, "adapt", "approved", True, None),
        ("발생 중인 알림", ALERTS_FIRING, "generate", "approved", False, "critical 만 보고 싶었음"),
    ]),
    ("seed-park-1", "park", 2, [
        ("Ready 아닌 노드", NODES_NOT_READY, "generate", "approved", True, None),
        ("하루 동안 iowait 높은 서버", IOWAIT, "generate", "approved", False, "기간이 너무 김"),
    ]),
    ("seed-park-2", "park", 0, [
        ("CPU 높은 서버 top5", CPU_TOP, "reuse", "auto", False, "stg 서버는 빼야 함"),
        ("볼륨 사용률 높은 순", VOLUME_FULL, "reuse", "auto", None, None),
    ]),
]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="seed- 데이터를 지우고 다시 넣기")
    args = parser.parse_args()
    s = get_settings()
    if s.app_env == "prod":
        sys.exit("prod 에는 시드 데이터를 넣지 않습니다")
    store = AppStore(s)
    catalog = load_catalog()
    d = Deps(settings=s, llm=FakeLLM(), catalog=catalog, search=Search(s), executor=OpsExecutor(s), store=store,
             memory=ChatMemory(s, store), background=ThreadPoolExecutor(max_workers=1))

    with store.engine.begin() as conn:
        exists = conn.execute(text("SELECT COUNT(*) FROM conversation WHERE thread_id LIKE 'seed-%'")).scalar_one()
        if exists and not args.reset:
            print(f"[{s.app_env}] 시드 데이터가 이미 있습니다 ({exists}개 대화). 다시 넣으려면 --reset")
            return
        # --reset : seed 실행에 달린 평가를 먼저 되돌린 뒤(아래에서 RAG 점수도 원래대로) 지운다
        seeded = conn.execute(text("""
            SELECT f.run_id, f.user_id, f.liked, r.question, r.executed_sql FROM feedback f
            JOIN sql_run r ON r.run_id = f.run_id WHERE r.thread_id LIKE 'seed-%'""")).mappings().all()
    for f in seeded:  # 좋아요 +1 을 되돌림 (별로예요는 반대로) - RAG 점수를 시드 전 상태로
        if f["executed_sql"]:
            fp = sqlguard.fingerprint(f["executed_sql"])
            if d.search.get_vetted(fp):
                d.search.upsert_vetted(fp, f["question"], f["executed_sql"], [], "user_liked", catalog.schema_hash,
                                       -1 if f["liked"] else 1)
    with store.engine.begin() as conn:
        conn.execute(text("DELETE f FROM feedback f JOIN sql_run r ON r.run_id = f.run_id WHERE r.thread_id LIKE 'seed-%'"))
        for table in ("sql_run", "chat_message", "conversation"):
            conn.execute(text(f"DELETE FROM {table} WHERE thread_id LIKE 'seed-%'"))

    runs = likes = dislikes = 0
    for thread_id, user, days_ago, turns in SEED:
        store.ensure_conversation(thread_id, user, turns[0][0])
        for turn_no, (question, sql, path, approval, liked, comment) in enumerate(turns, start=1):
            checked = sqlguard.check(sql, catalog, s.sql_max_rows)
            if not checked.ok:
                raise SystemExit(f"시드 SQL 검사 실패: {question} {checked.errors}")
            res = d.executor.run(checked.sql)
            run_id = store.save_run(thread_id=thread_id, turn_no=turn_no, user_id=user, question=question,
                                    generated_sql=sql, executed_sql=checked.sql, path=path, vetted_id=None,
                                    approval=approval, row_count=res.row_count, duration_ms=res.duration_ms, error=None)
            store.save_turn(thread_id, turn_no, question, question, f"(시드) 조회 결과 {res.row_count}행입니다.", run_id)
            runs += 1
            if liked is not None:
                apply_feedback(d, store.get_run(run_id), user, liked, comment)
                likes += int(liked)
                dislikes += int(not liked)
        # 날짜 분산 (분석 화면의 일별 추이용)
        with store.engine.begin() as conn:
            for table in ("conversation", "chat_message", "sql_run"):
                conn.execute(text(f"UPDATE {table} SET created_at = created_at - INTERVAL :d DAY WHERE thread_id = :t"),
                             {"d": days_ago, "t": thread_id})
            conn.execute(text("UPDATE conversation SET updated_at = created_at WHERE thread_id = :t"), {"t": thread_id})
            conn.execute(text("""UPDATE feedback f JOIN sql_run r ON r.run_id = f.run_id
                                 SET f.created_at = r.created_at + INTERVAL 2 MINUTE WHERE r.thread_id = :t"""), {"t": thread_id})
    d.background.shutdown()
    print(f"[{s.app_env}] 시드 완료 : 대화 {len(SEED)}개, 실행 {runs}건, 평가 {likes + dislikes}건 (좋아요 {likes} · 별로예요 {dislikes})")


if __name__ == "__main__":
    main()
