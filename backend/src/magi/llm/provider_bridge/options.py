"""Provider option and concurrency helpers for LLM provider bridge."""

from __future__ import annotations

from contextlib import asynccontextmanager
from functools import lru_cache
from ipaddress import ip_address
from typing import Any, AsyncIterator, Awaitable, Callable, Dict, TypedDict, TypeVar, cast
from urllib.parse import urlsplit

from ..anthropic import AnthropicAdapter
from ..openai_transport import openai_reasoning_effort
from ..base import LLMAdapter
from ..model_context import automatic_output_reserve, unknown_model_context
from ..cache_observability import build_cache_observation
from .cache_routing import (
    cache_routing_request_kwargs,
    routing_key_from_event_context,
)
from .tool_protocol import message_groups
from .cache_policy import (
    cache_marked_system_content,
    last_user_message_index,
    mark_history_breakpoint,
    mark_tool_loop_tail_breakpoint,
    vendor_supports_cache_marker,
)
from ...utils.model_context_messages import dynamic_context_start_index
from ...core.model_priority import LLMRequestPriority, effective_model_priority
from ..concurrency_limiter import LLMConcurrencyLimiter
from ..reasoning_dialect import (
    ANTHROPIC_THINKING_BUDGETS,
    ReasoningDialect,
    anthropic_thinking_is_adaptive_only,
    anthropic_thinking_is_required,
    build_reasoning_payload,
    merge_payload,
    resolve_dialect,
)
from ...config import get_config
from ...config.loader import get_llm_provider_registry_file
from ...config.llm_registry import (
    LLMProviderRegistryModel,
    find_chat_model_meta,
    load_llm_provider_registry,
)
from ...config.llm_registry_model_resolution import _BUILTIN_PROVIDER_VENDOR
from ...config.models import ModelVendor, ThinkingDepth
from ...config.vendor_detection import detect_vendor_from_hints

DEFAULT_CHAT_CONCURRENCY_FALLBACK = 4
_THINKING_ANSWER_RESERVE = 4096
T = TypeVar("T")


class _LimiterOptions(TypedDict, total=False):
    limit: int
    defer_background: bool


def _is_loopback_endpoint(base_url: str | None) -> bool:
    """Keep LAN servers and unspecified endpoints on the shared concurrency policy."""
    url = str(base_url or "").strip()
    if not url:
        return False
    try:
        host = urlsplit(url if "://" in url else f"//{url}").hostname or ""
        return host.rstrip(".") == "localhost" or ip_address(host).is_loopback
    except ValueError:
        return False


@lru_cache(maxsize=1)
def _load_provider_registry() -> LLMProviderRegistryModel:
    """Load the packaged LLM provider registry once per process."""
    return load_llm_provider_registry(
        get_llm_provider_registry_file(),
        fallback=LLMProviderRegistryModel(),
    )


