"""Scope and correction checks for originals, context and summaries used in recall."""

from collections.abc import Collection
import logging
from typing import Any

from .archives.models import ArchiveEventFilter, ArchivedL1Evidence
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .evidence.policy import is_profile_audit_source
from .hybrid_retrieval.correction_evidence_governance import decide_l1_correction_evidence
from .hybrid_retrieval.intent_time import event_bounds
from .hybrid_retrieval.models import RetrievalPayload, RetrievalQuery
from .hybrid_retrieval.retained_scope import RetainedSourceScope, current_retained_scope
from .privacy_filter import (
    is_active_chat_llm_local,
    redact_structured_for_cloud,
    resolve_privacy_filter_settings,
    should_exclude_event_from_llm,
)


logger = logging.getLogger(__name__)


def _matches_recall_scope(
    event: dict[str, Any], request: RetrievalQuery, scopes: Collection[str], retained: RetainedSourceScope | None,
) -> bool:
    return bool(
        event.get("event_id") and event.get("deleted_at") is None
        and event.get("l1_retrieval_scope") in scopes
        and (not request.user_id or event.get("user_id") == request.user_id)
        and (not request.session_id or event.get("session_id") == request.session_id)
        and (not request.source_filters or event.get("source") in request.source_filters)
        and (not request.domain_filters or event.get("memory_domain") in request.domain_filters)
        and (retained is None or retained.allows(event))
    )


def recall_event_filter(
    request: RetrievalQuery, scopes: Collection[str], *, verify_backlinks: bool = False,
) -> ArchiveEventFilter:
    """Apply the caller’s principal, evidence scope and model egress policy."""
    local = request.is_local_llm if request.is_local_llm is not None else is_active_chat_llm_local()
    retained = current_retained_scope()

    def accept(event: dict[str, Any]) -> bool:
        if not verify_backlinks and is_profile_audit_source(event.get("source")):
            return False
        return _matches_recall_scope(event, request, scopes, retained) and not should_exclude_event_from_llm(
            event, is_local_provider=local
        )

    return accept


async def govern_summary_evidence(
    memory: Any, summaries: list[dict[str, Any]], request: RetrievalQuery, scopes: Collection[str],
    *, verify_backlinks: bool = False,
) -> list[dict[str, Any]]:
    """Release a summary only when every cited original is readable by this model and principal."""
    if not summaries:
        return []
    candidates = []
    evidence_ids: dict[str, None] = {}
    for summary in summaries:
        lineage = summary.get("source_event_ids")
        if isinstance(lineage, list) and lineage and all(isinstance(ref, str) and ref for ref in lineage):
            candidates.append(summary)
            evidence_ids.update(dict.fromkeys(lineage))

    accept = recall_event_filter(request, scopes, verify_backlinks=verify_backlinks)
    allowed: set[str] = set()
    l1 = getattr(memory, "l1", None)
    archives = getattr(memory, "archives", None)
    ids = list(evidence_ids)
    # Archive lookups accept at most 100 IDs and probe their primary keys.
    for offset in range(0, len(ids), 100):
        batch = ids[offset:offset + 100]
        try:
            active = await l1.fetch_events(batch) if l1 is not None else []
            active_ids = {row["event_id"] for row in active}
            active_allowed = [row["event_id"] for row in active if accept(row)]
            if active_allowed:
                decision = await decide_l1_correction_evidence(memory, active_allowed)
                if not decision.drop_all:
                    allowed.update(set(active_allowed) - decision.blocked_event_ids)
            missing = tuple(ref for ref in batch if ref not in active_ids)
            if missing and archives is not None:
                retained = await archives.search(layer="l1", event_ids=missing, limit=len(missing), accept_l1=accept)
                allowed.update(row.record_id for row in retained.items if isinstance(row, ArchivedL1Evidence))
        except Exception as exc:
            logger.warning("Summary evidence lookup incomplete (error_type=%s)", type(exc).__name__)
    return [summary for summary in candidates if allowed.issuperset(summary["source_event_ids"])]


async def govern_recall_events(
    memory: Any, events: list[dict[str, Any]], request: RetrievalQuery,
    *, time_range: dict[str, Any], historical: bool,
) -> list[dict[str, Any]]:
    """Expand only visible, same-principal records; never promote corrected facts."""
    scopes = set(USER_VISIBLE_L1_RETRIEVAL_SCOPES) if historical else {"fact_authoritative"}
    retained = current_retained_scope()
    start, end = event_bounds(time_range)
    selected = [event for event in events
        if not is_profile_audit_source(event.get("source"))
        and _matches_recall_scope(event, request, scopes, retained)
        and (start is None or float(event.get("timestamp") or 0) >= start)
        and (end is None or float(event.get("timestamp") or 0) <= end)]
    if not selected:
        return []
    decision = await decide_l1_correction_evidence(memory, [str(event["event_id"]) for event in selected])
    if decision.drop_all:
        return []
    return [
        {**event,
         **({"evidence_semantics": "historical_record"} if historical else {}),
         **({"correction_status": "later_corrected"} if event["event_id"] in decision.blocked_event_ids else {})}
        for event in selected if historical or event["event_id"] not in decision.blocked_event_ids
    ]


