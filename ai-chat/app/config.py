"""환경 설정 (local / dev / prod).

읽는 순서 (뒤가 이김):
  1. 코드 기본값 (local 개발에 맞춤, 비밀값 기본값 없음)
  2. .env              - 모든 환경 공통 (선택)
  3. .env.{APP_ENV}    - 환경별 (.env.local / .env.dev / .env.prod, 모두 gitignore)
  4. 실제 환경변수     - 컨테이너·CI·시크릿 매니저가 주입 (운영은 이것만 쓰는 것을 권장)

APP_ENV 는 환경변수로만 정한다 (기본 local).
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "dev", "prod"]
APP_ENV: AppEnv = os.getenv("APP_ENV", "local")  # type: ignore[assignment]
if APP_ENV not in ("local", "dev", "prod"):
    raise RuntimeError(f"APP_ENV 는 local / dev / prod 중 하나여야 합니다: {APP_ENV}")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", f".env.{APP_ENV}"),
        env_file_encoding="utf-8",
        extra="ignore",
        env_nested_delimiter="__",
    )

    app_env: AppEnv = APP_ENV
    log_level: str = "INFO"
    # 화면 Origin (쉼표 구분). prod 에서 '*' 금지
    cors_origins: str = "http://localhost:5173"
    # 사용자 식별 : header = X-User-Id 헤더 (local·dev 전용) / sso = 앞단 게이트웨이가 넣는 헤더만 신뢰
    auth_mode: Literal["header", "sso"] = "header"
    sso_user_header: str = "X-Forwarded-User"
    # 관리자 (RAG 관리·평가 분석 화면) - 사용자 ID 쉼표 구분
    admin_users: str = ""
    # MCP 서버 → /internal API 호출 토큰
    internal_api_token: SecretStr | None = None

    # ---------------------------------------------------------------- LLM (Claude)
    # 인증은 SDK 기본 순서 : ANTHROPIC_API_KEY → ANTHROPIC_AUTH_TOKEN → `ant auth login` 프로필
    # (값을 여기서 읽지 않는다 - 환경변수로 SDK 가 직접 읽음)
    llm_provider: Literal["anthropic", "gemini", "fake"] = "anthropic"
    llm_model_main: str = "claude-opus-5-5"   # SQL 생성
    llm_model_fast: str = "claude-opus-5-5"   # 질문 보완·판단·요약·답변 (평가 후 claude-haiku-5-5 로 낮출 수 있음)
    llm_effort_main: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    llm_effort_fast: Literal["low", "medium", "high", "xhigh", "max"] = "low"
    llm_timeout_sec: float = 120
    llm_fallback: bool = True  # 안전 분류기 거절 시 서버측 대체 모델 (server-side fallback)

    # ---------------------------------------------------------------- LLM (Gemini, LLM_PROVIDER=gemini)
    # 키는 환경변수 OPEN_API_KEY (GEMINI_API_KEY 도 인식). 파일에 적지 말고 OS·시크릿 환경변수로
    gemini_api_key: SecretStr | None = Field(default=None, validation_alias=AliasChoices("OPEN_API_KEY", "GEMINI_API_KEY"))
    gemini_model_main: str = "gemini-4-hydrogen"   # 무료 등급 최상위 (SQL 생성)
    gemini_model_fast: str = "gemini-3.6-flash"    # 보완·판단·요약·답변 (무료 Flash 중 혼잡이 덜해 빠름)
    gemini_fallback_models: str = "gemini-3.6-flash,gemini-3.5-flash-lite,gemini-3.8-flash"  # 과부하·한도 시 차례로
    gemini_retries_per_model: int = 2

    # ---------------------------------------------------------------- MySQL
    app_db_url: SecretStr = Field(..., description="대화·이력 DB (읽기/쓰기) - mysql+pymysql://gsre_app:…@host:port/gsre_app")
    ops_db_url: SecretStr = Field(..., description="질의 대상 DB (SELECT 전용 계정) - mysql+pymysql://gsre_ro:…@host:port/gsre_ops")
    ops_db_name: str = "gsre_ops"
    sql_max_rows: int = 1000          # LIMIT 자동 부착·상한
    sql_timeout_ms: int = 10000       # MAX_EXECUTION_TIME
    sql_explain_rows_approval: int = 200_000  # EXPLAIN 예상 행수가 이보다 크면 경고
    sql_max_time_range_days: int = 31  # 시계열 테이블 조회 기간 상한

    # ---------------------------------------------------------------- Redis
    redis_url: SecretStr = SecretStr("redis://localhost:16379/0")
    chat_recent_turns: int = 3        # 프롬프트에 그대로 넣는 최근 턴 수
    chat_ttl_sec: int = 86_400        # Redis 대화 보관 (만료 후엔 MySQL 에서 복구)
    checkpointer: Literal["redis", "memory"] = "redis"

    # ---------------------------------------------------------------- Elasticsearch
    es_url: str = "http://localhost:19200"
    es_api_key: SecretStr | None = None
    es_index_prefix: str = "gsre-local"   # 환경별 인덱스 분리 (gsre-dev, gsre-prod …)
    es_verify_certs: bool = True
    embedding_provider: Literal["none"] = "none"  # 벡터 검색은 임베딩 모델 결정 후 추가 (현재 BM25+nori)

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def admin_user_list(self) -> set[str]:
        return {u.strip() for u in self.admin_users.split(",") if u.strip()}

    def index(self, name: str) -> str:
        return f"{self.es_index_prefix}-{name}"

    @model_validator(mode="after")
    def _prod_guard(self) -> "Settings":
        if self.app_env == "prod":
            problems = []
            if "*" in self.cors_origin_list:
                problems.append("CORS_ORIGINS 에 '*'")
            if self.auth_mode != "sso":
                problems.append("AUTH_MODE 는 sso 여야 함 (X-User-Id 헤더 신뢰 금지)")
            if self.llm_provider != "anthropic":
                problems.append("LLM_PROVIDER=fake")
            if self.checkpointer != "redis":
                problems.append("CHECKPOINTER=memory (여러 워커에서 승인 대기 상태가 사라짐)")
            if problems:
                raise ValueError("prod 설정 오류: " + ", ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
