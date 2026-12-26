"""One eligibility rule for initial attempts, subsequent attempts and maintenance."""

from __future__ import annotations

import math

from magi.config.memory_models import MAX_TRACES_PER_SKILL, MemoryL4Settings


def adaptive_extraction_threshold(base_threshold: int, total_attempts: int) -> int:
    """The trace retention bound is also the maximum reachable sample size."""
    scaled = math.isqrt(base_threshold * max(total_attempts, base_threshold))
    capacity: int = MAX_TRACES_PER_SKILL
    return min(scaled, capacity)


def extraction_due(
    settings: MemoryL4Settings | None,
    *,
    attempts: int,
    pending: int,
    breaker_opened: bool,
) -> bool:
    if settings is None or not settings.enabled or not settings.skill_extraction_enabled:
        return False
    return breaker_opened or pending >= adaptive_extraction_threshold(settings.strategy_extraction_threshold, attempts)
