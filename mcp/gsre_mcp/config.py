"""MCP 서버 설정 - ai-chat 과 같은 규칙 : .env → .env.{APP_ENV} → 실제 환경변수 (뒤가 이김)."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_ENV = os.getenv("APP_ENV", "local")
if APP_ENV not in ("local", "dev", "prod"):
    raise RuntimeError(f"APP_ENV 는 local / dev / prod 중 하나여야 합니다: {APP_ENV}")
ROOT = Path(__file__).resolve().parent.parent  # stdio 로 실행될 때 작업 폴더가 달라도 찾도록 절대 경로


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT / ".env", ROOT / f".env.{APP_ENV}"),
                                      env_file_encoding="utf-8", extra="ignore")

    app_env: str = APP_ENV
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    ai_chat_url: str = "http://localhost:18000"
    ai_chat_internal_token: SecretStr
    mcp_transport: Literal["stdio", "streamable-http"] = "stdio"
    max_rows_to_client: int = 200


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
