"""Claude 요청 모양 검사 - 실제 호출 없이 HTTP 를 가로채 본문을 확인한다."""

import json

import anthropic
import httpx2 as httpx

from app.config import Settings
from app.llm import ClaudeLLM
from app.schemas import SqlCandidate


def _settings(**kw):
    return Settings(app_db_url="mysql+pymysql://x:y@h/db", ops_db_url="mysql+pymysql://x:y@h/db", **kw)


def _llm_with(handler, **kw) -> ClaudeLLM:
    llm = ClaudeLLM(_settings(**kw))
    llm.client = anthropic.Anthropic(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler)))
    return llm


def _response(text: str) -> httpx.Response:
    return httpx.Response(200, json={
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [{"type": "text", "text": text}], "stop_reason": "end_turn", "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 10},
    })


def test_구조화_출력_요청은_스키마_effort_fallback_캐시를_보내고_temperature_는_보내지_않음():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        seen["beta"] = request.headers.get("anthropic-beta", "")
        return _response(json.dumps({"sql": "SELECT 1", "explanation": "e", "assumptions": [], "confidence": "high"}))

    out = _llm_with(handler).structured("main", "sys", "질문", SqlCandidate)

    body = seen["body"]
    assert out.sql == "SELECT 1"
    assert body["model"] == "claude-opus-5-5"
    assert body["output_config"]["effort"] == "high"
    assert body["output_config"]["format"]["type"] == "json_schema"
    assert body["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert body["cache_control"] == {"type": "ephemeral"}
    assert "temperature" not in body and "tool_choice" not in body


def test_fast_역할은_fast_모델과_effort():
    seen = {}

    def handler(request: httpx.Request):
        seen["body"] = json.loads(request.content)
        return _response("답변")

    text = _llm_with(handler, llm_model_fast="claude-haiku-5-5", llm_fallback=False).text("fast", "sys", "q")
    assert text == "답변"
    assert seen["body"]["model"] == "claude-haiku-5-5"
    assert seen["body"]["output_config"]["effort"] == "low"
    assert "fallbacks" not in seen["body"]


def test_prod_는_위험한_설정이면_기동_거부():
    import pytest

    with pytest.raises(ValueError, match="AUTH_MODE"):
        _settings(app_env="prod", auth_mode="header")
    with pytest.raises(ValueError, match="fake"):
        _settings(app_env="prod", auth_mode="sso", llm_provider="fake")
