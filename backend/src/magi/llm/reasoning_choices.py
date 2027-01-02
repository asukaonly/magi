"""Resolve the exact reasoning choices for the composer and the executing adapter."""

from __future__ import annotations

import hashlib
import json

from ..config.llm_registry import LLMProviderRegistryModel, find_chat_model_meta, resolve_llm_profile
from ..config.llm_registry_model_resolution import _BUILTIN_PROVIDER_VENDOR
from ..config.models import AppConfig, LLMScenario, ModelVendor, ThinkingDepth
from ..config.vendor_detection import detect_vendor_from_hints
from ..core.reasoning import ReasoningEffort, ReasoningOptions
from .connection import resolve_base_url, transport_for
from .openai_transport import openai_model_family, openai_reasoning_effort
from .reasoning_dialect import (
    ReasoningDialect,
    anthropic_thinking_is_adaptive_only,
    anthropic_thinking_is_required,
    model_reasoning_effort,
    resolve_dialect,
)


def model_vendor(
    registry: LLMProviderRegistryModel,
    provider: str,
    plan: str | None,
    model: str,
    base_url: str | None,
    override: ModelVendor | None,
) -> ModelVendor:
    """Resolve one model using its configured account and hosting plan."""
    if override is not None:
        return override
    meta = find_chat_model_meta(registry, provider, model, plan)
    if meta is not None and meta.vendor is not None:
        return meta.vendor
    inferred: ModelVendor = _BUILTIN_PROVIDER_VENDOR.get(provider) or detect_vendor_from_hints(
        model_id=model, base_url=base_url
    )
    return inferred


def transport_dialect(vendor: ModelVendor, *, messages: bool) -> ReasoningDialect:
    if messages:
        return ReasoningDialect.ANTHROPIC_BUDGET
    if vendor is ModelVendor.ANTHROPIC:
        return ReasoningDialect.NONE
    return resolve_dialect(vendor)


def wire_effort(
    dialect: ReasoningDialect, model: str, provider: str, depth: ThinkingDepth,
) -> str | None:
    """Shared parameter mapping for the original policies and exact choices."""
    effort = model_reasoning_effort(dialect, model, provider, depth)
    if effort is None and dialect is ReasoningDialect.OPENAI_EFFORT:
        effort = openai_reasoning_effort(model, depth.value)
    return effort


def _verified_model(
    registry: LLMProviderRegistryModel, provider: str, plan: str | None, name: str,
) -> bool:
    """Family-level defaults alone cannot verify the controls of an unknown variant."""
    if find_chat_model_meta(registry, provider, name, plan) is not None:
        return True
    if plan:
        return False
    if provider in {"openai", "custom", "local"} and name.startswith(("gpt-5", "o")):
        # These transports also recognize exact model IDs outside the picker.
        return openai_reasoning_effort(name, "high") is not None
    if provider in {"custom", "local"}:
        return any(model.id.lower() == name for item in registry.providers for model in item.chat_models)
    return False


def supported_efforts(
    dialect: ReasoningDialect, model: str, provider: str, plan: str | None, registry: LLMProviderRegistryModel,
) -> tuple[ReasoningEffort, ...]:
    """Offer only known controls, collapsing policies with identical wire values."""
    name = openai_model_family(model) if model.lower().startswith(("gpt-", "o1", "o3", "o4")) else model.lower()
    if not _verified_model(registry, provider, plan, name):
        return ()
    if dialect is ReasoningDialect.ANTHROPIC_BUDGET:
        if not anthropic_thinking_is_adaptive_only(name):
            return ()
        values = {"low", "medium", "high", "xhigh", "max"}
        if not anthropic_thinking_is_required(name):
            values.add("off")
    elif (
        dialect is ReasoningDialect.DASHSCOPE_ENABLE
        and name in {"qwen3.5-plus", "qwen3.6-plus", "qwen3.7-plus"}
    ) or (dialect is ReasoningDialect.GLM_TOGGLE and name.startswith("mimo-v2.6")):
        return (ReasoningEffort.OFF, ReasoningEffort.ON)
    else:
        if dialect is ReasoningDialect.DEEPSEEK_THINKING and name not in {
            "deepseek-flash", "deepseek-v4-pro", "deepseek-v4-flash", "deepseek-v4.1-flash",
        }:
            return ()
        values = set()
        for depth in (ThinkingDepth.NONE, ThinkingDepth.LOW, ThinkingDepth.MEDIUM,
                      ThinkingDepth.HIGH, ThinkingDepth.MAX):
            effort = wire_effort(dialect, model, provider, depth)
            if effort:
                values.add("off" if effort == "none" else effort)
        # These endpoints distinguish xhigh from max. Automatic escalation
        # continues to use the original five host targets.
        if dialect is ReasoningDialect.OPENAI_EFFORT and name == "gpt-5.2":
            values.add("xhigh")
        if "max" in values and (
            dialect is ReasoningDialect.OPENAI_EFFORT
            or name.startswith(("kimi-k3.2", "minimax-m3.1-flash", "minimax-m4"))
            or (provider == "minimax" and name == "deepseek-flash")
        ):
            values.add("xhigh")
    return tuple(level for level in ReasoningEffort if level.value in values)


def reasoning_options(
    *, account: str, provider: str, plan: str | None, model: str, base_url: str,
    dialect: ReasoningDialect, registry: LLMProviderRegistryModel,
) -> ReasoningOptions | None:
    """Bind a choice to the connection without sending URLs or credentials to chat."""
    efforts = supported_efforts(dialect, model, provider, plan, registry)
    if len(efforts) < 2:
        return None
    endpoint = base_url.rstrip("/")
    if dialect is ReasoningDialect.ANTHROPIC_BUDGET:
        endpoint = endpoint.removesuffix("/v1")
    identity = [account, provider, plan, model, endpoint, dialect.value, efforts]
    key = hashlib.sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()
    return ReasoningOptions(model_key=key, efforts=efforts)


def core_reasoning_options(
    config: AppConfig, registry: LLMProviderRegistryModel,
) -> ReasoningOptions | None:
    """Read the active chat selection without constructing a client or probing an endpoint."""
    selection = config.llm.selections.get(LLMScenario.CORE.value)
    if selection is None or not selection.model.strip():
        return None
    account = selection.provider_id
    settings = config.llm.providers.get(account)
    if settings is None or not settings.enabled or not settings.services.chat.enabled:
        return None
    if not resolve_llm_profile(selection, registry, settings).capabilities.reasoning:
        return None
    try:
        endpoint = resolve_base_url(settings, LLMScenario.CORE, registry=registry)
        provider = transport_for(settings)
    except ValueError:
        return None
    plan = (settings.provider_plan or "").strip().lower() or None
    model = selection.model.strip()
    override = settings.model_metadata_overrides.get(model)
    vendor = model_vendor(registry, provider, plan, model, endpoint, override.vendor if override else None)
    return reasoning_options(
        account=account, provider=provider, plan=plan, model=model, base_url=endpoint,
        dialect=transport_dialect(vendor, messages=provider == "anthropic"), registry=registry,
    )
