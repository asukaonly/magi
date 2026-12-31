"""Rehydrate saved groups from the current authorized originals, without another model call."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import asdict, dataclass
import json
import secrets
import time
from typing import Any, Literal

from ...memory.album_editions import Edition, EditionInfo, EditionStore, album_revision
from ...memory.l2.experiences.curation import digest
from ...memory.period_originals import ReviewPeriod
from ...memory.personal_history import HistoryChanged, PersonalHistory
from .material import SOURCES, Materials, MaterialScope
from .materials import read_materials
from .passages import Passage, Passages, resolve

EditionIntent = Literal["status", "save", "remove"]


@dataclass(frozen=True, slots=True)
class _Receipt:
    scope: MaterialScope
    binding: str
    slots: str
    expires: float
    savable: bool


# Returning from a day or week requires a fresh read, never cached excerpts.
_RECEIPTS: OrderedDict[str, _Receipt] = OrderedDict()


def _key(history: PersonalHistory, period: ReviewPeriod) -> str:
    return digest([history.user_id, history.client_id, period.zone.key, period.start, period.end])


def _store(history: PersonalHistory, period: ReviewPeriod) -> EditionStore:
    if period.rolling or period.end > time.time():
        raise HistoryChanged
    return EditionStore(history.memory.memory_db_path, _key(history, period))


def _inputs(materials: Materials) -> Passage:
    return materials.permitted if materials.scope.share else materials.originals


def _fingerprint(scope: MaterialScope, rows: Passage, slots: str) -> str:
    return digest([sorted(scope.read), sorted(scope.share), slots, [asdict(row) for row in rows]])


def _binding(
    history: PersonalHistory, revision: tuple[Any, ...], materials: Materials, slots: str
) -> str:
    return digest(
        [
            id(history.memory),
            _key(history, materials.scope.period),
            revision,
            _fingerprint(materials.scope, _inputs(materials), slots),
        ]
    )


def receipt(
    history: PersonalHistory, revision: tuple[Any, ...], materials: Materials, groups: Passages
) -> str | None:
    """Bind a complete reading for navigation. Only a closed month permits one save."""
    period = materials.scope.period
    if not groups or materials.partial:
        return None
    numbers = {row.event_id: index for index, row in enumerate(_inputs(materials), 1)}
    slots = json.dumps([[numbers[row.event_id] for row in group] for group in groups])
    token = secrets.token_urlsafe(32)
    _RECEIPTS[token] = _Receipt(
        materials.scope,
        _binding(history, revision, materials, slots),
        slots,
        time.monotonic() + 3600,
        not period.rolling and period.end <= time.time(),
    )
    while len(_RECEIPTS) > 128:
        _RECEIPTS.popitem(last=False)
    return token


def resume(
    history: PersonalHistory,
    materials: Materials,
    token: str,
    revision: tuple[Any, ...],
) -> Passages:
    """Recheck the exact original set before resolving any temporary ordinal."""
    grant = _RECEIPTS.get(token)
    if (
        not grant
        or grant.expires <= time.monotonic()
        or grant.scope != materials.scope
        or materials.partial
        or grant.binding != _binding(history, revision, materials, grant.slots)
    ):
        raise HistoryChanged
    return resolve(
        {"passages": json.loads(grant.slots)}, _inputs(materials), materials.scope.period.zone
    )


def _describe(info: EditionInfo | None) -> dict[str, Any] | None:
    if not info:
        return None
    read, share = (
        info.read_sources.split(","),
        info.model_sources.split(",") if info.model_sources else [],
    )
    if not set(read) <= SOURCES.keys() or not set(share) <= set(read) or "git" in share:
        raise HistoryChanged
    return {"version": info.version, "read": read, "share": share}


async def edition_action(
    history: PersonalHistory,
    period: ReviewPeriod,
    intent: EditionIntent,
    *,
    token: str | None,
    previous: str | None,
) -> dict[str, Any] | None:
    """No action here permits a dispatch. A receipt cannot supply custom text or references."""
    memory = history.memory
    store = _store(history, period)
    async with memory.memory_operation_guard():
        if intent == "status":
            return _describe(await store.info())
        if intent == "remove":
            await store.remove(previous or "")
            return None
        grant = _RECEIPTS.pop(token or "", None)
        if (
            not grant
            or not grant.savable
            or grant.scope.period != period
            or grant.expires <= time.monotonic()
        ):
            raise HistoryChanged
        revision = await album_revision(memory)
        materials = await read_materials(history, grant.scope)
        if (
            materials.partial
            or grant.binding != _binding(history, revision, materials, grant.slots)
            or revision != await album_revision(memory)
        ):
            raise HistoryChanged
        rows = _inputs(materials)
        info = EditionInfo(
            secrets.token_urlsafe(32),
            ",".join(sorted(grant.scope.read)),
            ",".join(sorted(grant.scope.share)),
        )
        edition = Edition(
            info,
            _fingerprint(grant.scope, rows, grant.slots),
            grant.slots,
            frozenset(row.event_id for row in rows),
        )
        await store.replace(previous, edition, revision)
        return _describe(info)


async def reopen(
    history: PersonalHistory,
    materials: Materials,
    version: str,
    revision: tuple[Any, ...],
) -> Passages:
    """Ignore later arrivals, but refuse to reconstruct even a single lost dependency."""
    scope = materials.scope
    store = _store(history, scope.period)
    saved = await store.read(version)
    if saved.info.read_sources != ",".join(
        sorted(scope.read)
    ) or saved.info.model_sources != ",".join(sorted(scope.share)):
        raise HistoryChanged
    rows = tuple(row for row in _inputs(materials) if row.event_id in saved.inputs)
    if (
        len(rows) != len(saved.inputs)
        or not rows
        or _fingerprint(scope, rows, saved.passages) != saved.evidence_digest
    ):
        raise HistoryChanged
    try:
        groups = resolve({"passages": json.loads(saved.passages)}, rows, scope.period.zone)
    except (ValueError, TypeError) as exc:
        raise HistoryChanged from exc
    if (
        not groups
        or await store.info() != saved.info
        or revision != await album_revision(history.memory)
    ):
        raise HistoryChanged
    return groups
