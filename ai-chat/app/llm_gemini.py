"""Gemini 호출 (LLM_PROVIDER=gemini).

- 키 : 환경변수 OPEN_API_KEY (또는 GEMINI_API_KEY) - config.gemini_api_key
- 구조화 출력 : response_mime_type=application/json + response_schema(Pydantic)
- 무료 등급은 수요가 몰리면 503(과부하)·429(한도)가 잦다 → 모델마다 짧게 재시도 후 다음 모델로 넘어간다
  (main : GEMINI_MODEL_MAIN → GEMINI_FALLBACK_MODELS, fast : GEMINI_MODEL_FAST → GEMINI_FALLBACK_MODELS)
- 무료 등급에서 보낸 내용은 Google 제품 개선에 쓰일 수 있다 (운영 데이터를 보낸다면 유료 등급 검토)
"""

from __future__ import annotations

import logging
import time
from typing import TypeVar

from google import genai
from google.genai import errors, types
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.llm import LLMError, Role

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)
RETRYABLE = {429, 500, 502, 503, 504}


class GeminiLLM:
    def __init__(self, settings: Settings) -> None:
        if settings.gemini_api_key is None:
            raise RuntimeError("LLM_PROVIDER=gemini 인데 OPEN_API_KEY(또는 GEMINI_API_KEY) 환경변수가 없습니다")
        self.s = settings
        self.client = genai.Client(
            api_key=settings.gemini_api_key.get_secret_value(),
            http_options=types.HttpOptions(timeout=int(settings.llm_timeout_sec * 1000)),
        )

    def _models(self, role: Role) -> list[str]:
        first = self.s.gemini_model_main if role == "main" else self.s.gemini_model_fast
        chain = [first, *[m.strip() for m in self.s.gemini_fallback_models.split(",") if m.strip()]]
        return list(dict.fromkeys(chain))  # 순서 유지 중복 제거

    def _generate(self, role: Role, system: str, user: str, schema: type[BaseModel] | None):
        config = types.GenerateContentConfig(system_instruction=system)
        if schema is not None:
            config.response_mime_type = "application/json"
            config.response_schema = schema
        last: Exception | None = None
        for model in self._models(role):
            for attempt in range(self.s.gemini_retries_per_model):
                try:
                    resp = self.client.models.generate_content(model=model, contents=user, config=config)
                    if attempt or model != self._models(role)[0]:
                        log.info("Gemini %s 응답 (시도 %d)", model, attempt + 1)
                    return resp
                except errors.APIError as e:
                    last = e
                    if e.code not in RETRYABLE:
                        raise LLMError(f"Gemini API 오류 {e.code}: {e.message}") from e
                    log.warning("Gemini %s %s (시도 %d) - 재시도/다음 모델", model, e.code, attempt + 1)
                    time.sleep(min(2 * (attempt + 1), 6))
                except Exception as e:  # noqa: BLE001 - 타임아웃·연결 오류는 다음 모델로
                    last = e
                    log.warning("Gemini %s 연결 실패 (%s) - 다음 모델", model, type(e).__name__)
                    break
        raise LLMError(f"Gemini 모든 모델이 응답하지 않습니다 (혼잡). 잠시 후 다시 시도해 주세요. ({last})")

    def structured(self, role: Role, system: str, user: str, out: type[T]) -> T:
        resp = self._generate(role, system, user, out)
        if isinstance(resp.parsed, out):
            return resp.parsed
        try:
            return out.model_validate_json(resp.text or "")
        except ValidationError as e:
            raise LLMError(f"Gemini 구조화 출력 파싱 실패: {_finish(resp)}") from e

    def text(self, role: Role, system: str, user: str) -> str:
        resp = self._generate(role, system, user, None)
        if not resp.text:
            raise LLMError(f"Gemini 빈 응답: {_finish(resp)}")
        return resp.text.strip()


def _finish(resp) -> str:
    try:
        return str(resp.candidates[0].finish_reason)
    except (AttributeError, IndexError, TypeError):
        return "알 수 없음"
