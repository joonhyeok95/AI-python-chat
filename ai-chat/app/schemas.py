"""그래프·LLM 입출력 모델."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Turn(BaseModel):
    """Redis 에 보관하는 최근 턴 (프롬프트에 그대로 넣음)."""

    turn_no: int
    question: str               # 보완된 질문
    sql: str | None = None
    result_brief: str = ""      # "12행 - node-07 CPU 92% …"
    answer: str = ""


class Filter(BaseModel):
    name: str    # cluster, 기간 …
    value: str   # prod-a, 최근 1시간 …


class ConversationSummary(BaseModel):
    """3턴 밖의 누적 맥락 - 후속 질문이 조건을 이어받을 수 있게 구조로 보관.

    (구조화 출력은 자유 키 객체보다 목록이 안정적이라 필터는 name/value 목록)
    """

    topic: str = ""
    active_filters: list[Filter] = Field(default_factory=list)
    entities: list[str] = Field(default_factory=list)            # 언급된 호스트·파드·LB·볼륨
    findings: list[str] = Field(default_factory=list)            # 앞서 확인한 사실
    open_questions: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------- LLM 구조화 출력
class RewriteOut(BaseModel):
    is_data_question: bool = Field(description="운영 지표 DB 를 조회해야 답할 수 있는 질문이면 true")
    standalone_question: str = Field(description="이전 맥락을 반영해 혼자 읽어도 뜻이 통하는 완전한 질문")
    search_queries: list[str] = Field(description="검색용으로 바꿔 쓴 질문 1~3개 (동의어·용어 확장)")
    assumed_defaults: list[str] = Field(description="질문에 없어서 기본값으로 채운 조건 (예: 기간 최근 1시간)")
    chat_reply: str | None = Field(default=None, description="데이터 질문이 아니면 바로 할 답변")


class AssessOut(BaseModel):
    decision: Literal["reuse", "generate", "ambiguous"] = Field(
        description="reuse=검증 SQL 하나가 질문과 값까지 같은 의도, generate=새로 생성(검증 SQL 은 참고), ambiguous=대상·지표가 정해지지 않음"
    )
    reuse_index: int | None = Field(default=None, description="reuse 일 때 검증 SQL 후보 번호 (0부터)")
    reason: str
    clarifying_options: list[str] = Field(
        default_factory=list, description="ambiguous 일 때 사용자가 고를 수 있는 구체적인 질문 2~3개"
    )


class SqlCandidate(BaseModel):
    sql: str = Field(description="MySQL 8 SELECT 문 하나")
    explanation: str = Field(description="무엇을 어떻게 조회하는지 SQL 을 모르는 사람도 알 수 있게 2~4줄 (한국어)")
    assumptions: list[str] = Field(description="질문 해석에서 정한 가정 (예: 매출=결제완료 기준)")
    confidence: Literal["high", "medium", "low"]


class SummaryOut(BaseModel):
    summary: ConversationSummary


# ---------------------------------------------------------------- HITL 응답 (화면 → /resume)
class SuggestChoice(BaseModel):
    kind: Literal["vetted", "question", "proceed"]
    vetted_id: str | None = None
    question: str | None = None


class ApprovalChoice(BaseModel):
    action: Literal["approve", "edit", "reject"]
    sql: str | None = None        # edit
    comment: str | None = None    # reject (재생성 의견)
