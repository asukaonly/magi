"""Resolve user-confirmed experience evidence before exposing it to models."""
from typing import Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .hybrid_retrieval.retained_scope import current_retained_scope
from .recall_events import govern_summary_evidence


async def authorize_experiences(
    memory: Any, payload: RetrievalPayload, request: RetrievalQuery,
) -> list[dict[str, Any]]:
    """Never treat a truncated list of source events as an authority proof."""
    candidates = payload.l2_experiences
    if current_retained_scope() is not None:
        # Scoped plans deliberately search L1 only. Resolve linked objects after
        # grounding so an excluded source cannot affect upstream model calls.
        repository = getattr(getattr(memory, "l2", None), "experiences", None)
        if repository is not None and payload.l1_events:
            candidates = await repository.linked_experiences(
                [row["event_id"] for row in payload.l1_events], limit=request.limit,
            )
    complete = [
        item for item in candidates
        if item.get("status") == "active" and not item.get("source_episode_ids")
        and len(set(item.get("source_event_ids") or ())) == item.get("source_event_count")
        and (not request.user_id or not item.get("owner_id") or item["owner_id"] == request.user_id)
    ]
    verified = await govern_summary_evidence(memory, complete, request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
    return [
        {**item, "magi_interpretation": None, "intent": None, "outcome": None}
        if item.get("review_rejected") or item.get("user_note") else item
        for item in verified
    ]
