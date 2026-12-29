"""Short-lived, clearable result reuse after the host has renewed access."""

from __future__ import annotations

from abc import abstractmethod
from copy import deepcopy
from time import monotonic
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, ProviderPlan, unavailable
from magi_plugin_sdk.tools import ToolResult

_TTL_SECONDS = 900


class CachedProviderTool(CapabilityTool):
    """The cache key is opaque and can only be obtained for an admitted operation."""

    def __init__(self) -> None:
        self._cache: dict[bytes, tuple[float, dict[str, Any]]] = {}
        super().__init__()

    async def clear_user_content(self) -> None:
        self._cache.clear()

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        prepare = context.services.open_providers
        if prepare is None:
            return unavailable()
        plan = await prepare()
        if isinstance(plan, ToolResult):
            return plan
        now = monotonic()
        for key in [key for key, (until, _) in self._cache.items() if until <= now]:
            del self._cache[key]
        cached = self._cache.get(plan.cache_key)
        if cached is not None:
            return ToolResult(success=True, data={
                **deepcopy(cached[1]), "cached": True, "cache_ttl_seconds": _TTL_SECONDS,
            })
        result = await self.resolve(parameters, plan)
        if result.success and isinstance(result.data, dict):
            self._cache[plan.cache_key] = (monotonic() + _TTL_SECONDS, deepcopy(result.data))
        return result

    @abstractmethod
    async def resolve(self, parameters: dict[str, Any], plan: ProviderPlan) -> ToolResult:
        """Compose public results from the granted attempts."""
