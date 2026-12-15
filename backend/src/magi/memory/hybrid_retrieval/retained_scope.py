"""Task-local ownership checks for explicitly scoped retrieval, kept off query DTOs."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from .models import RetrievalPayload, RetrievalQuery


@dataclass(frozen=True)
class RetainedSourceScope:
    """Host-owned predicate for exact source selection, independent of the planner."""

    key: tuple[str, ...]
    allows: Callable[[dict[str, Any]], bool] = field(repr=False)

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
        result = RetrievalPayload(l1_events=events, trace=dict(payload.trace))
        for name in ("l2_assertions", "l2_relationships", "l2_episodes", "l2_experiences", "l3_reflections", "l4_procedures"):
            accepted = []
            for item in getattr(payload, name):
                lineage = item.get("source_event_ids") or []
                if lineage and set(lineage) <= allowed:
                    accepted.append(item)
            setattr(result, name, accepted)
        if len(events) != len(payload.l1_events):
            # A changed connection or a further restriction invalidates earlier judgments.
            for name in ("fact_verification", "grounding_filter", "grounding_filter_l2"):
                result.trace.pop(name, None)
        result.trace["source_scope_applied"] = True
        return result


_current: ContextVar[RetainedSourceScope | None] = ContextVar("retained_source_scope", default=None)
_lexical_gaps: ContextVar[set[str] | None] = ContextVar("lexical_gaps", default=None)


@contextmanager
def capture_lexical_gaps() -> Iterator[set[str]]:
    """Collect incomplete paths from concurrent plans without sharing handler state."""
    gaps: set[str] = set()
    token = _lexical_gaps.set(gaps)
    try:
        yield gaps
    finally:
        _lexical_gaps.reset(token)


def record_lexical_gap(reason: str) -> None:
    gaps = _lexical_gaps.get()
    if gaps is not None:
        gaps.add(reason)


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


def record_structured_dependencies(events: list[dict[str, Any]]) -> None:
    """Remember ownership for every counted event, even those omitted from the item list."""
    from ..privacy_filter import parse_event_metadata

    dependencies = _dependencies.get()
    if dependencies is None:
        return
    for event in events:
        metadata = parse_event_metadata(event.get("metadata_json") or event.get("metadata"))
        dependencies.append({
            "event_id": event["event_id"], "timestamp": event["timestamp"], "source": event["source"],
            "metadata": {
                name: metadata[name] for name in (
                    "source_connection_id", "source_id", "source_object_id", "source_object_version",
                    "source_domain", "source_provider", "thread_id",
                ) if isinstance(metadata.get(name), str)
            },
        })
