"""Shared LLM provider testing, discovery, and registry loading."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator

from ... import i18n as core_i18n
from ...config.llm_registry import (
    LLMProviderRegistryModel,
    build_default_llm_provider_registry,
    load_llm_provider_registry,
)
from ...config.models import LLMProviderSettings, ThinkingDepth
from ...config import get_config
from ...core.logger import get_logger
from ...utils.log_redaction import redact_log_value, refresh_known_log_secrets
from ...llm import LLMProviderBridge, create_llm_adapter
from ...llm.draft import build_adapter_from_provider
from ...utils.packaged_paths import get_backend_root

logger = get_logger(__name__)


def _sanitize_log_value(value: Any) -> Any:
    return redact_log_value(value)


# ── Shared request/response models ──────────────────────────────────────


class ProviderActionRequest(BaseModel):
    provider_id: str = Field(min_length=1)
    provider: LLMProviderSettings

    @model_validator(mode="before")
    @classmethod
    def _register_secrets_before_validation(cls, value: Any) -> Any:
        refresh_known_log_secrets(value)
        return value


class DiscoverLLMModelsRequestModel(ProviderActionRequest):
    service: Literal["chat", "embedding"]


class DiscoverLLMModelsResponseModel(BaseModel):
    models: List[str] = Field(default_factory=list)
    default_model: Optional[str] = Field(default=None)


class DiscoverLLMModelsApiResponseModel(BaseModel):
    success: bool
    message: str
    data: Optional[DiscoverLLMModelsResponseModel] = None


class TestLLMProviderRequestModel(ProviderActionRequest):
    model: str = Field(default="")


class TestLLMProviderResponseModel(BaseModel):
    model: str
    latency_ms: int
    preview: str = Field(default="")


class TestLLMProviderApiResponseModel(BaseModel):
    success: bool
    message: str
    data: Optional[TestLLMProviderResponseModel] = None


# ── Registry loading ────────────────────────────────────────────────────


def _llm_provider_registry_path() -> Path:
    return get_backend_root() / "configs" / "llm_providers.yaml"


def _default_llm_provider_registry() -> LLMProviderRegistryModel:
    return load_llm_provider_registry(
        _llm_provider_registry_path(),
        fallback=build_default_llm_provider_registry(),
    )


def get_llm_provider_registry() -> LLMProviderRegistryModel:
    """Load the LLM provider registry from disk with built-in fallback."""
    return _default_llm_provider_registry()


# ── Model discovery ─────────────────────────────────────────────────────


def _matches_service(item: dict[str, Any], service: str) -> bool:
    """Respect advertised modalities. Unknown IDs require a user choice in the editor."""
    architecture = item.get("architecture")
    outputs = item.get("output_modalities")
    if outputs is None and isinstance(architecture, dict):
        outputs = architecture.get("output_modalities")
    if isinstance(outputs, list) and outputs:
        return ("embedding" if service == "embedding" else "text") in outputs
    kind = item.get("type")
    if kind in ("chat", "embedding", "image", "audio", "rerank"):
        return kind == service
    capabilities = item.get("capabilities")
    if isinstance(capabilities, dict):
        if capabilities.get(service) is False:
            return False
        if capabilities.get("embedding") is True:
            return service == "embedding" or capabilities.get("chat") is True
    return True


async def discover_provider_models(
    base_url: str,
    api_key: str | None,
    api_format: str,
    service: Literal["chat", "embedding"],
) -> list[str]:
    """List candidate IDs on one connection, without forwarding credentials on redirects."""
    if api_format not in ("openai", "anthropic") or (api_format == "anthropic" and service != "chat"):
        raise HTTPException(
            status_code=400,
            detail=core_i18n.t(
                "llm.providers.models.unsupported_discovery_format",
                fallback="Unsupported model discovery format",
            ),
        )
    endpoint = base_url.rstrip("/")
    headers = {"Accept": "application/json"}
    if api_format == "anthropic":
        if not endpoint.endswith("/v1"):
            endpoint += "/v1"
        headers["anthropic-version"] = "2023-06-01"
        if api_key:
            headers["x-api-key"] = api_key
    elif api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    models: dict[str, None] = {}
    params: dict[str, str] = {}
    try:
        async with httpx.AsyncClient(
            proxy=get_config().network.proxy_url(), timeout=15, trust_env=False, follow_redirects=False
        ) as client:
            for _ in range(20):
                response = await client.get(endpoint + "/models", headers=headers, params=params)
                if not response.is_success:
                    raise HTTPException(
                        status_code=502,
                        detail=core_i18n.t(
                            "llm.providers.models.discovery_request_failed_status",
                            fallback="Model discovery request failed with status {status}",
                            status=response.status_code,
                        ),
                    )
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
                    raise ValueError("Invalid model list")
                for item in payload["data"]:
                    if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
                        raise ValueError("Invalid model ID")
                    if _matches_service(item, service):
                        models[item["id"].strip()] = None
                if api_format != "anthropic" or not payload.get("has_more"):
                    return list(models)
                last_id = payload.get("last_id")
                if not isinstance(last_id, str) or not last_id or last_id == params.get("after_id"):
                    raise ValueError("Invalid model list pagination")
                params = {"after_id": last_id}
            raise ValueError("Model list exceeds the page limit")
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise HTTPException(
            status_code=502,
            detail=core_i18n.t(
                "llm.providers.models.discovery_failed",
                fallback="Failed to discover models: {error}",
                error=type(exc).__name__,
            ),
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=502,
            detail=core_i18n.t(
                "llm.providers.models.discovery_invalid_payload",
                fallback="Model discovery response payload is invalid",
            ),
        ) from exc


# ── Provider connection testing ──────────────────────────────────────────


async def test_llm_provider_connection(
    provider_id: str,
    provider: Any,
    model: str,
) -> Dict[str, Any]:
    """Test an LLM provider connection with a simple chat call."""
    logger.info(
        "llm_provider_test_started",
        provider_id=provider_id,
        model=model,
        provider=_sanitize_log_value(provider),
    )
    runtime_provider = LLMProviderSettings.model_validate(provider.model_dump())
    adapter = build_adapter_from_provider(
        runtime_provider,
        provider_id=provider_id,
        model=model,
        adapter_factory=create_llm_adapter,
    )
    bridge = LLMProviderBridge(adapter)
    started_at = time.perf_counter()
    try:
        preview = await bridge.chat(
            system_prompt="You are a connection test assistant. Reply briefly.",
            messages=[{"role": "user", "content": "hi"}],
            max_tokens=32,
            temperature=0.1,
            thinking_depth=ThinkingDepth.NONE,
            event_context={
                "request_kind": "config:provider_test",
                "agent_id": "config_provider_test",
                "surface": "config_provider_test",
                "provider_id": provider_id,
            },
        )
    finally:
        client = getattr(adapter, "_client", None)
        if client is not None:
            await client.close()
    result = {
        "model": model,
        "latency_ms": int((time.perf_counter() - started_at) * 1000),
        "preview": preview[:120].strip(),
    }
    logger.info(
        "llm_provider_test_succeeded",
        provider_id=provider_id,
        model=model,
        latency_ms=result["latency_ms"],
        preview=result["preview"],
    )
    return result
