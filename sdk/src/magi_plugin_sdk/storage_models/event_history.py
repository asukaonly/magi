"""Chronological, owner-scoped historical event reads independent of model retrieval."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from pydantic import ConfigDict

from .source_facets import SOURCE_LABEL_FACETS


@dataclass(frozen=True, slots=True)
class EventHistoryQuery:
    """Read a half-open interval, strictly beyond a key in occurrence order."""

    # Local providers receive an existing instance instead of a JSON payload.
    __pydantic_config__ = ConfigDict(revalidate_instances="always")

    user_id: str
    watermark: int
    text: str = ""
    start: float | None = None
    end: float | None = None
    source_type: str | None = None
    source_connection_id: str | None = None
    seek: tuple[float, str] | None = None
    direction: Literal["before", "after"] = "before"
    limit: int = 50
    source_label_facets: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.user_id.strip() or self.watermark < 0 or not 1 <= self.limit <= 101:
            raise ValueError("History reads require an owner, a watermark and a bounded page")
        if self.source_label_facets and not (
            self.source_type and self.text and self.source_label_facets == SOURCE_LABEL_FACETS
        ):
            raise ValueError("Source label search requires a source and literal text")
        if self.direction not in ("before", "after") or len(self.text) > 256 or "\x00" in self.text:
            raise ValueError("Invalid history direction or text")
        if any(v is not None and not math.isfinite(v) for v in (self.start, self.end)):
            raise ValueError("History bounds must be finite")
        if self.start is not None and self.end is not None and self.start >= self.end:
            raise ValueError("History interval must increase")
        if self.seek is not None and (not math.isfinite(self.seek[0]) or not self.seek[1]):
            raise ValueError("Invalid history position")
