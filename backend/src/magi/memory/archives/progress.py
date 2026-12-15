"""Short-lived progress for read-only recall of retained batches."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
import secrets
import time
from typing import Any, Protocol

from .models import ArchivedL1Evidence

_MAX_CURSORS = 32
_MAX_IDENTITIES = 262_144
_MAX_AGE_SECONDS = 600


class ArchiveCursorExpired(ValueError):
    """The query, archive set or access scope changed, or the worker restarted."""


def fingerprint(*parts: Any) -> bytes:
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":")).encode()).digest()


def catalogue_signature(paths: list[Path]) -> bytes:
    """Bind positions to the ordered files and their current revisions, including WAL writes."""
    digest = hashlib.sha256()
    for path in paths:
        for member in (path, path.with_name(path.name + "-wal")):
            try:
                info = member.lstat()
            except FileNotFoundError:
                continue
            # SQLite can create an empty WAL even on a query-only connection.
            if member != path and info.st_size == 0:
                continue
            digest.update(fingerprint(member.name, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    return digest.digest()


class ArchiveRanker(Protocol):
    async def add(self, records: list[ArchivedL1Evidence], *, encode: bool) -> list[ArchivedL1Evidence]: ...
    async def finish(self, fallback: list[ArchivedL1Evidence]) -> tuple[list[ArchivedL1Evidence], bool]: ...


@dataclass(slots=True)
class ArchiveScan:
    """Each scan has one caller. The API receives only its sanitized report."""

    scope: bytes
    bounded: bool
    cursor: str | None = None
    epoch: int = 0
    scanned_files: int = 0
    total_candidate_files: int = 0
    scanned_rows: int = 0
    oldest_scanned_ts: float | None = None
    errors: int = 0
    budget_exhausted: bool = False
    next_cursor: str | None = None
    ranker: ArchiveRanker | None = field(default=None, repr=False)
    active_states: Callable[[list[str]], Awaitable[dict[str, bool]]] | None = field(default=None, repr=False)
    # Internal bounded aggregators consume only authorized matches. Callers
    # discard the accumulator if the scan fails its final revision check.
    observe_l1: Callable[[ArchivedL1Evidence], None] | None = field(default=None, repr=False)
    semantic_incomplete: bool = False
    semantic_ids: set[str] = field(default_factory=set, repr=False)

    def report(self, status: str = "", reason: str = "") -> dict[str, Any]:
        if not status:
            status = "partial" if self.budget_exhausted or self.errors or self.semantic_incomplete else "complete"
            if self.semantic_incomplete:
                reason = "archive_semantic_incomplete"
        return {
            "status": status, "reason": reason,
            "scanned_files": self.scanned_files, "total_candidate_files": self.total_candidate_files,
            "scanned_rows": self.scanned_rows, "oldest_scanned_ts": self.oldest_scanned_ts,
            "errors": self.errors, "budget_exhausted": self.budget_exhausted,
            "next_cursor": self.next_cursor,
        }


@dataclass(slots=True)
class Position:
    file_index: int = 0
    layer: str = "l1"
    before_row: int | None = None


@dataclass(slots=True)
class _Checkpoint:
    binding: bytes
    expires_at: float
    position: Position
    seen: frozenset[bytes]
    previous_errors: int


class ArchiveCursors:
    """Keep no query, record content, file paths or raw IDs between reads."""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, _Checkpoint] = OrderedDict()

    def resume(self, scan: ArchiveScan, signature: bytes) -> tuple[Position, set[bytes]]:
        if scan.cursor is None:
            return Position(), set()
        page = self._entries.get(scan.cursor)
        if (
            page is None
            or page.expires_at <= time.monotonic()
            or page.binding != fingerprint(scan.scope.hex(), scan.epoch, signature.hex())
        ):
            raise ArchiveCursorExpired
        scan.errors = page.previous_errors
        return page.position, set(page.seen)

    def suspend(
        self, scan: ArchiveScan, signature: bytes, position: Position, seen: set[bytes],
    ) -> None:
        scan.budget_exhausted = True
        if len(seen) > _MAX_IDENTITIES:
            return
        now = time.monotonic()
        while self._entries and (
            len(self._entries) >= _MAX_CURSORS
            or next(iter(self._entries.values())).expires_at <= now
            or sum(len(item.seen) for item in self._entries.values()) + len(seen) > _MAX_IDENTITIES
        ):
            self._entries.popitem(last=False)
        token = secrets.token_urlsafe(24)
        self._entries[token] = _Checkpoint(
            fingerprint(scan.scope.hex(), scan.epoch, signature.hex()),
            now + _MAX_AGE_SECONDS, position, frozenset(seen), scan.errors,
        )
        scan.next_cursor = token
