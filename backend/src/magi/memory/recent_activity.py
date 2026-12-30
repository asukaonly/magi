"""Read authorized background activity and its complete daily summary evidence."""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .evidence.policy import is_profile_audit_source
from .history_governance import governance_revision
from .hybrid_retrieval.models import RetrievalQuery
from .hybrid_retrieval.retained_scope import current_retained_scope
from .privacy_filter import parse_event_metadata, should_exclude_event_from_llm
from .recall_events import govern_summary_evidence
from .retained_governance import authorized_active_ids
from .use_context import UseContext

if TYPE_CHECKING:
    from .unified_store import UnifiedMemoryStore


@dataclass(frozen=True, slots=True, repr=False)
class RecentActivity:
    events: list[tuple[dict[str, Any], dict[str, Any]]]
    summaries: list[dict[str, Any]]
    excluded_local_only_count: int


async def activity_revision(memory: UnifiedMemoryStore) -> tuple[Any, ...]:
    """Track active projections and durable changes made outside the local stores."""
    visibility = await governance_revision(memory)
    if memory.memory_clear_in_progress():
        raise RuntimeError("Memory is being cleared")
    return (
        *visibility,
        memory.l1.mutation_version if memory.l1 else None,
        memory.l3.mutation_version if memory.l3 else None,
    )


async def read_recent_activity(
    memory: UnifiedMemoryStore, use: UseContext, *, start: float, end: float, is_local: bool,
) -> RecentActivity:
    """Apply owner, source, withdrawal and model checks before grouping, counting or extracting cues."""
    if (not memory.l1 or use.purpose != "chat" or not use.allows_external
            or not use.permits_private(use.owner_id)):
        return RecentActivity([], [], 0)

    rows = await memory.l1.query_events(
        user_id=use.owner_id, start_time=start, end_time=end,
        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES),
        limit=80, include_metadata_json=True, include_embedding_fields=False,
        order_by="timestamp_desc",
    )
    scope = current_retained_scope()
    candidates = [
        row for row in rows
        if str(row.get("event_id") or "").strip() and row.get("source") and row.get("deleted_at") is None
        and row["source"].strip().lower() not in {"", "chat", "system", "runtime"}
        and not is_profile_audit_source(row["source"])
        and str(row.get("memory_domain") or "").strip().lower() not in {"runtime_telemetry", "system_control"}
        and row.get("l1_retrieval_scope") in USER_VISIBLE_L1_RETRIEVAL_SCOPES
        and use.allows_event(row) and (scope is None or scope.allows(row))
    ]
    authorized = await authorized_active_ids(memory, candidates)
    events = []
    excluded = 0
    for event in candidates:
        if event["event_id"] not in authorized:
            continue
        if should_exclude_event_from_llm(event, is_local_provider=is_local):
            excluded += 1
            continue
        metadata = parse_event_metadata(event.get("metadata_json"))
        if metadata or str(event.get("content") or "").strip():
            events.append((event, metadata))

    summaries = []
    if memory.l3 is not None:
        days = await memory.l3.list_summaries(
            summary_type="temporal", summary_category="day", start_time=start, end_time=end, limit=2,
        )
        summaries = await govern_summary_evidence(
            memory, days, RetrievalQuery(query="", user_id=use.owner_id, is_local_llm=is_local),
            USER_VISIBLE_L1_RETRIEVAL_SCOPES,
        )
    return RecentActivity(events, summaries, excluded)
