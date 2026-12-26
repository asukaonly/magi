"""Trials retain accounting without leaving diagnostic transcript copies."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
import pytest

from magi.api.routers import personality_config
from magi.api.routers.chat_preview_routes import _default_llm_call_dep, build_default_chat_preview_router
from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.config import get_config
from magi.llm.provider_bridge import ProviderUsage
from magi.llm.streaming_events import LLMStreamEvent, emit_stream_event, stream_scope
from magi.personality.persona_seed import load_preset
from magi.utils import diagnostic_logging

pytestmark = pytest.mark.asyncio


@pytest.mark.parametrize("failure", [False, True])
async def test_preview_is_isolated_from_formal_stream_and_trace_even_with_full_logging(monkeypatch, failure):
    get_config()
    spans = AsyncMock()
    monkeypatch.setattr("magi.runtime_trace.span_publisher.publish_trace_span", spans)
    monkeypatch.setattr(diagnostic_logging, "_FULL_CONTENT_LOGGING_ENABLED", True)
    enter = []

    async def stream(**kwargs):
        enter.append(diagnostic_logging.full_content_logging_enabled())
        yield LLMStreamEvent(kind="text_delta", text="private model output")
        if failure:
            raise RuntimeError("private upstream error")
        usage = ProviderUsage(prompt_tokens=42, completion_tokens=8, total_tokens=50)
        yield LLMStreamEvent(kind="usage", usage=usage.stream_counts())

    adapter = SimpleNamespace(
        provider_name="custom", model_name="test-model", base_url="https://test.invalid",
        is_plugin_provider=True, stream_response=stream,
    )
    monkeypatch.setattr("magi.llm.draft.resolve_adapter_for_scenario", lambda *_, **kwargs: adapter)
    router = build_default_chat_preview_router(
        persona_loader_dep=lambda: load_preset, llm_call_dep=_default_llm_call_dep, core_model_dep=lambda _: "model",
    )
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["chat_preview"]), prefix="/api")
    body = {
        "message": {"role": "user", "content": "private user question"},
        "trial": {"mode": "initial"}, "persona_override": load_preset("qihao", "zh").to_dict(),
    }
    sink = AsyncMock()
    async with stream_scope(sink), AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.post("/api/chat/preview", json=body)
        sink.assert_not_called()
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text="back in chat"))
        sink.assert_awaited_once()
    assert enter == [False] and diagnostic_logging.full_content_logging_enabled()
    assert response.status_code == (502 if failure else 200)
    assert "private upstream" not in response.text
    assert ("private model output" in response.text) != failure
    spans.assert_awaited_once()
    record = spans.await_args.kwargs
    assert record["turn_id"] is None and record["parent_span_id"] is None
    assert "private" not in str(record) and record["attributes"]["request_kind"] == "personality:preview"
    if not failure:
        assert record["attributes"]["usage_available"]
        assert record["attributes"]["input_tokens"] == 42
        assert record["attributes"]["output_tokens"] == 8


async def test_adjustment_also_detaches_trial_samples_from_diagnostics(monkeypatch):
    monkeypatch.setattr(diagnostic_logging, "_FULL_CONTENT_LOGGING_ENABLED", True)
    seen = []

    async def adjust(config, *args, **kwargs):
        seen.append((diagnostic_logging.usage_only_request_kind(), diagnostic_logging.full_content_logging_enabled()))
        await emit_stream_event(LLMStreamEvent(kind="text_delta", text="private patch"))
        return config

    monkeypatch.setattr(personality_config, "ai_adjust_personality", adjust)
    sink = AsyncMock()
    async with stream_scope(sink):
        await personality_config.adjust_personality(personality_config.PersonaAdjustmentRequest(
            current_config=personality_config.PersonalityConfigModel(name="Test"),
            instruction="More direct", scope="expression", target_language="English",
        ))
    sink.assert_not_called()
    assert seen == [("personality:adjust", False)]
    assert diagnostic_logging.full_content_logging_enabled()
