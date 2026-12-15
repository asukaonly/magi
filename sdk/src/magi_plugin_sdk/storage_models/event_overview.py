"""Portable persistence values and deterministic row normalization."""

from __future__ import annotations
from itertools import pairwise
from dataclasses import dataclass, field
import math


@dataclass(frozen=True, slots=True)
class EventOverviewQuery:
    """Optional owner bounds require an event_search_v1 session."""

    boundaries: tuple[float, ...]
    retrieval_scopes: tuple[str, ...]
    term_groups: tuple[tuple[str, ...], ...] = ()
    previews_per_bucket: int = 3
    owner_id: str | None = None
    watermark: int | None = None

    def __post_init__(self) -> None:
        if not 2 <= len(self.boundaries) <= 33:
            raise ValueError("Event overviews require between 1 and 32 buckets")
        if any(not math.isfinite(value) for value in self.boundaries):
            raise ValueError("Event overview boundaries must be finite")
        if any(a >= b for a, b in pairwise(self.boundaries)):
            raise ValueError("Event overview boundaries must be increasing")
        if not 0 <= self.previews_per_bucket <= 3:
            raise ValueError("Event overviews allow at most three previews per bucket")
        if self.owner_id is not None or self.watermark is not None:
            if not self.owner_id or not self.owner_id.strip() or self.watermark is None or self.watermark < 0:
                raise ValueError("Owner overviews require both an owner and a watermark")


@dataclass(frozen=True, slots=True)
class EventOverviewCount:
    bucket: int
    source: str
    count: int


@dataclass(frozen=True, slots=True)
class EventOverviewPreview:
    bucket: int
    event_id: str
    timestamp: float
    source: str
    title: str
    summary: str
    importance_score: float = 0.0


@dataclass(frozen=True, slots=True)
class EventOverview:
    counts: list[EventOverviewCount] = field(default_factory=list)
    previews: list[EventOverviewPreview] = field(default_factory=list)
    partial: bool = False
