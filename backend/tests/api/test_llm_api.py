"""Tests for dedicated LLM catalog and template APIs."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routes import register_api_routes
from magi.config.loader import get_config
from magi.config.models import (
    LLMCapabilityOverridesSettings,
    LLMModelMetadataOverrideSettings,
    LLMProviderSettings,
)
from magi.i18n import language_context


def _build_client() -> TestClient:
    app = FastAPI()
    register_api_routes(app)
    return TestClient(app)


def test_llm_provider_catalog_returns_builtin_and_saved_custom_providers() -> None:
    runtime_config = get_config()
    provider_id = "custom_catalog_test"
    original_provider = runtime_config.llm.providers.get(provider_id)
    custom_provider = LLMProviderSettings(
        enabled=True,
        provider_type="custom",
        display_name="Workspace Proxy",
        api_format="openai",
        custom_models=["foo-vision"],
        custom_default_model="foo-vision",
        model_metadata_overrides={
            "foo-vision": LLMModelMetadataOverrideSettings(
                label="Foo Vision",
                capabilities=LLMCapabilityOverridesSettings(vision=True),
            )
        },
    )
    custom_provider.services.chat.api_key = "sk-proxy"
    custom_provider.services.chat.base_url = "https://proxy.example.com/v1"
    runtime_config.llm.providers[provider_id] = custom_provider

    try:
        client = _build_client()
        with language_context("en"):
            response = client.get("/api/llm/providers/catalog")
    finally:
        if original_provider is None:
            runtime_config.llm.providers.pop(provider_id, None)
        else:
            runtime_config.llm.providers[provider_id] = original_provider

    assert response.status_code == 200
    payload = response.json()
    assert payload["message"] == "LLM provider catalog loaded"
    providers = payload["data"]["providers"]

    openai_provider = next(provider for provider in providers if provider["id"] == "openai")
    custom_provider = next(provider for provider in providers if provider["id"] == provider_id)

    assert openai_provider["source"] == "builtin"
    assert openai_provider["provider_type"] == "openai"
    assert openai_provider.get("description") in (None, "")
    assert any(provider["id"] == "grok" for provider in providers)
    assert custom_provider["source"] == "custom"
    assert custom_provider["provider_type"] == "custom"
    assert custom_provider["api_format"] == "openai"
    assert custom_provider["default_model"] == "foo-vision"

    foo_vision = next(model for model in custom_provider["resolved_chat_models"] if model["id"] == "foo-vision")
    assert foo_vision["label"] == "Foo Vision"
    assert foo_vision["capabilities"]["vision"] is True

    gpt_sol = next(model for model in openai_provider["resolved_chat_models"] if model["id"] == "gpt-6.2-sol")
    assert gpt_sol["cost"]["currency"] == "USD"
    assert gpt_sol["cost"]["input_per_million_tokens"] == 2.0
    assert gpt_sol["cost"]["output_per_million_tokens"] == 10.0

    grok_provider = next(provider for provider in providers if provider["id"] == "grok")
    assert "grok-4.20-multi-agent-0309" not in {model["id"] for model in grok_provider["resolved_chat_models"]}
    grok_43 = next(model for model in grok_provider["resolved_chat_models"] if model["id"] == "grok-4.3")
    assert grok_provider["default_base_url"] == "https://api.x.ai/v1"
    assert grok_43["cost"]["input_per_million_tokens"] == 1.25


def test_llm_provider_catalog_preview_resolves_draft_provider_overrides() -> None:
    client = _build_client()

    with language_context("zh-CN"):
        response = client.post(
            "/api/llm/providers/catalog",
            json={
                "providers": {
                    "openai": {
                        "enabled": True,
                        "provider_type": "openai",
                        "display_name": "OpenAI",
                        "services": {
                            "chat": {
                                "enabled": True,
                                "api_key": "sk-openai",
                                "base_url": "https://api.openai.com/v1",
                            },
                            "embedding": {
                                "enabled": True,
                                "api_key": "sk-openai",
                                "base_url": "https://api.openai.com/v1",
                            },
                            "image_generation": {
                                "enabled": False,
                                "api_key": "",
                                "base_url": "https://api.openai.com/v1",
                                "timeout": 180,
                            },
                            "tts": {
                                "enabled": False,
                                "api_key": "",
                                "base_url": "https://api.openai.com/v1",
                            },
                        },
                        "custom_models": ["acme-vision-embed"],
                        "custom_default_model": "acme-vision-embed",
                        "model_metadata_overrides": {
                            "acme-vision-embed": {
                                "label": "Acme Vision Embed",
                                "cost": {
                                    "currency": "USD",
                                    "input_per_million_tokens": 0.42,
                                },
                                "capabilities": {
                                    "vision": True,
                                    "embedding": True,
                                },
                            }
                        },
                    }
                }
            },
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["message"] == "LLM 提供商目录已解析"
    providers = payload["data"]["providers"]
    openai_provider = next(provider for provider in providers if provider["id"] == "openai")

    chat_model = next(model for model in openai_provider["resolved_chat_models"] if model["id"] == "acme-vision-embed")
    embedding_model = next(
        model for model in openai_provider["resolved_embedding_models"] if model["id"] == "acme-vision-embed"
    )

    assert chat_model["source"] == "manual"
    assert chat_model["capabilities"]["vision"] is True
    assert chat_model["cost"]["input_per_million_tokens"] == 0.42
    assert embedding_model["capabilities"]["embedding"] is True
    assert embedding_model["cost"]["input_per_million_tokens"] == 0.42


def test_llm_custom_provider_template_returns_template_defaults() -> None:
    client = _build_client()

    with language_context("en"):
        response = client.get("/api/llm/providers/custom-template")

    assert response.status_code == 200
    payload = response.json()
    assert payload["message"] == "LLM custom provider template loaded"

    assert payload["data"]["defaults"]["provider_type"] == "custom"
    assert payload["data"]["defaults"]["api_format"] == "openai"
    assert payload["data"]["defaults"]["custom_models"] == []
    assert payload["data"]["template"]["fields"]["custom_name"]["required"] is True


def test_all_recommended_connections_use_the_expected_wire_protocol(monkeypatch):
    import json
    import socket

    import httpx

    network_attempts: list[bool] = []

    def forbid_network(*args, **kwargs):
        network_attempts.append(True)
        raise AssertionError("Network disabled for model catalog tests")

    # Guard the transport boundary independently of the SDK's choice of HTTP client.
    monkeypatch.setattr(socket, "getaddrinfo", forbid_network)
    monkeypatch.setattr(socket.socket, "connect", forbid_network)
    monkeypatch.setattr(socket.socket, "connect_ex", forbid_network)
    sent = []
    async def respond(_transport, request):
        payload = json.loads(request.content)
        sent.append((str(request.url), payload))
        model = payload["model"]
        if request.url.path.endswith("/responses"):
            body = {"id": "resp", "model": model, "object": "response", "created_at": 1, "status": "completed",
                    "output": [{"id": "msg", "role": "assistant", "type": "message", "status": "completed",
                                "content": [{"type": "output_text", "text": "ok", "annotations": []}]}]}
        elif request.url.path.endswith("/messages"):
            body = {"id": "msg", "model": model, "role": "assistant", "type": "message", "stop_reason": "end_turn",
                    "content": [{"type": "text", "text": "ok"}], "usage": {"input_tokens": 3, "output_tokens": 1}}
        else:
            body = {"id": "cmpl", "model": model, "object": "chat.completion", "created": 1, "choices": [
                {"index": 0, "message": {"role": "assistant", "content": "ok"}, "finish_reason": "stop"}]}
        return httpx.Response(200, json=body)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", respond)
    with _build_client() as client:
        providers = client.get("/api/llm/providers/catalog").json()["data"]["providers"]
        for provider in providers:
            provider_id = provider["id"]
            for template in [provider, *provider["plans"]]:
                plan = None if template is provider else template["id"]
                models = template["resolved_chat_models"] if plan is None else template["chat_models"]
                for model in models:
                    model_id = model["id"]
                    response = client.post("/api/llm/providers/test", json={
                        "provider_id": provider_id, "model": model_id, "provider": {
                            "provider_type": provider_id, "provider_plan": plan, "api_key": "fixture",
                        },
                    })
                    assert not network_attempts, "A catalog probe bypassed its offline transport"
                    assert response.status_code == 200 and response.json()["data"]["preview"] == "ok", model_id
                    url, payload = sent[-1]
                    assert payload["model"] == model_id
                    if provider_id == "anthropic":
                        assert url == "https://api.anthropic.com/v1/messages"
                        cap = "max_tokens"
                    elif provider_id == "openai":
                        assert url == "https://api.openai.com/v1/responses"
                        cap = "max_output_tokens"
                    else:
                        assert url == template["default_base_url"].rstrip("/") + "/chat/completions"
                        cap = ("max_completion_tokens" if provider_id in {"kimi", "minimax", "xiaomimimo", "grok"}
                               or model_id in {"qwen4-max", "qwen4-35b-a3b"} else "max_tokens")
                    assert set(payload) & {"max_output_tokens", "max_completion_tokens", "max_tokens"} == {cap}, model_id
                    if model_id in {"glm-5.4", "kimi-k3.2-flash", "MiniMax-M4", "MiniMax-M4-Highspeed",
                                    "gemini-4-neon", "gemini-4-carbon", "gemini-helium"}:
                        assert payload[cap] == 16_384
                        assert payload["reasoning_effort"] == ("minimal" if model_id == "gemini-helium" else "low")
                        if provider_id in {"minimax", "kimi"}:
                            assert not {"temperature", "thinking", "top_p"} & payload.keys()
                        if provider_id == "dashscope":
                            assert not {"thinking", "enable_thinking"} & payload.keys()
                    if model_id in {"deepseek-v4.1-flash", "qwen4-35b-a3b"}:
                        assert payload["enable_thinking"] is False and "thinking" not in payload
                    if model_id == "DeepSeek-Flash":
                        assert payload["thinking"]["type"] == "disabled"
                    if model_id in {"claude-sonnet-5-6", "claude-opus-5-6"}:
                        assert payload["thinking"]["type"] == "adaptive" and payload["output_config"]["effort"] == "low"


def test_preview_separates_same_id_plans_custom_instances_and_standard_templates():
    providers = {
        "dashscope": {"provider_type": "dashscope", "provider_plan": "codeplan"},
        "custom": {
            "provider_type": "custom",
            "custom_models": ["chat-alias"],
            "model_metadata_overrides": {"chat-alias": {"vendor": "deepseek"}},
        },
    }
    response = _build_client().post("/api/llm/providers/catalog", json={"providers": providers})
    assert response.status_code == 200
    data = response.json()["data"]
    entries = {p["id"]: p for p in data["providers"]}
    assert entries["custom"]["resolved_chat_models"][0]["vendor"] == "deepseek"
    assert len(entries["dashscope"]["resolved_chat_models"]) == 6
    assert not entries["dashscope"]["resolved_embedding_models"]
    standard = data["shadowed_templates"]["dashscope"]
    assert standard["provider_plan"] is None
    assert standard["default_base_url"] != entries["dashscope"]["default_base_url"]
    assert standard["resolved_embedding_models"]


def test_official_catalog_distinguishes_decommissioned_and_redirected_model_ids():
    result = _build_client().post("/api/llm/providers/catalog", json={"providers": {
        "subscription": {"provider_type": "minimax", "provider_plan": "tokenplan"},
        "proxy": {"provider_type": "custom", "base_url": "https://private.invalid/v1"},
    }})
    assert result.status_code == 200
    catalog = {item["id"]: item for item in result.json()["data"]["providers"]}
    assert catalog["proxy"]["chat_model_notices"] == []
    assert catalog["subscription"]["chat_model_notices"] == catalog["minimax"]["chat_model_notices"]
    notices = catalog["minimax"]["chat_model_notices"]
    assert [(item["provider_plan"], item["kind"]) for item in notices] == [
        (None, "retirement"), ("tokenplan", "redirect"),
    ]
    assert notices[0]["shutdown_date"] == "2026-11-18"
    assert "api.minimax.io" in notices[1]["hosts"]
    rules = {model: item for item in catalog["gemini"]["chat_model_notices"] for model in item["models"]}
    assert rules["gemini-3.5-flash"]["replacement"] == "gemini-3.6-flash"
    assert rules["gemini-4-argon"]["kind"] == "existing_projects"
    assert rules["gemini-3.7-flash"]["replacement"] == "gemini-3.8-flash"
    assert all("replacement_pricing_since" not in item for item in catalog["deepseek"]["chat_model_notices"])
    assert "gemini-3.5-flash-lite" not in rules
    assert catalog["openai"]["chat_model_notices"][0]["shutdown_date"] == "2027-01-14"
    for provider in catalog.values():
        for rule in provider["chat_model_notices"]:
            assert not {provider["default_model"], provider["default_classify_model"]}.intersection(rule["models"])


def test_catalog_exposes_migration_target_only_for_relevant_official_accounts():
    result = _build_client().post("/api/llm/providers/catalog", json={"providers": {
        "saved": {"provider_type": "gemini", "custom_models": ["gemini-3.5-flash"]},
        "private": {"provider_type": "anthropic", "custom_models": ["claude-opus-5-6"]},
        "other": {"provider_type": "gemini", "custom_models": ["gemini-3.5-flash"],
                  "services": {"chat": {"base_url": "https://gateway.invalid/v1"}}},
    }})
    assert result.status_code == 200
    catalog = {item["id"]: item for item in result.json()["data"]["providers"]}
    models = {key: {item["id"] for item in entry["resolved_chat_models"]} for key, entry in catalog.items()}
    assert {"gemini-3.5-flash", "gemini-3.6-flash"} <= models["saved"]
    assert "gemini-3.6-flash" not in models["other"] | models["gemini"]
    assert "claude-opus-5-5" in models["private"] and "claude-opus-5-5" not in models["anthropic"]