async def read_recall_event(memory: Any, request: RetrievalQuery) -> RetrievalPayload:
    """Read an authorized original in bounded chunks, with governed neighbors."""
    from .hybrid_retrieval.intent_time import parse_raw_time_range
    from .hybrid_retrieval.timeline_condense import build_timeline_summary

    if not request.user_id or not request.read_event_id or request.read_offset < 0:
        raise ValueError("An event read requires a principal, a reference and a nonnegative offset")
    mode = request.query_mode or "episode_recall"
    historical = mode in {"episode_recall", "experience_recall", "event_stream"}
    parsed = parse_raw_time_range(request.time_range)
    if request.time_range and parsed is None:
        raise ValueError("Invalid time constraint for an original memory read")
    time_range = {"start": parsed.start, "end": parsed.event_end} if parsed else {}
    rows = await memory.l1.query_events(
        event_id=request.read_event_id, user_id=request.user_id,
        l1_retrieval_scopes=list(USER_VISIBLE_L1_RETRIEVAL_SCOPES), limit=1,
        include_metadata_json=True,
        include_embedding_fields=False,
    )
    if not rows and (archives := getattr(memory, "archives", None)) is not None:
        states = await memory.l1.get_raw_event_active_states([request.read_event_id])
        if states.get(request.read_event_id):
            return RetrievalPayload(trace={"query_mode": mode, "resolved_time_range": time_range})
        archive = await archives.search(
            event_ids=(request.read_event_id,), layer="l1", limit=1,
            start_time=time_range.get("start"), end_time=time_range.get("end"),
            accept_l1=recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES if historical else ("fact_authoritative",)),
        )
        rows = [{**item.event, "archived": True} for item in archive.items if isinstance(item, ArchivedL1Evidence)]
    from .source_event_projection import with_source_details

    rows = await govern_recall_events(memory, rows, request, time_range=time_range, historical=historical)
    rows = [with_source_details(event) for event in rows]
    is_local = (
        bool(request.is_local_llm)
        if request.is_local_llm is not None
        else is_active_chat_llm_local()
    )
    rows = [
        event
        for event in rows
        if not should_exclude_event_from_llm(event, is_local_provider=is_local)
    ]
    payload = RetrievalPayload(trace={"query_mode": mode, "resolved_time_range": time_range})
    if not rows:
        return payload
    event = rows[0]
    content = str(event.get("content") or "")
    if request.read_offset > len(content):
        raise ValueError("Read offset exceeds the current record length")
    end = min(request.read_offset + 6000, len(content))
    primary = {**event, "content": content[request.read_offset:end],
               "read": {"offset": request.read_offset, "next_offset": end if end < len(content) else None,
                        "total_chars": len(content)}}
    payload.l1_events = [primary]
    neighbors = []
    if event.get("session_id") and event.get("session_seq") is not None:
        neighbors = await memory.l1.query_session_event_window(
            session_id=event["session_id"], center_session_seq=event["session_seq"], window=1,
            user_id=request.user_id, include_embedding_fields=False,
        )
        neighbors = await govern_recall_events(memory, neighbors, request, time_range=time_range, historical=historical)
        neighbors = [
            item
            for item in neighbors
            if not should_exclude_event_from_llm(item, is_local_provider=is_local)
        ]
    # Keep the original chunk once; the surrounding records remain labeled context.
    neighbors = [item for item in neighbors if item.get("event_id") != event["event_id"]]
    bundle = {"hit_event_ids": [event["event_id"]], "answer_events": neighbors, "events": neighbors}
    payload.l1_evidence_bundles = [bundle]
    payload.l1_timeline_summary = build_timeline_summary(question=request.query, evidence_bundles=[bundle])
    privacy_cfg = resolve_privacy_filter_settings()
    if (not is_local) and privacy_cfg.enabled and privacy_cfg.redact_cloud_egress:
        payload.l1_events, redacted_events = redact_structured_for_cloud(payload.l1_events)
        payload.l1_evidence_bundles, redacted_bundles = redact_structured_for_cloud(payload.l1_evidence_bundles)
        payload.l1_timeline_summary, redacted_summary = redact_structured_for_cloud(payload.l1_timeline_summary)
        payload.trace["egress_privacy"] = {
            "is_local_provider": False,
            "excluded_local_only_count": 0,
            "redacted": bool(redacted_events or redacted_bundles or redacted_summary),
        }
    return payload
