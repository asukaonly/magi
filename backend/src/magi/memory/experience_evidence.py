"""Resolve user-confirmed experience evidence before exposing it to models."""
from typing import Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .hybrid_retrieval.retained_scope import current_retained_scope
from .privacy_filter import is_active_chat_llm_local, should_exclude_event_from_llm
from .recall_events import govern_summary_evidence

# Cover references, editing metadata, excluded members and past generated fields
# must never travel with a chat result, even when the user can open the detail.
_RECALL_FIELDS = (
    "experience_id", "status", "user_label", "user_note", "magi_interpretation",
    "time_start", "time_end", "source_event_count", "source_event_ids",
    "structure_revision", "decision_revision", "annotation_revision", "narrative_score",
)


async def authorize_experiences(
    memory: Any, payload: RetrievalPayload, request: RetrievalQuery,
) -> list[dict[str, Any]]:
    """Re-read current rows, validate all members for this recipient and reject a racing edit."""
    selected = {row["experience_id"]: row for row in payload.l2_experiences if row.get("experience_id")}
    event_ids = []
    if not selected and current_retained_scope() is not None and (
        request.query_mode or payload.trace.get("query_mode")
    ) == "experience_recall":
        # Explicitly scoped plans search only L1 before grounding. Expand actual
        # links now, and check even members outside the selected L1 page.
        event_ids = [row["event_id"] for row in payload.l1_events if row.get("event_id")]
    if not request.user_id or not (selected or event_ids):
        return []
    repository = getattr(getattr(memory, "l2", None), "experiences", None)
    if repository is None:
        return []
    rows = await repository.linked_experiences(
        owner=request.user_id, event_ids=event_ids, experience_ids=list(selected),
        limit=len(selected) or request.limit,
    )
    local = request.is_local_llm if request.is_local_llm is not None else is_active_chat_llm_local()
    candidates = []
    for item in rows:
        text = "\n".join(item[field] or "" for field in ("user_label", "user_note", "magi_interpretation"))
        if not should_exclude_event_from_llm({"content": text}, is_local_provider=local):
            candidates.append(item)
    verified = await govern_summary_evidence(memory, candidates, request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
    if not verified:
        return []
    ids = [row["experience_id"] for row in verified]
    current = await repository.linked_experiences(
        owner=request.user_id, event_ids=[], experience_ids=ids, limit=len(ids),
    )
    by_id = {row["experience_id"]: row for row in current}
    allowed = {}
    for item in verified:
        key = item["experience_id"]
        if by_id.get(key) != item:
            continue
        projection = {name: item[name] for name in _RECALL_FIELDS}
        if "_retrieval_score" in selected.get(key, {}):
            projection["_retrieval_score"] = selected[key]["_retrieval_score"]
        allowed[key] = projection
    return [allowed[key] for key in selected or ids if key in allowed]
