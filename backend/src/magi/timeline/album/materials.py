"""Collect a deliberate review without routing it through the passive album shortlist."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from functools import partial as bind
import time

from ...memory.history_governance import governance_revision
from ...memory.l2.experiences.curation import digest
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.manual_entries.evidence import current_reading_projections
from ...memory.period_originals import read_source_period
from ...memory.personal_history import Event, HistoryChanged, PersonalHistory
from ...memory.privacy_filter import requires_local_device, should_exclude_event_from_llm
from ..period_moments import personal_record
from .material import SOURCES, Coverage, Family, Materials, MaterialScope, Original
from .material_facts import material_fact

_SOURCE_PAGES = 48


def _revision(event: Event) -> str:
    """Bind the full original and source version, even when its short label did not change."""
    return digest(
        [
            event.get(key)
            for key in (
                "event_id",
                "source",
                "source_item_id",
                "timestamp",
                "author_type",
                "content",
                "pinned_payload",
                "metadata_json",
                "session_id",
                "turn_id",
            )
        ]
    )


async def read_materials(history: PersonalHistory, scope: MaterialScope) -> Materials:
    """Project a bounded, ordered set under the caller's memory operation guard."""
    memory = history.memory
    period = scope.period
    now = time.time()
    if not period.current(now):
        raise HistoryChanged
    revision = await governance_revision(memory)
    originals: dict[str, Original] = {}
    manual: dict[str, str] = {}
    missing: set[str] = set()
    partial: set[Family] = set()

    def add(row: Event, family: Family) -> None:
        meta = row.get("metadata_json")
        if not isinstance(meta, dict) or not personal_record(row):
            return
        key = row["event_id"]
        if family == "music":
            snapshot = meta.get("activity_snapshot")
            provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
            if isinstance(provenance, dict) and provenance.get("metadata_status") == "missing":
                missing.add(key)
                return
        fact = material_fact(row, family, period.zone, history.user_id)
        if not fact:
            return
        allowed = (
            family in scope.share
            and family != "git"
            and not requires_local_device(meta)
            and not should_exclude_event_from_llm(row, is_local_provider=False)
        )
        if row["source"] == "manual_entry":
            manual[key] = row.get("source_item_id") or ""
            allowed &= not (meta.get("manual_entry") or {}).get("exclude_from_llm")
        originals[key] = Original(
            family, row["source"], key, row["timestamp"], _revision(row), fact, allowed
        )

    for family in sorted(scope.read):
        for source in SOURCES[family]:
            result = await read_source_period(
                history,
                period,
                cutoff=now,
                source=source,
                pages=_SOURCE_PAGES,
                consume=bind(add, family=family),
            )
            if result.partial:
                partial.add(family)

    store = OrganizationStore(memory.memory_db_path, history.user_id)
    omitted = await store.omitted_previews([*originals, *missing])
    current = await current_reading_projections(memory.memory_db_path, list(manual.values()))
    for key, note in manual.items():
        live = current.get(note)
        if not live or live[0] != key:
            omitted.add(key)
        elif not live[1]:
            originals[key] = replace(originals[key], model_allowed=False)
    if revision != await governance_revision(memory) or not period.current(time.time()):
        raise HistoryChanged
    items = tuple(
        sorted(
            (item for key, item in originals.items() if key not in omitted),
            key=lambda item: (item.timestamp, item.event_id),
        )
    )
    readable = Counter(item.family for item in items)
    shareable = Counter(item.family for item in items if item.model_allowed)
    coverage = tuple(
        Coverage(
            family,
            readable[family],
            shareable[family],
            len(missing - omitted) if family == "music" else 0,
            family in partial,
        )
        for family in sorted(scope.read)
    )
    return Materials(scope, items, coverage)
