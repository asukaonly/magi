"""Resolve local preparation costs independently of history scope and ranking."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

_MIB = 1024**2
_DEFAULTS = {"economy": (32, False), "auto": (160, True), "speed": (384, True)}


@dataclass(frozen=True, slots=True)
class HistoryPolicy:
    cache_bytes: int = 160 * _MIB
    prewarm: bool = True
    prepare_relations: bool = False

    @classmethod
    def resolve(cls, memory: Any) -> HistoryPolicy:
        settings = getattr(memory, "history_performance", None)
        if settings is None:
            return cls()
        mode = settings.mode
        capacity, warm = _DEFAULTS[mode]
        if settings.cache_mib is not None:
            capacity = settings.cache_mib
        if settings.prewarm is not None:
            warm = settings.prewarm
        return cls(capacity * _MIB, bool(warm and capacity), mode == "speed")
