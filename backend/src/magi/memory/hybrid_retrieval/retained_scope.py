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
