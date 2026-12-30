"""Build a month from governed expression reads and bounded activity samples."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from ...memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ...memory.history_governance import governance_revision
from ...memory.l1.overview_contracts import EventOverview, EventOverviewQuery
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.l2.experiences.period import period_experiences
from ...memory.manual_entries.evidence import current_model_projections
from ...memory.personal_history import Event, HistoryChanged, PersonalHistory
from ..passive import WEB_SOURCES, is_browser
from ..period_moments import personal_record
from ..period_review import calendar_boundaries
from ..period_samples import period_samples
from .activity import activity_groups
from .observations import MUSIC_SOURCES, music_source
from .selection import EXPRESSION_SOURCES, Pick, candidate

# Independent budgets. Every source has room even on a month with dense browser traffic.
_SOURCE_PAGES = 12
_EXPERIENCES = 24
_MEMBERS = 600


@dataclass(frozen=True, slots=True)
class Month:
    start: float
    end: float
    zone: ZoneInfo

    @classmethod
    def at(cls, day: date, zone: ZoneInfo) -> Month:
        start = datetime(day.year, day.month, 1, tzinfo=zone)
        end = datetime(day.year + (day.month == 12), day.month % 12 + 1, 1, tzinfo=zone)
        return cls(start.timestamp(), end.timestamp(), zone)


@dataclass(frozen=True, slots=True)
class Pool:
    items: list[Pick]
    partial: bool
    sampled: frozenset[str]

    def coverage(self, references: set[str]) -> dict[str, int]:
        """Report counts only. Never expose text, identities, or marks to an evaluator."""
        ids = {key for item in self.items for key in item.evidence}
        return {
            "candidates": len(self.items),
            "sampled_matches": len(self.sampled & references),
            "candidate_matches": len(ids & references),
            "references": len(references),
        }


async def samples(history: PersonalHistory, month: Month, cutoff: float) -> EventOverview:
    spec = EventOverviewQuery(
        boundaries=tuple(calendar_boundaries(month.start, month.end, str(month.zone))),
        retrieval_scopes=tuple(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
    )
    return await period_samples(
        history.memory.l1, history, spec, cutoff=cutoff, timezone=str(month.zone)
    )


async def _members(
    history: PersonalHistory, start: float, end: float
) -> tuple[dict[str, str], bool]:
    members: dict[str, str] = {}
    count = 0
    async for group in period_experiences(history, start=start, end=end, accept=personal_record):
        count += 1
        if count > _EXPERIENCES:
            return members, True
        for item in group.matching_evidence:
            if len(members) >= _MEMBERS:
                return members, True
            members.setdefault(item["event_id"], group.item["experience_id"])
    return members, False


async def build_pool(
    history: PersonalHistory,
    month: Month,
    *,
    now: float,
    include_chat: bool = False,
    include_web: bool = False,
    compare_history: bool = False,
    saved: frozenset[str] = frozenset(),
) -> Pool:
    """Keep counts separate from selection. Never trust a preview as evidence."""
    cutoff = min(month.end, now)
    if cutoff <= month.start:
        return Pool([], False, frozenset())
    revision = await governance_revision(history.memory)
    path = getattr(getattr(history.memory, "l2", None), "db_path", None)
    if not path:
        return Pool([], True, frozenset())
    store = OrganizationStore(path, history.user_id)
    facts = await samples(history, month, cutoff)
    sampled = {row.event_id for row in facts.previews}
    members, partial = await _members(history, month.start, cutoff)
    partial |= facts.partial
    ids = set(members) | set(saved) | sampled
    items: dict[str, Pick] = {}
    notes: dict[str, str] = {}
    sources = {
        row.source
        for row in facts.counts
        if row.source in MUSIC_SOURCES or (include_web and row.source in WEB_SOURCES)
    }

    def add(row: Event) -> None:
        key = row["event_id"]
        if not month.start <= row["timestamp"] < cutoff:
            return
        if music_source(row) or (include_web and is_browser(row)):
            sources.add(row["source"])
            return
        item = candidate(
            row,
            owner=history.user_id,
            zone=month.zone,
            include_chat=include_chat,
            saved=key in saved,
            experience_id=members.get(key),
        )
        if item:
            items[key] = item
            if row["source"] == "manual_entry":
                notes[key] = row.get("source_item_id") or ""

    if ids:
        for row in await history.originals(sorted(ids), include_archived=True):
            add(row)
    # Each cursor belongs to one owner, client, source, time range and watermark.
    for source in EXPRESSION_SOURCES:
        if not include_chat and source in {"chat", "history_import"}:
            continue
        cursor = None
        for _ in range(_SOURCE_PAGES):
            rows, cursor, incomplete = await history.page(
                start=month.start,
                end=cutoff,
                source_type=source,
                limit=100,
                cursor=cursor,
                include_archived=True,
            )
            partial |= incomplete
            for row in rows:
                add(row)
            if not cursor:
                break
        partial |= bool(cursor)
    groups, incomplete = await activity_groups(
        history,
        store,
        sources,
        month.zone,
        month.start,
        cutoff,
        web=include_web,
        compare_history=compare_history,
    )
    partial |= incomplete
    items.update((item.event_id, item) for item in groups)
    omitted = await store.omitted_previews(sorted(items))
    current = await current_model_projections(history.memory.memory_db_path, list(notes.values()))
    for key, note in notes.items():
        if current.get(note) != key:
            items[key] = replace(items[key], model_allowed=False)
    if revision != await governance_revision(history.memory):
        raise HistoryChanged
    return Pool(
        sorted(
            (item for key, item in items.items() if key not in omitted),
            key=lambda x: (x.timestamp, x.event_id),
        ),
        partial,
        frozenset(sampled),
    )
