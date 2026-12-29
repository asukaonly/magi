"""Invoke a single selected transport without exporting service configuration."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

from magi_plugin_sdk.deadline import remaining_seconds
from magi_plugin_sdk.providers import WebSearchRequest, WebSearchResult
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult

from magi.i18n import t
from ..utils.network_safety import WebFetchPolicyError
from .catalog import ProviderSlot
from .http_errors import ProviderRateLimitError, SearchChallenge, WeatherEndpointError
from .web_search.rate_limit import get_web_search_rate_limiter


def denied() -> ToolResult:
    return ToolResult(
        success=False, error_code=ToolErrorCode.POLICY_BLOCKED.value,
        error="The authorized provider, policy or connection changed. Request a new operation.",
        data={"retryable": False, "terminal": True},
    )


async def _execute(slot: ProviderSlot, parameters: dict[str, Any], proxy_url: str | None) -> dict[str, Any]:
    if slot.selection is not None:
        request = WebSearchRequest.model_validate(parameters)
        response = await slot.selection.implementation.execute(request)
        if not isinstance(response, WebSearchResult) or len(response.results) > request.num_results:
            raise ValueError("Invalid web search provider response")
        return {
            "provider": slot.name, "total": len(response.results),
            "results": [item.model_dump(mode="json", exclude_none=True) for item in response.results],
        }

    if slot.native is None:
        raise ValueError("Missing native provider")
    payload = {**parameters, "proxy_url": proxy_url}
    if "timeout_ms" in payload:
        remaining = remaining_seconds(payload["timeout_ms"] / 1000)
        if remaining is None or remaining <= 0:
            raise TimeoutError("Provider deadline expired")
        payload["timeout_ms"] = max(1, int(remaining * 1000))
    return await slot.native.execute(payload, slot.config)


async def dispatch(
    slot: ProviderSlot, parameters: dict[str, Any], *, proxy_url: str | None,
    authorized: Callable[[], Awaitable[bool]],
) -> ToolResult:
    """Charge a rate slot before the final destination check. Reject late results."""
    limiter = get_web_search_rate_limiter() if slot.name == "brave" and slot.native is not None else None
    if limiter is not None:
        await limiter.wait(slot.name)
    if not await authorized():
        return denied()
    try:
        value = await _execute(slot, parameters, proxy_url)
        result = ToolResult(success=True, data=value)
    except WebFetchPolicyError as exc:
        result = ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.POLICY_BLOCKED.value)
    except SearchChallenge:
        result = ToolResult(
            success=False, error_code=ToolErrorCode.PROVIDER_CHALLENGE.value,
            error=t("tools.web_search.duckduckgo_challenge.error"),
            data={"terminal": True, "retryable": False, "actual_provider": slot.name},
        )
    except WeatherEndpointError:
        result = ToolResult(
            success=False, error_code=ToolErrorCode.QWEATHER_BASE_URL_REQUIRED.value,
            error="The weather API host was rejected. Check tool.weather.providers.qweather.base_url.",
            data={"config_path": "tool.weather.providers.qweather.base_url"},
        )
    except ProviderRateLimitError as exc:
        if limiter is not None:
            limiter.defer(slot.name, exc.retry_after_seconds)
        result = ToolResult(
            success=False, error_code=ToolErrorCode.RATE_LIMITED.value, error="Provider rate limit reached.",
            data={"retry_after_seconds": exc.retry_after_seconds} if exc.retry_after_seconds is not None else None,
        )
    except (TimeoutError, asyncio.TimeoutError):
        result = ToolResult(success=False, error_code=ToolErrorCode.TIMEOUT.value, error="Provider request timed out.")
    except ValueError:
        result = ToolResult(
            success=False, error_code=ToolErrorCode.INVALID_CONFIG.value,
            error="Invalid provider configuration or response.",
        )
    except Exception:
        # Transport errors can contain credentials, entire response bodies or proxy URLs.
        result = ToolResult(
            success=False, error_code=ToolErrorCode.PROVIDER_ERROR.value, error="Provider request failed.",
        )
    return result if await authorized() else denied()
