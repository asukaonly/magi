"""Resolve the exact originals that support each generated diary."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ...identity import CANONICAL_LOCAL_USER
from ...memory.manual_entries.evidence import current_model_projections
from ...memory.model_egress import MemoryModelEgress
from ...memory.personal_history import PersonalHistory
from .event_excerpts import select_excerpts

if TYPE_CHECKING:
    from ...memory.unified_store import UnifiedMemoryStore


@dataclass(slots=True)
class DiaryEvidence:
    episodes: list[dict] = field(default_factory=list)
    excerpts: dict[str, list[str]] = field(default_factory=dict)
    sources: dict[str, list[str]] = field(default_factory=dict)
    manual_projections: dict[str, str] = field(default_factory=dict)

    @property
    def event_ids(self) -> list[str]:
        return list(dict.fromkeys(ref for refs in self.sources.values() for ref in refs))


async def read_diary_evidence(
    memory: UnifiedMemoryStore, *, start: float, end: float, policy: MemoryModelEgress,
) -> DiaryEvidence:
    """Use episode membership for attribution and the period only for clipping."""
    evidence = DiaryEvidence()
    if memory.l1 is None or memory.l2 is None:
        return evidence
    episodes = await memory.l2.list_episodes(
        statuses=["active", "candidate"], time_start=start, time_end=end, limit=200,
    )
    episodes = [ep for ep in episodes if policy.allows(ep)]
    if not episodes:
        return evidence
    members = await memory.l2.episodes.event_ids_by_episode(
        [ep["episode_id"] for ep in episodes], include_excluded=False,
    )
    ids = list(dict.fromkeys(ref for refs in members.values() for ref in refs))
    if not ids:
        return evidence
    history = PersonalHistory(memory, user_id=CANONICAL_LOCAL_USER, client_id="local-owner")
    originals = await history.originals(ids)
    notes = await current_model_projections(
        memory.memory_db_path,
        [row["source_item_id"] for row in originals if row["source"] == "manual_entry" and row["source_item_id"]],
    )
    by_id = {}
    for row in originals:
        if row["correction_status"] != "uncorrected" or not row["cognition_eligible"]:
            continue
        if not start <= row["timestamp"] < end:
            continue
        if row["source"] == "manual_entry" and notes.get(row["source_item_id"]) != row["event_id"]:
            continue
        # Metadata and content beyond the excerpt budget can both exclude a record.
        clean = policy.prepare_record(row)
        if clean is not None:
            # Only the short episode tag goes on the wire. Keep canonical storage identities.
            key = row["event_id"]
            by_id[key] = {
                "event_id": key, "source": clean["source"], "timestamp": clean["timestamp"], "content": clean["content"],
            }
    for episode in episodes:
        key = episode["episode_id"]
        rows = [by_id[ref] for ref in members.get(key, ()) if ref in by_id]
        rows.sort(key=lambda row: (row["timestamp"], row["event_id"]))
        selected = select_excerpts(rows)
        if not selected:
            continue
        # Durations and cached labels can describe evidence outside this selection.
        evidence.episodes.append({
            "episode_id": key, "time_start": selected[0].timestamp, "time_end": selected[-1].timestamp,
        })
        evidence.excerpts[key] = [item.text for item in selected]
        evidence.sources[key] = [item.event_id for item in selected]
    evidence.episodes.sort(key=lambda ep: (ep["time_start"], ep["episode_id"]))
    selected_ids = set(evidence.event_ids)
    evidence.manual_projections = {key: ref for key, ref in notes.items() if ref in selected_ids}
    return evidence
