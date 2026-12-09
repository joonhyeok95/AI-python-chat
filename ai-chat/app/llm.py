"""Claude 호출 래퍼.

- 노드는 이 모듈의 `LLM` 인터페이스(structured / text)만 쓴다 → 테스트는 FakeLLM 으로 교체
- 구조화 출력 : client.beta.messages.parse(output_format=PydanticModel)
  (최신 모델은 도구 강제 호출(tool_choice any/tool)이 400 이라 구조화 출력을 쓴다)
- thinking 은 끌 수 없고 깊이는 effort 로 조절, temperature 는 보내지 않는다 (400)
- 안전 분류기 거절(stop_reason=refusal) 시 서버측 대체 모델로 이어서 처리 (llm_fallback)
- 고정 프롬프트(규칙·용어)는 앞에, 매번 바뀌는 내용은 뒤에 → 자동 프롬프트 캐시
"""

from __future__ import annotations

import logging
from typing import Literal, Protocol, TypeVar

import anthropic
from pydantic import BaseModel

from app.config import Settings

log = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Role = Literal["main", "fast"]
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """LLM 호출 실패 (거절·출력 잘림·파싱 실패)."""


class LLM(Protocol):
    def structured(self, role: Role, system: str, user: str, out: type[T]) -> T: ...

    def text(self, role: Role, system: str, user: str) -> str: ...


class ClaudeLLM:
    def __init__(self, settings: Settings) -> None:
        self.s = settings
        # 인증 : SDK 기본 순서 (ANTHROPIC_API_KEY → ANTHROPIC_AUTH_TOKEN → ant 프로필)
        self.client = anthropic.Anthropic(timeout=settings.llm_timeout_sec, max_retries=2)

    def _params(self, role: Role, system: str, user: str) -> dict:
        params: dict = {
            "model": self.s.llm_model_main if role == "main" else self.s.llm_model_fast,
            "max_tokens": 16000,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": self.s.llm_effort_main if role == "main" else self.s.llm_effort_fast},
            "cache_control": {"type": "ephemeral"},
        }
        if self.s.llm_fallback:
            params["betas"] = [FALLBACK_BETA]
            params["fallbacks"] = "default"
        return params

    def structured(self, role: Role, system: str, user: str, out: type[T]) -> T:
        try:
            resp = self.client.beta.messages.parse(output_format=out, **self._params(role, system, user))
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude API 오류 {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Claude API 연결 실패") from e
        self._check_stop(resp)
        if resp.parsed_output is None:
            raise LLMError("구조화 출력 파싱 실패")
        return resp.parsed_output

    def text(self, role: Role, system: str, user: str) -> str:
        try:
            resp = self.client.beta.messages.create(**self._params(role, system, user))
        except anthropic.APIStatusError as e:
            raise LLMError(f"Claude API 오류 {e.status_code}: {e.message}") from e
        except anthropic.APIConnectionError as e:
            raise LLMError("Claude API 연결 실패") from e
        self._check_stop(resp)
        return "".join(b.text for b in resp.content if b.type == "text").strip()

    @staticmethod
    def _check_stop(resp) -> None:
        if resp.stop_reason == "refusal":
            category = getattr(getattr(resp, "stop_details", None), "category", None)
            raise LLMError(f"모델이 요청을 거절했습니다 ({category})")
        if resp.stop_reason == "max_tokens":
            raise LLMError("출력이 max_tokens 에서 잘렸습니다")


def create_llm(settings: Settings) -> LLM:
    if settings.llm_provider == "gemini":
        from app.llm_gemini import GeminiLLM

        return GeminiLLM(settings)
    if settings.llm_provider == "fake":
        from app.fake_llm import FakeLLM

        log.warning("LLM_PROVIDER=fake - 실제 Claude 를 호출하지 않습니다 (local 전용)")
        return FakeLLM()
    return ClaudeLLM(settings)
