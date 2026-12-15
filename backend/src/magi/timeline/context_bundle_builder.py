"""Assemble cross-layer detail bundles for timeline anchors."""

from __future__ import annotations

from typing import Any

from magi.events.source_activity_snapshot import activity_snapshot_from_metadata
from ..memory.evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ..memory.history_objects import is_page, object_ref
from ..memory.personal_history import PersonalHistory

from .. import i18n as core_i18n
from .presentation_text import AGENT_SOURCES, display_text, prompt_excerpts


class TimelineContextBundleBuilder:
    """Build readable evidence for one timeline anchor."""

    def __init__(
        self,
        *,
        l1_store: Any,
        l2_store: Any | None = None,
        l3_store: Any | None = None,
        l4_store: Any | None = None,
    ) -> None:
        self._l1 = l1_store
        self._l2 = l2_store
        self._l3 = l3_store
        self._l4 = l4_store

    async def build(
        self, *, anchor: dict[str, Any], history: PersonalHistory | None = None,
    ) -> dict[str, Any]:
        episode_id = anchor.get("episode_id")
        event_ids = list(dict.fromkeys(
            str(eid) for eid in (anchor.get("source_event_ids") or anchor.get("representative_event_ids") or [])
            if eid
        ))
        if episode_id and self._l2 is not None:
            if history:
                members = await self._l2.episodes.event_ids_by_episode([episode_id])
                event_ids = members.get(episode_id, [])
            else:
                rows = await self._l2.list_episode_events(episode_id=episode_id)
                event_ids = [str(row["event_id"]) for row in rows if row.get("event_id")]

        if history:
            originals = await history.originals(event_ids, include_archived=True) if event_ids else []
            events = {row["event_id"]: row for row in originals}
            if episode_id and (not events or len(events) != len(event_ids)):
                events.clear()
            event_ids = [key for key in event_ids if key in events]
            l1_events = [self._to_event_preview(events[key]) for key in event_ids]
            if "source_event_ids" in anchor:
                anchor = {**anchor, "source_event_ids": event_ids}
        else:
            l1_events = await self._fetch_visible_event_previews(event_ids)
            event_ids = [event["event_id"] for event in l1_events]
        await self._enrich_prompts(l1_events)
        selected = set(event_ids)

        l2_state_evidence: list[dict[str, Any]] = []
        if self._l2 is not None and selected:
            if not episode_id and hasattr(self._l2, "list_tom_assertions"):
                assertions = await self._l2.list_tom_assertions(limit=200)
                l2_state_evidence.extend(
                    assertion
                    for assertion in assertions
                    if set(assertion.get("evidence_events") or []) & selected
                )
            l2_state_evidence.extend(await self._find_edges(event_ids[:20] if episode_id else event_ids))

        l3_reflections: list[dict[str, Any]] = []
        if selected and self._l3 is not None and hasattr(self._l3, "list_summaries"):
            summaries = await self._l3.list_summaries(limit=50)
            l3_reflections = [
                summary for summary in summaries if set(summary.get("source_event_ids") or []) & selected
            ]
        if history:
            l2_state_evidence = await history.derivatives(l2_state_evidence, field="evidence_events")
            l3_reflections = await history.derivatives(l3_reflections)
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

    async def _fetch_visible_event_previews(self, event_ids: list[str]) -> list[dict[str, Any]]:
        if self._l1 is None or not event_ids:
            return []
        if hasattr(self._l1, "fetch_events"):
            events = await self._l1.fetch_events(
                event_ids,
                l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
            )
            if isinstance(events, list):
                return [self._to_event_preview(event) for event in events if isinstance(event, dict)]
        previews: list[dict[str, Any]] = []
        for event_id in event_ids:
            event = await self._l1.get_user_visible_event(str(event_id))
            if event is not None:
                previews.append(self._to_event_preview(event))
        return previews

    async def _find_edges(self, event_ids: list[str]) -> list[dict[str, Any]]:
        if self._l2 is None or not event_ids:
            return []
        if hasattr(self._l2, "find_edges_by_event_ids"):
            edges = await self._l2.find_edges_by_event_ids(event_ids)
            if isinstance(edges, list):
                return [self._with_evidence_events_alias(edge) for edge in edges]
        if hasattr(self._l2, "find_edges_by_event_id"):
            collected: list[dict[str, Any]] = []
            seen: set[str] = set()
            for event_id in event_ids:
                for edge in await self._l2.find_edges_by_event_id(str(event_id)):
                    tid = str(edge.get("triple_id") or "")
                    if tid and tid in seen:
                        continue
                    if tid:
                        seen.add(tid)
                    collected.append(self._with_evidence_events_alias(edge))
            return collected
        return []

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
        if not ids or not hasattr(self._l1, "get_pinned_payloads"):
            return
        payloads = await self._l1.get_pinned_payloads(ids)
        for event in events:
            if event["event_id"] in payloads:
                prompts = prompt_excerpts(payloads[event["event_id"]])
                event["user_prompts"] = prompts
                if prompts:
                    event["summary"] = prompts[0].splitlines()[0][:280]

    @staticmethod
    def _with_evidence_events_alias(edge: dict[str, Any]) -> dict[str, Any]:
        if "evidence_events" in edge:
            return edge
        evidence_event_ids = edge.get("evidence_event_ids")
        if not isinstance(evidence_event_ids, list):
            return edge
        return {**edge, "evidence_events": list(evidence_event_ids)}

    @staticmethod
    def _event_metadata(event: dict[str, Any]) -> dict[str, Any]:
        metadata = event.get("metadata")
        if isinstance(metadata, dict):
            return metadata
        metadata_json = event.get("metadata_json")
        if isinstance(metadata_json, dict):
            return metadata_json
        return {}
