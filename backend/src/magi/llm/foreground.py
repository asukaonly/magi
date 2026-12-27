"""Resolve scheduling hints using the same scenario and adapter as provider dispatch."""

from __future__ import annotations

from typing import cast

from ..config.models import LLMScenario
from .base import LLMAdapter
from .concurrency_limiter import (
    ForegroundReservation as ForegroundReservation,
    get_llm_concurrency_limiter,
)
from .provider import get_scenario_llm_pool
from .provider_bridge import LLMProviderBridge
from .scenario_pool import ScenarioLLMPool


def _bridge(scenario: LLMScenario, pool: ScenarioLLMPool | None) -> LLMProviderBridge | None:
    if scenario in (LLMScenario.EMBEDDING, LLMScenario.IMAGE_GENERATION):
        return None
    try:
        source = pool if pool is not None else get_scenario_llm_pool()
        adapter = source.get(scenario)
    except (RuntimeError, ValueError):
        # Optional hints must not change the dispatch owner's missing-model handling.
        return None
    return LLMProviderBridge(cast(LLMAdapter, adapter)) if adapter is not None else None


def reserve_foreground(
    scenario: LLMScenario, *, ttl_seconds: float, pool: ScenarioLLMPool | None = None
) -> ForegroundReservation:
    """Reserve a dispatch opportunity without acquiring or waiting for a permit."""
    bridge = _bridge(scenario, pool)
    if bridge is None:
        return ForegroundReservation()
    return bridge.reserve_foreground(ttl_seconds=ttl_seconds)


def background_delay(scenario: LLMScenario, *, pool: ScenarioLLMPool | None = None) -> float:
    """Return seconds until the next pre-claim check, or zero to proceed normally."""
    if not get_llm_concurrency_limiter().has_foreground_pressure():
        return 0.0
    bridge = _bridge(scenario, pool)
    return bridge.background_delay() if bridge is not None else 0.0
