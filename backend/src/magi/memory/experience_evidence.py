"""Resolve user-confirmed experience evidence before exposing it to models."""
from typing import Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .hybrid_retrieval.intent_time import parse_raw_time_range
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
    memory: Any, payload: RetrievalPayload, request: RetrievalQuery, *, expand: bool = True,
) -> list[dict[str, Any]]:
    """Re-read current rows, validate all members for this recipient and reject a racing edit."""
    selected = {row["experience_id"]: row for row in payload.l2_experiences if row.get("experience_id")}
    # Only the initial candidate pass may expand. A recipient recheck must
    # never restore an item discarded by ranking, a selector or the budget.
    mode = payload.trace.get("query_mode") or request.query_mode
    expand = expand and mode in {"episode_recall", "experience_recall"}
    event_ids = [row["event_id"] for row in payload.l1_events if row.get("event_id")] if expand else []
    query = request.query.strip() if expand else ""
    if not request.user_id or not (selected or event_ids or query):
        return []
    repository = getattr(getattr(memory, "l2", None), "experiences", None)
    if repository is None:
        return []
    window = payload.trace.get("resolved_time_range")
    if window is None and request.time_range:
        parsed = parse_raw_time_range(request.time_range)
        if parsed is None:
            return []
        window = {"start": parsed.start, "end": parsed.end, "as_of": parsed.as_of}
    window = window or {}
    rows = await repository.linked_experiences(
        owner=request.user_id, event_ids=event_ids, experience_ids=list(selected), query=query,
        time_start=window.get("start"), time_end=window.get("end") if window.get("end") is not None else window.get("as_of"),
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
        owner=request.user_id, event_ids=[], experience_ids=ids,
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
    if not expand:
        return [allowed[key] for key in selected if key in allowed]

    positions = {key: index for index, key in enumerate(selected)}
    hits = {ref: index for index, ref in enumerate(event_ids)}
    needle = query.casefold()

    def rank(item: dict[str, Any]) -> tuple[bool, bool, int, int]:
        label = (item["user_label"] or "").casefold()
        note = (item["user_note"] or "").casefold()
        hit = min((hits[ref] for ref in item["source_event_ids"] if ref in hits), default=len(hits))
        return (
            bool(needle and needle == label),
            bool(needle and (needle in label or needle in note)),
            -hit,
            -positions.get(item["experience_id"], len(selected)),
        )

    return sorted(allowed.values(), key=rank, reverse=True)[:request.limit]
