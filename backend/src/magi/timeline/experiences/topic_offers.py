"""Bounded, reversible topic discoveries across different original records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from itertools import combinations
from math import ceil
from typing import Any
from urllib.parse import urlsplit

from ...events.source_activity_snapshot import activity_snapshot_from_metadata
from ...memory.application_errors import MemoryApplicationError
from ...memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ...memory.history_governance import governance_revision
from ...memory.history_objects import BROWSERS
from ...memory.history_signals import content_terms, related_pairs
from ...memory.l1.overview_contracts import EventOverviewQuery
from ...memory.l2.experiences.authority import evidence
from ...memory.l2.experiences.curation import digest, require_version
from ...memory.l2.experiences.curation_reader import ExperienceReader, version
from ...memory.l2.experiences.organization import OrganizationStore
from ...memory.personal_history import PersonalHistory
from ..period_moments import personal_record
from ..period_text import moment_title, preview_text


Row = dict[str, Any]
POLICY = "topic-v1/"
_MAX_SAMPLE = 240
_MAX_ANCHORS = 16
_MAX_OFFER = 4
_MIN_CONFIDENCE = 0.78


@dataclass(frozen=True)
class TopicOffer:
    """Keep the exact edges used for confirmation separate from public card fields."""
    card: Row
    pairs: tuple[tuple[str, str], ...]


async def _sample(history: PersonalHistory, start: float | None, cutoff: float) -> list[Row]:
    """Distribute local calendar samples across the interval, including quiet days."""
    if start is not None and start >= cutoff:
        return []
    if start is None or history.client_id != "local-owner" or cutoff - start > 32 * 86400:
        rows: list[Row] = []
        cursor = None
        while len(rows) < _MAX_SAMPLE:
            page, cursor, _ = await history.page(
                start=start, end=cutoff, limit=min(100, _MAX_SAMPLE - len(rows)), cursor=cursor
            )
            rows.extend(page)
            if not page or not cursor:
                break
        return rows
    # Reuse the provider's per-source interleaving. The preview itself is never evidence.
    # At most 96 buckets (three provider reads). Shorter weeks get finer windows.
    step = max(3600, ceil((cutoff - start) / (96 * 3600)) * 3600)
    boundaries = [start]
    while boundaries[-1] + step < cutoff:
        boundaries.append(boundaries[-1] + step)
    boundaries.append(cutoff)
    keys: list[str] = []
    for offset in range(0, len(boundaries) - 1, 32):
        overview = await history.memory.l1.read_event_overview(
            EventOverviewQuery(
                boundaries=tuple(boundaries[offset : offset + 33]),
                retrieval_scopes=tuple(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            )
        )
        keys.extend(row.event_id for row in overview.previews)
    return await history.originals(keys)


def _label(row: Row) -> str:
    if row["source"] in BROWSERS:
        provenance = activity_snapshot_from_metadata(row.get("metadata_json") or {}).get(
            "provenance"
        )
        url = provenance.get("canonical_url") if isinstance(provenance, dict) else None
        if isinstance(url, str):
            try:
                page = urlsplit(url)
            except ValueError:
                return ""
            # Home and language landing pages frequently share only a site's branding.
            if not page.query and len(page.path.strip("/")) <= 2:
                return ""
    return moment_title(evidence(row)["content_preview"], row["source"])


def _qualifies(reasons: tuple[str, ...], score: float) -> bool:
    """Require corroboration beyond a semantic neighbor or a shared application."""
    signals = set(reasons)
    return (
        "object" not in signals
        and score >= _MIN_CONFIDENCE
        and len(signals.intersection({"semantic", "entity", "terms"})) >= 2
    )


async def _choose(
    history: PersonalHistory, candidates: dict[str, Row], anchors: dict[str, Row]
) -> tuple[list[Row], list[Row]]:
    """Every pair in a topic, or each update and a saved anchor, must qualify directly."""
    rows = {**candidates, **anchors}
    # Stable tie order keeps verification identical when the original sample was newest-first.
    ordered = sorted(rows.values(), key=lambda row: (row["timestamp"], row["event_id"]))
    pairs = await related_pairs(history, ordered)
    labels = {key: _label(row).casefold() for key, row in rows.items()}
    browser_terms = {
        key: content_terms(row) for key, row in rows.items() if row["source"] in BROWSERS
    }
    edges: dict[str, set[str]] = {}
    offers: dict[str, Row] = {}
    links: dict[str, Row] = {}
    for left, right, reasons, score in pairs:
        if not _qualifies(reasons, score):
            continue
        if left not in rows or right not in rows or left == right:
            continue
        first, last = sorted((rows[left], rows[right]), key=lambda e: e["timestamp"])
        elapsed = last["timestamp"] - first["timestamp"]
        if elapsed < 2 * 3600 or elapsed > 90 * 86400:
            continue
        if (
            datetime.fromtimestamp(first["timestamp"]).date()
            == datetime.fromtimestamp(last["timestamp"]).date()
        ):
            continue
        if labels[left] == labels[right]:
            continue
        if left in browser_terms and right in browser_terms:
            a, b = browser_terms[left], browser_terms[right]
            common = a & b
            # Shared site entities and repeated page templates are weak passive evidence.
            if a == b or (
                len(common) < 2 and not any(len(w) >= 4 and not w.isascii() for w in common)
            ):
                continue
        if anchors:
            if first["event_id"] in anchors and last["event_id"] in candidates:
                offers[last["event_id"]] = last
                links.setdefault(last["event_id"], first)
                if len(offers) == _MAX_OFFER:
                    break
        else:
            edges.setdefault(left, set()).add(right)
            edges.setdefault(right, set()).add(left)
    if edges:
        # Grow only a fully-connected set. A-B plus B-C must not imply A-C.
        selected: list[str] = []
        for key, adjacent in edges.items():
            if adjacent.issuperset(selected):
                selected.append(key)
                if len(selected) == _MAX_OFFER:
                    break
        offers = {key: rows[key] for key in selected}
    return list(offers.values()), list(links.values())


async def topic_offer(
    history: PersonalHistory,
    store: OrganizationStore,
    *,
    start: float | None,
    cutoff: float,
    calendar: bool,
    target: str | None,
    skip: set[str],
    offered: list[Row] | None = None,
) -> TopicOffer | None:
    """Review related records or suggest updates to the explicitly opened experience."""
    revision = await governance_revision(history.memory)
    story: Row | None = None
    anchors: dict[str, Row] = {}
    if target:
        try:
            story = await ExperienceReader(history).detail(target)
        except MemoryApplicationError:
            return None
        if story["progress"] != "ongoing" or story["title_correction_status"] != "uncorrected":
            return None
        keys = story["source_event_ids"][-_MAX_ANCHORS:]
        blocked = await store.omitted_previews(keys, calendar=calendar)
        anchors = {
            row["event_id"]: row
            for row in await history.originals(keys)
            if row["event_id"] not in blocked
            and personal_record(row)
            and _label(row)
            and row["timestamp"] < cutoff
        }
        if not anchors:
            return None

    sample = offered if offered is not None else await _sample(history, start, cutoff)
    blocked = skip | await store.omitted_previews(
        [row["event_id"] for row in sample], unsaved_only=True, calendar=calendar
    )
    candidates = {
        row["event_id"]: row
        for row in sample
        if row["event_id"] not in blocked
        and personal_record(row)
        and (start is None or row["timestamp"] >= start)
        and row["timestamp"] < cutoff
        and (story is None or row["timestamp"] > story["time_end"])
        and _label(row)
    }
    if len(candidates) + len(anchors) < 2 or not candidates:
        return None
    selected, linked = await _choose(history, candidates, anchors)
    if not selected:
        return None
    connections = zip(selected, linked, strict=True) if target else combinations(selected, 2)
    pairs = tuple((a["event_id"], b["event_id"]) for a, b in connections)
    unrelated = await store.unrelated_pairs([key for pair in pairs for key in pair])
    if any((a, b) in unrelated or (b, a) in unrelated for a, b in pairs):
        return None
    selected.sort(key=lambda e: (e["timestamp"], e["event_id"]))
    selected_ids = [row["event_id"] for row in selected]
    # Curation decisions have their own revisions. Recheck after the asynchronous ranking pass.
    if not (await store.state())["enabled"] or await store.omitted_previews(
        selected_ids, unsaved_only=True, calendar=calendar
    ):
        return None
    if story and target:
        try:
            if version(await store.read(target)) != story["version"]:
                return None
        except MemoryApplicationError:
            return None
        if await store.omitted_previews([row["event_id"] for row in linked], calendar=calendar):
            return None
    identity = digest([POLICY, history.user_id, target, selected_ids])
    fingerprint = digest(
        [
            identity,
            story["version"] if story else None,
            [
                (row["event_id"], row["timestamp"], row["source"], row["content"], _label(row))
                for row in [*selected, *linked]
            ],
        ]
    )
    require_version(revision, await governance_revision(history.memory))
    card = {
        "suggestion_id": identity,
        "input_fingerprint": POLICY + fingerprint,
        "event_ids": selected_ids,
        "reason": "related_update" if target else "topic",
        "target_experience_id": target,
        "target_experience_title": preview_text(story["display_title"]) if story else None,
        "time_start": selected[0]["timestamp"],
        "time_end": selected[-1]["timestamp"],
        "title": _label(selected[-1]),
        "evidence": [evidence(row) for row in selected],
    }
    return TopicOffer(card, pairs)
