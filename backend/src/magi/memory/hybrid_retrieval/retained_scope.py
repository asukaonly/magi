"""Task-local ownership checks for explicitly scoped retrieval, kept off query DTOs."""
from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any

from magi_plugin_sdk.storage_models.source_facets import extract_source_facets

from ...core.record_selection import RecordSelection
from .intent_time import parse_raw_time_range
from .models import RetrievalPayload, RetrievalQuery


def within_selection(request: RetrievalQuery, selection: RecordSelection) -> RetrievalQuery | None:
    """Intersect caller filters before ranking. The original-level guard remains authoritative."""
    if selection.start is None and selection.end is None:
        return request
    bound = parse_raw_time_range(request.time_range) if request.time_range else None
    if request.time_range and bound is None:
        raise ValueError("Invalid time range")
    start, end = bound.start if bound else None, bound.event_end if bound else None
    if selection.start is not None:
        start = selection.start if start is None else max(start, selection.start)
    if selection.end is not None:
        last = math.nextafter(float(selection.end), -math.inf)
        end = last if end is None else min(end, last)
    if start is not None and end is not None and start > end:
        return None
    if bound and bound.as_of is not None:
        # Retain point-in-time semantics. A snapshot outside the user's
        # interval cannot be silently shifted to another instant.
        return request if end == bound.as_of else None
    interval = {"start": start, "end": end}
    return replace(request, time_range={key: value for key, value in interval.items() if value is not None})


@dataclass(frozen=True)
class RetainedSourceScope:
    """Host-owned predicate for exact source selection, independent of the planner."""

    key: tuple[str, ...]
    allows: Callable[[dict[str, Any]], bool] = field(repr=False)
    verify_derivatives: bool = False

    async def restrict_verified(
        self, payload: RetrievalPayload, *, memory: Any, request: RetrievalQuery,
    ) -> RetrievalPayload:
        """Resolve all derivative dependencies independently of the current result page."""
        from ..evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
        from ..recall_events import govern_summary_evidence

        fields = ("l2_assertions", "l2_relationships", "l2_episodes", "l3_reflections", "l4_procedures")
        candidates = [item for name in fields for item in getattr(payload, name)]
        with bind_retained_scope(self):
            from ..experience_evidence import authorize_experiences

            experiences = await authorize_experiences(memory, payload, request, expand=False) if payload.l2_experiences else []
            verified = await govern_summary_evidence(memory, candidates, request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
        allowed = {ref for item in verified for ref in item["source_event_ids"]}
        restricted = self.restrict(payload, verified=allowed)
        restricted.l2_experiences = experiences
        return restricted

    def restrict(self, payload: RetrievalPayload, *, verified: set[str] | None = None) -> RetrievalPayload:
        """Release only originals in scope and derivatives with fully covered lineage."""
        events = [event for event in payload.l1_events if self.allows(event)]
        allowed = verified if verified is not None else {str(event["event_id"]) for event in events if event.get("event_id")}
        result = RetrievalPayload(
            l1_events=events, resolved_mode=payload.resolved_mode, dialogue=payload.dialogue, trace=dict(payload.trace),
        )
        for name in ("l2_assertions", "l2_relationships", "l2_episodes", "l2_experiences", "l3_reflections", "l4_procedures"):
            accepted = []
            for item in getattr(payload, name):
                lineage = item.get("source_event_ids") or []
                if lineage and set(lineage) <= allowed:
                    accepted.append(item)
            setattr(result, name, accepted)
        if payload.dialogue == "reply":
            anchors = {row["event_id"] for row in events}
            result.l1_evidence_bundles = [
                bundle for bundle in payload.l1_evidence_bundles
                if bundle.get("hit_event_ids") and anchors.issuperset(bundle["hit_event_ids"])
                and not bundle.get("events") and len(bundle.get("answer_events", [])) == 1
                and bundle["answer_events"][0].get("chat_relation") == "same_turn_reply"
                and self.allows(bundle["answer_events"][0])
            ]
        if len(events) != len(payload.l1_events):
            # A changed connection or a further restriction invalidates earlier judgments.
            for name in ("fact_verification", "grounding_filter"):
                result.trace.pop(name, None)
        result.trace["source_scope_applied"] = True
        return result


_current: ContextVar[RetainedSourceScope | None] = ContextVar("retained_source_scope", default=None)


def current_retained_scope() -> RetainedSourceScope | None:
    """Return the scope inherited by this query's parallel search tasks."""
    return _current.get()


@contextmanager
def bind_retained_scope(scope: RetainedSourceScope | None) -> Iterator[None]:
    """Keep host callbacks and connection identifiers outside serializable requests."""
    token = _current.set(scope)
    try:
        yield
    finally:
        _current.reset(token)


_dependencies: ContextVar[list[dict[str, Any]] | None] = ContextVar("structured_dependencies", default=None)


@contextmanager
def capture_structured_dependencies() -> Iterator[list[dict[str, Any]]]:
    """Keep aggregate lineage local to one request, outside serialized evidence."""
    dependencies: list[dict[str, Any]] = []
    token = _dependencies.set(dependencies)
    try:
        yield dependencies
    finally:
        _dependencies.reset(token)


_DOMAIN_FIELDS = frozenset({
    "browser.domain", "browser.visit_count",
    "music.track", "music.track_alias", "music.artist", "music.album", "music.play_count",
    "photo.primary_location", "photo.location_name", "photo.location_alias", "photo.count",
})


def retained_facet_domains(event: dict[str, Any]) -> frozenset[str]:
    """Return only validated observation domains, independent of localized labels."""
    # Only the in-memory dependency projection below can supply a frozenset.
    # A persisted event or a source-provided JSON field cannot supply it.
    cached = event.get("_facet_domains")
    if isinstance(cached, frozenset):
        return cached
    return frozenset(
        facet.facet_name.partition(".")[0]
        for facet in extract_source_facets(event)
        if facet.facet_name in _DOMAIN_FIELDS
    )


def record_structured_dependencies(events: list[dict[str, Any]]) -> None:
    """Remember ownership for every counted event, even those omitted from the item list."""
    from ..privacy_filter import parse_event_metadata

    dependencies = _dependencies.get()
    if dependencies is None:
        return
    for event in events:
        metadata = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
        identity = {
            name: metadata[name]
            for name in (
                "source_connection_id", "source_id", "source_object_id", "source_object_version",
                "source_domain", "source_provider", "source_plugin_id", "thread_id",
            )
            if isinstance(metadata.get(name), str)
        }
        if "history_import" in metadata:
            identity["history_import"] = True
        dependencies.append({
            "event_id": event["event_id"], "timestamp": event["timestamp"], "source": event["source"],
            "user_id": event.get("user_id"), "memory_domain": event.get("memory_domain"),
            "_facet_domains": retained_facet_domains(event),
            "metadata": identity,
        })
