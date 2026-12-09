"""가짜 LLM (LLM_PROVIDER=fake, local·테스트 전용).

Claude 인증 없이 화면·그래프·HITL 흐름을 확인하기 위한 것. 키워드로 정해진 답을 돌려준다.
- "상태" 만 있는 질문 → 모호 (추천 질문 제시)
- 검증 SQL 후보의 질문과 똑같으면 → 재사용
- cpu / 파드·재시작 / 5xx·lb / 알림 / 볼륨 → 정해진 SQL, 그 밖 → 호스트 목록
"""

from __future__ import annotations

import re
from typing import TypeVar

from pydantic import BaseModel

from app.schemas import AssessOut, ConversationSummary, RewriteOut, SqlCandidate, SummaryOut

T = TypeVar("T", bound=BaseModel)

SQLS = [
    (("cpu", "씨피유"), "SELECT h.hostname, ROUND(AVG(m.cpu_usage_pct), 1) AS avg_cpu_pct FROM os_health_metrics m "
     "JOIN hosts h ON h.host_id = m.host_id WHERE m.ts >= NOW() - INTERVAL 1 HOUR GROUP BY h.hostname ORDER BY avg_cpu_pct DESC"),
    (("파드", "pod", "재시작"), "SELECT namespace, pod_name, MAX(restart_count) - MIN(restart_count) AS restarts FROM k8s_pod_metrics "
     "WHERE ts >= NOW() - INTERVAL 1 HOUR GROUP BY namespace, pod_name ORDER BY restarts DESC"),
    (("5xx", "lb", "로드밸런서"), "SELECT lb_name, SUM(http_5xx) AS errors_5xx FROM lb_metrics WHERE ts >= NOW() - INTERVAL 1 HOUR "
     "GROUP BY lb_name ORDER BY errors_5xx DESC"),
    (("알림", "alert"), "SELECT ts, severity, target, summary FROM alerts WHERE ts >= NOW() - INTERVAL 1 DAY ORDER BY ts DESC"),
    (("볼륨", "스토리지", "storage"), "SELECT volume_name, MAX(used_gb) AS used_gb, MAX(capacity_gb) AS capacity_gb "
     "FROM storage_volume_metrics WHERE ts >= NOW() - INTERVAL 1 HOUR GROUP BY volume_name"),
]


def _question(user: str) -> str:
    m = re.search(r"\[(?:이번 질문|질문)\]\n(.+)", user)
    return (m.group(1) if m else user).strip()


class FakeLLM:
    def structured(self, role: str, system: str, user: str, out: type[T]) -> T:
        q = _question(user)
        if out is RewriteOut:
            if any(w in q for w in ("안녕", "도움말", "사용법")):
                return RewriteOut(is_data_question=False, standalone_question=q, search_queries=[],
                                  assumed_defaults=[], chat_reply="안녕하세요. 운영 지표를 물어보세요. 예) 최근 1시간 CPU 높은 서버")
            defaults = [] if re.search(r"(시간|일|오늘|어제|주)", q) else ["기간: 최근 1시간"]
            return RewriteOut(is_data_question=True, standalone_question=q, search_queries=[q],
                              assumed_defaults=defaults)  # type: ignore[return-value]
        if out is AssessOut:
            candidates = re.findall(r"^\d+\. 질문: (.+)$", user, re.M)
            if q.strip() in ("상태", "상태 알려줘", "상태?"):
                return AssessOut(decision="ambiguous", reason="무엇의 상태인지 정해지지 않음",
                                 clarifying_options=["최근 1시간 호스트 CPU·메모리 상태", "현재 쿠버네티스 노드 상태",
                                                     "현재 발생 중인 알림"])  # type: ignore[return-value]
            for i, c in enumerate(candidates):
                if c.strip() == q:
                    return AssessOut(decision="reuse", reuse_index=i, reason="같은 질문")  # type: ignore[return-value]
            return AssessOut(decision="generate", reason="새 질문")  # type: ignore[return-value]
        if out is SqlCandidate:
            lowered = q.lower()
            sql = next((s for keys, s in SQLS if any(k in lowered for k in keys)),
                       "SELECT hostname, cluster, status FROM hosts ORDER BY hostname")
            return SqlCandidate(sql=sql, explanation=f"(가짜 LLM) '{q}' 에 맞춰 조회합니다.",
                                assumptions=["가짜 LLM 이 키워드로 고른 SQL"], confidence="medium")  # type: ignore[return-value]
        if out is SummaryOut:
            return SummaryOut(summary=ConversationSummary(topic="(가짜 요약) " + q[:50]))  # type: ignore[return-value]
        raise NotImplementedError(out.__name__)

    def text(self, role: str, system: str, user: str) -> str:
        m = re.search(r'"total_rows": (\d+)', user)
        return f"(가짜 LLM 답변) 조회 결과 {m.group(1) if m else 0}행입니다. 표를 확인하세요."
