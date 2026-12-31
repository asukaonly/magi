"""Small factual projections shared by local reading and approved model inputs."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ...memory.period_originals import ReviewPeriod
from ..passive import WEB_SOURCES
from .observations import MUSIC_SOURCES

Family = Literal["notes", "chat", "browser", "music", "git"]
Kind = Literal["note", "words", "title", "directions", "search", "track", "operation"]
SOURCES: dict[Family, tuple[str, ...]] = {
    "notes": ("manual_entry", "note"),
    "chat": ("chat", "history_import"),
    "browser": tuple(sorted(WEB_SOURCES)),
    "music": tuple(sorted(MUSIC_SOURCES)),
    "git": ("git_activity",),
}


@dataclass(frozen=True, slots=True)
class MaterialScope:
    period: ReviewPeriod
    read: frozenset[Family]
    share: frozenset[Family] = frozenset()

    def __post_init__(self) -> None:
        if (
            not self.read
            or not self.read.issubset(SOURCES)
            or not self.share <= self.read
            or "git" in self.share
        ):
            raise ValueError("Invalid original permissions")


@dataclass(frozen=True, slots=True)
class Fact:
    kind: Kind
    text: str
    detail: str = ""
    # These keys never leave the service. Rebind verified links per model request.
    object_key: str = ""
    artist_key: str = ""
    message_key: str = ""
    reply_to: str = ""
    origin: str = ""
    album: str = ""
    disc: int | None = None
    position: int | None = None
    weak: bool = False


@dataclass(frozen=True, slots=True)
class Original:
    family: Family
    source: str
    event_id: str
    timestamp: float
    revision: str
    fact: Fact
    model_allowed: bool


@dataclass(frozen=True, slots=True)
class Coverage:
    family: Family
    readable: int
    shareable: int
    missing_metadata: int
    partial: bool


@dataclass(frozen=True, slots=True)
class Materials:
    scope: MaterialScope
    originals: tuple[Original, ...]
    coverage: tuple[Coverage, ...]

    @property
    def partial(self) -> bool:
        return any(row.partial for row in self.coverage)

    @property
    def permitted(self) -> tuple[Original, ...]:
        return tuple(row for row in self.originals if row.model_allowed)
