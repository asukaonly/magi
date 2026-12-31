"""Assemble cross-layer detail bundles for timeline anchors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi.events.source_activity_snapshot import activity_snapshot_from_metadata
from ..memory.history_objects import is_page, object_ref
from ..memory.personal_history import PersonalHistory

from .. import i18n as core_i18n
from .presentation_text import AGENT_SOURCES, display_text, prompt_excerpts

if TYPE_CHECKING:
    from ..memory.l1.event_store import L1EventStore
    from ..memory.l2.store import L2CognitionStore
    from ..memory.l3.summary_store import L3SummaryStore


class TimelineContextBundleBuilder:
    """Build readable evidence for one timeline anchor."""

    def __init__(self, history: PersonalHistory) -> None:
        self._history = history
        self._l1: L1EventStore | None = history.memory.l1
        self._l2: L2CognitionStore | None = history.memory.l2
        self._l3: L3SummaryStore | None = history.memory.l3

    async def build(self, *, anchor: dict[str, Any]) -> dict[str, Any]:
        episode_id = anchor.get("episode_id")
        event_ids = list(dict.fromkeys(
            str(eid) for eid in (anchor.get("source_event_ids") or anchor.get("representative_event_ids") or [])
            if eid
        ))
        if episode_id and self._l2 is not None:
            members = await self._l2.episodes.event_ids_by_episode([episode_id])
            event_ids = members.get(episode_id, [])

        originals = await self._history.originals(event_ids, include_archived=True) if event_ids and self._l1 is not None else []
        events = {row["event_id"]: row for row in originals}
        if episode_id and len(events) != len(event_ids):
            events.clear()
        event_ids = [key for key in event_ids if key in events]
        l1_events = [self._to_event_preview(events[key]) for key in event_ids]
        await self._enrich_prompts(l1_events)
        if "source_event_ids" in anchor:
            anchor = {**anchor, "source_event_ids": event_ids}
        if anchor.get("anchor_type") == "event" and l1_events:
            preview = l1_events[0]
            anchor = {**anchor, "title": preview["title"], "summary": preview["summary"]}
        selected = set(event_ids)

        l2_state_evidence: list[dict[str, Any]] = []
        if self._l2 is not None and selected:
            if not episode_id:
                assertions = await self._l2.list_tom_assertions(limit=200)
                l2_state_evidence.extend(
                    assertion
                    for assertion in assertions
                    if set(assertion.get("evidence_events") or []) & selected
                )
            edges = await self._l2.find_edges_by_event_ids(event_ids)
            l2_state_evidence.extend({**edge, "evidence_events": edge["evidence_event_ids"]} for edge in edges)

        l3_reflections: list[dict[str, Any]] = []
        if selected and self._l3 is not None:
            summaries = await self._l3.list_summaries(limit=50)
            l3_reflections = [
                summary for summary in summaries if set(summary.get("source_event_ids") or []) & selected
            ]
        l2_state_evidence = await self._history.derivatives(l2_state_evidence, field="evidence_events")
        l3_reflections = await self._history.derivatives(l3_reflections)
        episode = {
            "episode_id": episode_id, "user_label": anchor.get("user_label"), "user_note": anchor.get("user_note"),
        } if episode_id else {}

        return {
            **episode,
            "anchor": anchor,
            "l1_events": l1_events,
            "l2_state_evidence": l2_state_evidence,
            "l3_reflections": l3_reflections,
            "l4_related_procedures": [],
            "chat_excerpts": [
                {
                    "event_id": event["event_id"],
                    "content": event["summary"],
                }
                for event in l1_events
                if event.get("source_type") == "chat"
            ],
            "runtime_trace": [],
        }

    def _to_event_preview(self, event: dict[str, Any]) -> dict[str, Any]:
        metadata = self._event_metadata(event)
        activity_snapshot = activity_snapshot_from_metadata(metadata)
        source = str(activity_snapshot.get("source_type") or event.get("source") or "memory")
        snapshot = {**event, "metadata_json": metadata}
        page = is_page(snapshot)
        identity = object_ref(snapshot) if page else None
        content_blocks = activity_snapshot.get("content_blocks") or []
        url = next((block.get("value") for block in content_blocks
                    if isinstance(block, dict) and page
                    and isinstance(block.get("value"), str)
                    and block["value"].startswith(("https://", "http://"))), None)
        provenance = activity_snapshot.get("provenance") or {}
        visits = provenance.get("merged_visit_count") if isinstance(provenance, dict) and page else None
        visit_count = visits if isinstance(visits, int) and not isinstance(visits, bool) and visits > 0 else None
        return {
            "event_id": str(event.get("event_id")),
            "archived": bool(event.get("archived")),
            "timestamp": float(event.get("timestamp") or 0.0),
            "title": display_text(
                activity_snapshot.get("title")
                or event.get("event_type")
                or event.get("event_id")
                or core_i18n.t("timeline.raw_event.title", fallback="Event"),
                source,
            ),
            "summary": display_text(activity_snapshot.get("summary") or event.get("content"), source),
            "url": url,
            "page_key": identity[1] if identity and identity[0] == "url" else None,
            "visit_count": visit_count,
            "user_prompts": [],
            "source_type": str(
                activity_snapshot.get("source_type") or event.get("source") or "memory"
            ),
            "source_item_id": str(
                activity_snapshot.get("source_item_id")
                or event.get("source_item_id")
                or event.get("idempotency_key")
                or ""
            ),
        }

    async def _enrich_prompts(self, events: list[dict[str, Any]]) -> None:
        """Only fetch pinned text after the event passed user-visibility checks."""
        ids = [event["event_id"] for event in events if event["source_type"] in AGENT_SOURCES]
        if not ids or self._l1 is None:
            return
        payloads = await self._l1.get_pinned_payloads(ids)
        for event in events:
            if event["event_id"] in payloads:
                prompts = prompt_excerpts(payloads[event["event_id"]])
                event["user_prompts"] = prompts
                if prompts:
                    event["summary"] = prompts[0].splitlines()[0][:280]

    @staticmethod
    def _event_metadata(event: dict[str, Any]) -> dict[str, Any]:
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            return metadata
        metadata_json = event.get("metadata_json")
        if isinstance(metadata_json, dict):
            return metadata_json
        return {}
