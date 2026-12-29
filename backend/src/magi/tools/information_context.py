"""Authorize one search, page fetch or weather query on a fixed provider catalog."""

from __future__ import annotations

from copy import deepcopy
from functools import partial
import ipaddress
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from magi_plugin_sdk.capability_tools import CapabilityServices, ProviderAttempt, ProviderPlan
from magi_plugin_sdk.tools import Tool, ToolErrorCode, ToolResult

from magi.config.models import WeatherToolSettings, WebFetchToolSettings, WebSearchToolSettings
from magi.core.tool_context import ToolExecutionContext
from magi.i18n import effective_app_language_code, t
from .builtin.web_search_tool import SearchQuery
from .providers.catalog import ProviderCatalog, ProviderSlot, provider_catalog
from .providers.dispatch import denied, dispatch
from .utils.network_safety import RFC2544_FAKE_IP_COMPATIBILITY_REQUIRED, blocked_url_target_reason

if TYPE_CHECKING:
    from .invocation_context import InvocationScope
    from .registry import ToolRegistry

_SEARCH_PRIORITY = ("brave", "tavily", "perplexity", "searxng", "duckduckgo")


def _blocked(hostname: str, reason: str, *, interactive: bool) -> ToolResult:
    code = ToolErrorCode.POLICY_BLOCKED.value
    if interactive and "RFC 2544 benchmark range" in reason:
        try:
            ipaddress.ip_address(hostname)
        except ValueError:
            code = RFC2544_FAKE_IP_COMPATIBILITY_REQUIRED
    return ToolResult(
        success=False, error=f"Blocked web-fetch URL: {reason}", error_code=ToolErrorCode.POLICY_BLOCKED.value,
        data={"reason": reason, "reason_code": code, "retryable": False},
    )


async def _fetch(
    params: dict[str, Any], config: WebFetchToolSettings, *, interactive: bool, proxy: bool,
) -> tuple[str, dict[str, Any]] | ToolResult:
    url = params["url"].strip()
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.scheme not in {"http", "https"} or parsed.username is not None:
            raise ValueError("Invalid web-fetch URL")
    except ValueError:
        return ToolResult(
            success=False, error="Use an HTTP or HTTPS URL with a host and no credentials.",
            error_code=ToolErrorCode.INVALID_URL.value,
        )
    if not interactive and proxy:
        return denied()
    policy: dict[str, Any] = {
        "allow_private_network": interactive and config.allow_private_network,
        "private_network_allowlist": list(config.private_network_allowlist) if interactive else [],
        "allow_rfc2544_benchmark_range": interactive and config.allow_rfc2544_benchmark_range,
    }
    reason = await blocked_url_target_reason(url, **policy)
    if reason:
        return _blocked(host, reason, interactive=interactive)
    return (params.get("mode", "auto") if interactive else "http"), {
        "url": url, "timeout_ms": params.get("timeout_ms", 15000),
        "wait_until": params.get("wait_until", "networkidle"), **policy,
    }


def information_service(
    scope: InvocationScope, registry: ToolRegistry, tool: Tool, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Issue at most one operation per eligible transport, bound before any awaits."""
    active = registry.registration_guard(tool)
    catalog = provider_catalog(tool, plugins=registry.providers_for(tool))
    payload = deepcopy(parameters)

    async def authorized() -> bool:
        if host.before_dispatch is not None:
            try:
                await host.before_dispatch()
            except (PermissionError, RuntimeError):
                return False
        return not await host.is_cancelled() and active() and catalog.current()

    async def open_providers() -> ProviderPlan | ToolResult:
        if not catalog.settings.enabled or not await authorized():
            return denied()
        settings = catalog.settings
        query: SearchQuery | None = None
        order: tuple[str, ...]
        if isinstance(settings, WebFetchToolSettings):
            checked = await _fetch(
                payload, settings, interactive=host.execution_preset == "chat", proxy=bool(catalog.proxy_url),
            )
            if isinstance(checked, ToolResult):
                return checked
            name, args = checked
            order = ("http", "browser", "curl") if name == "auto" else (name,)
        elif isinstance(settings, WeatherToolSettings):
            name = settings.default_provider
            order = (name,)
            args = {
                "location": payload["location"], "days": payload.get("days", 3),
                "lang": payload.get("lang") or effective_app_language_code(default="en"),
                "mode": payload.get("mode", "current"),
            }
        else:
            parsed = SearchQuery.parse(payload)
            if isinstance(parsed, ToolResult):
                return parsed
            query = parsed
            name = settings.default_provider
            order = tuple(dict.fromkeys((name, *_SEARCH_PRIORITY, *catalog.names)))
            args = {"query": query.executed, "num_results": query.limit}
        slots = {slot.name: slot for slot in catalog.providers if slot.ready}
        candidates = [slots[key] for key in order if key in slots]
        if not candidates:
            return _unavailable(catalog)
        if not await authorized():
            return denied()

        async def attempt(slot: ProviderSlot) -> ToolResult:
            result = await dispatch(slot, args, proxy_url=catalog.proxy_url, authorized=authorized)
            if query is not None and result.success and isinstance(result.data, dict):
                result.data.update(query=query.text, executed_query=query.executed)
                if query.bounds:
                    result.data["date_range_applied"] = query.bounds
            return result

        return ProviderPlan(
            primary=name,
            attempts=tuple(ProviderAttempt(slot.name, scope.once(partial(attempt, slot))) for slot in candidates),
            cache_key=catalog.cache_key((
                host.agent_id, host.caller_user_id, host.caller_session_id, host.execution_preset,
            ), payload),
        )

    return CapabilityServices(open_providers=scope.once(open_providers))


def _unavailable(catalog: ProviderCatalog) -> ToolResult:
    if isinstance(catalog.settings, WebSearchToolSettings):
        return ToolResult(
            success=False, error=t("tools.web_search.no_providers.error"),
            error_code=ToolErrorCode.NO_PROVIDERS_CONFIGURED.value,
            data={"terminal": True, "retryable": False},
        )
    return ToolResult(
        success=False, error="The selected provider is unavailable. Check its settings.",
        error_code=ToolErrorCode.PROVIDER_NOT_CONFIGURED.value,
    )