class ProviderBridgeOptionsMixin:
    """Apply provider-specific thinking options and request concurrency limits."""

    llm: LLMAdapter
    _concurrency_limiter: LLMConcurrencyLimiter

    def _provider_name(self) -> str:
        return str(getattr(self.llm, "provider_name", "") or "").lower()

    def _provider_plan(self) -> str | None:
        return str(getattr(self.llm, "provider_plan", "") or "").strip().lower() or None

    def is_anthropic(self) -> bool:
        """Return True when the adapter speaks the Anthropic Messages API.

        Transport-level check; reasoning payload shape goes through
        ``ReasoningDialect`` instead.
        """
        return isinstance(self.llm, AnthropicAdapter)

    def _model_supports_reasoning(self) -> bool:
        """Check if the current model advertises reasoning capability."""
        model_meta = find_chat_model_meta(
            _load_provider_registry(),
            self._provider_name(),
            str(getattr(self.llm, "model_name", "unknown")),
            self._provider_plan(),
        )
        if model_meta is not None:
            return bool(model_meta.capabilities.reasoning)
        return False

    def _resolve_model_vendor(self) -> ModelVendor:
        """Resolve the active model's vendor.

        Lookup order:
        1. User config override (``LLMModelMetadataOverrideSettings.vendor``)
           — already merged into runtime model metadata when a resolved
           catalog is available.
        2. Packaged registry: ``LLMModelMetaModel.vendor`` if set,
           otherwise the per-provider builtin default.
        3. Heuristic detection from model id + base url. Only fires for
           custom-gateway models that have no override and no packaged
           entry.
        """
        provider_name = self._provider_name()
        model_name = str(getattr(self.llm, "model_name", "unknown"))

        if hasattr(self.llm, "_model_vendor_override"):
            vendor = self.llm._model_vendor_override
            if isinstance(vendor, ModelVendor):
                return vendor
        else:
            instance_id = getattr(self.llm, "provider_instance_id", None) or provider_name
            settings = getattr(getattr(get_config(), "llm", None), "providers", {}).get(instance_id)
            if settings is not None:
                override = settings.model_metadata_overrides.get(model_name)
                if override is not None and override.vendor is not None:
                    return override.vendor

        # 2: packaged registry
        model_meta = find_chat_model_meta(
            _load_provider_registry(), provider_name, model_name, self._provider_plan()
        )
        if model_meta is not None and model_meta.vendor is not None:
            return model_meta.vendor
        builtin_default = _BUILTIN_PROVIDER_VENDOR.get(provider_name)
        if builtin_default is not None:
            return builtin_default

        # 3: detect from model id / base url for custom-gateway models
        return detect_vendor_from_hints(
            model_id=model_name,
            base_url=getattr(self.llm, "base_url", None),
        )

    def _resolve_reasoning_dialect(self) -> ReasoningDialect:
        """Only the Messages transport can accept native thinking parameters."""
        if self.is_anthropic():
            return ReasoningDialect.ANTHROPIC_BUDGET
        vendor = self._resolve_model_vendor()
        if vendor == ModelVendor.ANTHROPIC:
            return ReasoningDialect.NONE
        return resolve_dialect(vendor)

    def resolve_effective_reasoning_depth(
        self,
        requested: ThinkingDepth,
    ) -> ThinkingDepth:
        """Return the closest depth the active provider dialect can express."""

        dialect = self._resolve_reasoning_dialect()
        model_id = self.llm.model_name.lower()
        if dialect is ReasoningDialect.GLM_TOGGLE and model_id.startswith(("glm-5.3", "kimi-k3.1")):
            if requested in {ThinkingDepth.NONE, ThinkingDepth.LOW}:
                return ThinkingDepth.LOW
            return ThinkingDepth.MAX if requested is ThinkingDepth.MAX else ThinkingDepth.HIGH
        if model_id.startswith(("gemini-3.", "gemini-4-")):
            if requested is ThinkingDepth.NONE:
                return ThinkingDepth.LOW
            if requested is ThinkingDepth.MAX and model_id not in {"gemini-4-neon", "gemini-4-hydrogen"}:
                return ThinkingDepth.HIGH
            return requested
        if model_id == "qwen4-max":
            return ThinkingDepth.HIGH if requested is ThinkingDepth.MEDIUM else requested
        if model_id.startswith("minimax-m3.1-flash") or model_id == "grok-4.7":
            return ThinkingDepth.LOW if requested is ThinkingDepth.NONE else requested
        if dialect is ReasoningDialect.NONE:
            return ThinkingDepth.NONE
        if dialect is ReasoningDialect.OPENAI_EFFORT:
            effort = openai_reasoning_effort(model_id, requested.value)
            if effort is not None:
                return ThinkingDepth.MAX if effort == "xhigh" else ThinkingDepth(effort)
            if not self._model_supports_reasoning():
                return ThinkingDepth.NONE
            return ThinkingDepth.HIGH if requested is ThinkingDepth.MAX else requested
        if dialect is ReasoningDialect.DEEPSEEK_THINKING:
            if requested is ThinkingDepth.NONE:
                return ThinkingDepth.NONE
            return ThinkingDepth.MAX if requested is ThinkingDepth.MAX else ThinkingDepth.HIGH
        if dialect in {ReasoningDialect.DASHSCOPE_ENABLE, ReasoningDialect.GLM_TOGGLE}:
            return ThinkingDepth.NONE if requested is ThinkingDepth.NONE else ThinkingDepth.HIGH
        if dialect is ReasoningDialect.ANTHROPIC_BUDGET:
            model_id = str(getattr(self.llm, "model_name", ""))
            if requested is ThinkingDepth.NONE and anthropic_thinking_is_required(model_id):
                return ThinkingDepth.LOW
        return requested

    def _apply_anthropic_thinking_options(
        self,
        kwargs: Dict[str, Any],
        thinking_depth: ThinkingDepth,
    ) -> Dict[str, Any]:
        """Apply Anthropic extended-thinking options to request kwargs.

        Anthropic's Messages API has stricter rules than the generic
        dialect builder can express, so the budget path is owned here:

        - When thinking is enabled, ``temperature`` and ``top_k`` must be
          removed entirely (NOT set to 1), and ``top_p`` is only allowed
          inside ``[0.95, 1.0]`` — otherwise it must be removed too.
        - Budgeted models need ``budget_tokens >= 1024`` and strictly
          ``< max_tokens``; we bump ``max_tokens`` to leave answer
          headroom when the budget would meet or exceed it.
        - Adaptive-only models use effort instead of token budgets and reject
          sampling parameters. Required-thinking models clamp NONE to LOW.
        """
        model_id = self.llm.model_name
        if anthropic_thinking_is_adaptive_only(model_id):
            for key in ("temperature", "top_p", "top_k"):
                kwargs.pop(key, None)
            depth = self.resolve_effective_reasoning_depth(thinking_depth)
            kwargs["thinking"] = {"type": "disabled" if depth is ThinkingDepth.NONE else "adaptive"}
            kwargs["output_config"] = {
                **kwargs.get("output_config", {}),
                "effort": "low" if depth is ThinkingDepth.NONE else depth.value,
            }
            return kwargs
        if thinking_depth == ThinkingDepth.NONE:
            return kwargs

        kwargs.pop("temperature", None)
        kwargs.pop("top_k", None)
        top_p = kwargs.get("top_p")
        if top_p is not None and not (0.95 <= float(top_p) <= 1.0):
            kwargs.pop("top_p", None)

        budget = ANTHROPIC_THINKING_BUDGETS.get(thinking_depth)
        if budget is None:
            return kwargs
        max_tokens = kwargs.get("max_tokens")
        if isinstance(max_tokens, int) and budget >= max_tokens:
            kwargs["max_tokens"] = budget + _THINKING_ANSWER_RESERVE
        profile = getattr(self.llm, "model_context", None)
        if profile is not None and profile.max_output_tokens:
            kwargs["max_tokens"] = min(kwargs["max_tokens"], profile.max_output_tokens)
            if kwargs["max_tokens"] <= 1_024:
                raise ValueError("Model output capacity cannot fit the minimum thinking budget")
            budget = min(budget, max(1_024, kwargs["max_tokens"] - _THINKING_ANSWER_RESERVE))
        kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
        return kwargs

    def _apply_provider_options(
        self,
        kwargs: Dict[str, Any],
        thinking_depth: ThinkingDepth,
    ) -> Dict[str, Any]:
        """Inject vendor-specific reasoning parameters into LLM request kwargs."""
        profile = getattr(self.llm, "model_context", None) or unknown_model_context(self.llm)
        tokens = kwargs.get("max_tokens")
        if (tokens is not None and thinking_depth is ThinkingDepth.NONE
                and self.resolve_effective_reasoning_depth(thinking_depth) is not ThinkingDepth.NONE):
            # Mandatory reasoning shares the output allowance even for short classifications.
            tokens = max(tokens, min(16_384, automatic_output_reserve(profile)))
            kwargs["max_tokens"] = tokens
        if tokens is None:
            if self.is_anthropic():
                kwargs["max_tokens"] = automatic_output_reserve(profile)
            else:
                kwargs.pop("max_tokens", None)
        elif profile.max_output_tokens:
            kwargs["max_tokens"] = min(tokens, profile.max_output_tokens)
        dialect = self._resolve_reasoning_dialect()

        # Anthropic budget is special-cased ahead of the generic builder:
        # it has to strip incompatible sampling params, guarantee
        # max_tokens headroom, and switch adaptive-only models to the
        # budget-less ``adaptive`` shape (see helper docstring).
        if dialect == ReasoningDialect.ANTHROPIC_BUDGET:
            return self._apply_anthropic_thinking_options(kwargs, thinking_depth)

        model_id = self.llm.model_name.lower()
        if model_id.startswith(("gemini-3.", "gemini-4-")) or model_id == "qwen4-max":
            depth = self.resolve_effective_reasoning_depth(thinking_depth)
            if model_id == "qwen4-max":
                kwargs = merge_payload(kwargs, {"_extra_body": {"enable_thinking": depth is not ThinkingDepth.NONE}})
                if depth is ThinkingDepth.NONE:
                    if "max_tokens" in kwargs:
                        kwargs["max_tokens"] = min(kwargs["max_tokens"], 131_072)
                    return kwargs
                kwargs["extra_body"].update(thinking_display="summarized", preserve_thinking=True)
            effort = "xhigh" if depth is ThinkingDepth.MAX else depth.value
            if thinking_depth is ThinkingDepth.NONE and model_id.startswith("gemini-3.") and "flash" in model_id:
                effort = "minimal"
            kwargs["reasoning_effort"] = effort
            return kwargs

        # Relays may expose a known OpenAI model without a local catalog entry.
        if dialect is ReasoningDialect.OPENAI_EFFORT:
            effort = openai_reasoning_effort(self.llm.model_name, thinking_depth.value)
            if effort is not None:
                kwargs["reasoning_effort"] = effort
                return kwargs
            if not self._model_supports_reasoning():
                return kwargs

        if model_id.startswith(("kimi-k3.1", "minimax-m3.1-flash")) or model_id == "grok-4.7":
            depth = self.resolve_effective_reasoning_depth(thinking_depth)
            kwargs["reasoning_effort"] = "xhigh" if model_id == "grok-4.7" and depth is ThinkingDepth.MAX else depth.value
            return kwargs
        if dialect is ReasoningDialect.GLM_TOGGLE and self.llm.model_name.lower().startswith("glm-5.3"):
            return merge_payload(kwargs, {
                "_kwargs": {"reasoning_effort": self.resolve_effective_reasoning_depth(thinking_depth).value},
                "_extra_body": {"thinking": {"type": "enabled", "clear_thinking": False}},
            })

        if (
            dialect is ReasoningDialect.DEEPSEEK_THINKING
            and thinking_depth is not ThinkingDepth.NONE
            and kwargs.get("messages")
        ):
            # A host-initiated read has no model reasoning. DeepSeek requires
            # the field on tool turns even then. Keep this on the wire only.
            kwargs["messages"] = [
                {**message, "reasoning_content": ""}
                if message.get("role") == "assistant"
                and message.get("tool_calls")
                and message.get("reasoning_content") is None
                else message
                for message in kwargs["messages"]
            ]

        payload = build_reasoning_payload(dialect, thinking_depth)
        return cast(Dict[str, Any], merge_payload(kwargs, payload))

    def _cache_marked_system(self, system_prompt: str, *, cache_whole: bool = False) -> Any:
        """Build the system content with a prompt-cache breakpoint.

        For marker-capable vendors (Anthropic, Qwen/DashScope) the byte-stable
        head — split at the renderer's boundary — gets an ``ephemeral``
        cache_control marker; for automatic-only vendors the boundary is simply
        stripped and a plain string returned. Used by every Anthropic ``system``
        and OpenAI system-message construction site (#110).

        ``cache_whole`` is for auxiliary calls (routing, memory extraction) whose
        whole system prompt is byte-stable but carries no renderer boundary: the
        entire system is marked as one cacheable block for marker vendors.
        """
        vendor = self._marker_vendor()
        # The system head is stable across turns AND conversations, so a 1h TTL
        # (2x write) amortizes far better than the 5m default; only Anthropic is
        # known to honor the longer TTL, so keep DashScope on the default.
        ttl = "1h" if vendor == ModelVendor.ANTHROPIC else None
        return cache_marked_system_content(
            system_prompt,
            supports_marker=vendor_supports_cache_marker(vendor),
            ttl=ttl,
            cache_whole=cache_whole,
        )

    def _mark_message_cache_breakpoints(
        self,
        injected_messages: list[Dict[str, Any]],
        api_messages: list[Dict[str, Any]],
    ) -> list[Dict[str, Any]]:
        """Add message-stream cache breakpoints to converted request messages.

        Marker vendors (Anthropic, DashScope — both honor inline ``cache_control``;
        the latter verified by direct probe) cache by prefix and need explicit
        markers. Two breakpoints, both 5m (they sit after the 1h system head,
        satisfying Anthropic's 1h-before-5m ordering):

        - **Rolling history**: the message before the current run's typed
          dynamic context is the stable history boundary.
        - **Tool-loop tail**: when the raw turn ends in a tool result we are
          mid-loop; mark the last message so the next loop iteration hits the
          growing tool history (P2b made it append-only/cacheable).

        ``tool``-role messages are never marked: OpenAI-compatible tool results
        carry role ``tool`` with plain-string content, and not every compat
        endpoint accepts a content-block list there. Anthropic converts tool
        results to role ``user``, so this guard never skips on the native path —
        the Anthropic behavior is unchanged.

        Native parallel results share one index on the wire.
        No-op for non-marker vendors or first turns.
        """
        if not vendor_supports_cache_marker(self._marker_vendor()):
            return api_messages
        if self.is_anthropic():
            injected_messages = [group[0] for group in message_groups(injected_messages)]
        context_start_index = dynamic_context_start_index(injected_messages)
        boundary_index = (
            context_start_index - 1
            if context_start_index >= 0
            else last_user_message_index(injected_messages) - 1
        )
        if (
            0 <= boundary_index < len(api_messages)
            and api_messages[boundary_index].get("role") != "tool"
        ):
            api_messages = mark_history_breakpoint(api_messages, boundary_index)
        tail_active = (
            bool(injected_messages)
            and injected_messages[-1].get("role") == "tool"
            and bool(api_messages)
            and api_messages[-1].get("role") != "tool"
        )
        return mark_tool_loop_tail_breakpoint(api_messages, active=tail_active)

    def _marker_vendor(self) -> ModelVendor:
        """Vendor used for cache-marker capability decisions (Anthropic if the
        native path is active, else the resolved OpenAI-compatible vendor)."""
        if self.is_anthropic():
            return ModelVendor.ANTHROPIC
        vendor = self._resolve_model_vendor()
        return ModelVendor.GENERIC if vendor == ModelVendor.ANTHROPIC else vendor

    def _apply_cache_routing(
        self, kwargs: Dict[str, Any], event_context: Dict[str, Any] | None
    ) -> Dict[str, Any]:
        """Merge provider cache-routing extras into OpenAI-compatible request kwargs.

        OpenAI's ``prompt_cache_key`` (body) / xAI's ``x-grok-conv-id`` (header)
        pin a conversation to a cache-warm backend node, lifting the hit rate.
        Keyed on ``session_id``, vendor-gated, and merged so existing
        ``extra_body``/``extra_headers`` (e.g. reasoning options) survive. No-op
        when there's no key or the vendor has no hint. OpenAI-compatible path only
        (#98).
        """
        extras = cache_routing_request_kwargs(
            self._resolve_model_vendor(), routing_key_from_event_context(event_context)
        )
        for field, value in extras.items():
            kwargs[field] = {**(kwargs.get(field) or {}), **value}
        return kwargs

    def _with_cache_observation(
        self,
        event_context: Dict[str, Any] | None,
        *,
        system_prompt: str,
        tools: list[dict[str, Any]] | None,
        messages: list[dict[str, Any]] | None = None,
        cache_whole_system: bool = False,
    ) -> Dict[str, Any]:
        """Attach sanitized prompt-cache diagnostics to the event context."""
        config = get_config()
        lifecycle = getattr(config, "lifecycle", None)
        llm_usage = getattr(lifecycle, "llm_usage", None)
        settings = getattr(llm_usage, "cache_observability", None)
        context: Dict[str, Any] = dict(event_context or {})
        context.pop("dispatch_id", None)
        provider_id = getattr(self.llm, "provider_instance_id", None) or self._provider_name()
        provider_settings = config.llm.providers.get(provider_id)
        if provider_settings is not None:
            override = provider_settings.model_metadata_overrides.get(self.llm.model_name)
            if override is not None and override.cost is not None:
                context["cost_override"] = override.cost.model_dump(mode="json", exclude_unset=True)
        if settings is not None and not bool(getattr(settings, "enabled", True)):
            return context

        store_tool_names = True
        if settings is not None:
            store_tool_names = bool(getattr(settings, "store_tool_names", True))
        context["cache_observation"] = build_cache_observation(
            system_prompt=system_prompt,
            tools=tools,
            vendor=self._marker_vendor(),
            event_context=context,
            cache_whole_system=cache_whole_system,
            store_tool_names=store_tool_names,
            messages=messages,
        )
        return context

    def _build_concurrency_key(self, request_family: str) -> str:
        base_url = getattr(self.llm, "base_url", None)
        return cast(
            str,
            LLMConcurrencyLimiter.build_key(
                provider_name=self._provider_name(),
                provider_instance_id=getattr(self.llm, "provider_instance_id", None),
                provider_plan=self._provider_plan(),
                model_name=str(getattr(self.llm, "model_name", "unknown")),
                request_family=request_family,
                base_url=base_url,
            ),
        )

    def _chat_limiter_options(self, key: str) -> _LimiterOptions:
        """Explicit limits take precedence over the conservative loopback default."""
        runtime_config = get_config()
        runtime_override = getattr(runtime_config.llm, "model_runtime_overrides", {}) or {}
        override = runtime_override.get(key)
        if override is not None:
            override_limit = getattr(override, "max_concurrency", None)
            if override_limit is not None:
                return {"limit": int(override_limit)}

        options: _LimiterOptions = {"limit": DEFAULT_CHAT_CONCURRENCY_FALLBACK}
        if _is_loopback_endpoint(getattr(self.llm, "base_url", None)):
            options["defer_background"] = True
        return options

    async def _run_with_concurrency_limit(
        self,
        *,
        request_family: str,
        operation: Callable[[], Awaitable[T]],
        priority: LLMRequestPriority | str | int | None = None,
    ) -> T:
        key = self._build_concurrency_key(request_family)
        return cast(
            T,
            await self._concurrency_limiter.run_with_limit(
                key,
                operation,
                priority=effective_model_priority(priority),
                **self._chat_limiter_options(key),
            ),
        )

    @asynccontextmanager
    async def _limit_concurrency(
        self,
        *,
        request_family: str,
        priority: LLMRequestPriority | str | int | None = None,
    ) -> AsyncIterator[None]:
        key = self._build_concurrency_key(request_family)
        async with self._concurrency_limiter.limit(
            key, priority=effective_model_priority(priority), **self._chat_limiter_options(key)
        ):
            yield
