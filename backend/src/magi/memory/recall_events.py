"""Scope and correction checks for originals, context and summaries used in recall."""

import asyncio
from collections.abc import Collection
import logging
import time
from typing import Any

from .archives.models import ArchiveEventFilter, ArchivedL1Evidence
from .sealed_originals import snapshot
from .evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from .statements import annotate_statements, scope_chat_originals
from .use_context import current_use, private_original
from .evidence.policy import is_profile_audit_source
from .evidence.recall import requests_prior_reply, select_evidence
from .hybrid_retrieval.correction_evidence_governance import decide_l1_correction_evidence
from .hybrid_retrieval.intent_time import event_bounds
from .hybrid_retrieval.mode_registry import MODE_REGISTRY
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
    use = current_use()
    return bool(
        (use is None or (use.permits_private(request.user_id) and use.allows_event(event)))
        and private_original(event, event.get("user_id"))
        and event.get("event_id") and event.get("deleted_at") is None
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

    if not evidence_ids:
        return []
    eligible = recall_event_filter(request, scopes, verify_backlinks=verify_backlinks)
    seals = await snapshot(memory)

    def accept(row: dict[str, Any]) -> bool:
        return seals.allows(row) and eligible(row)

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
    *, time_range: dict[str, Any], historical: bool, require_complete: bool = False,
) -> list[dict[str, Any]]:
    """Expand only visible, same-principal records; never promote corrected facts."""
    scopes = set(USER_VISIBLE_L1_RETRIEVAL_SCOPES) if historical else {"fact_authoritative"}
    retained = current_retained_scope()
    start, end = event_bounds(time_range)
    seals = await snapshot(memory)
    selected = [event for event in events
        if seals.allows(event) and not is_profile_audit_source(event.get("source"))
        and _matches_recall_scope(event, request, scopes, retained)
        and (start is None or float(event.get("timestamp") or 0) >= start)
        and (end is None or float(event.get("timestamp") or 0) <= end)]
    if not selected:
        return []
    decision = await decide_l1_correction_evidence(memory, [str(event["event_id"]) for event in selected])
    if require_complete and decision.status != "applied":
        raise RuntimeError("Recall correction check incomplete")
    if decision.drop_all:
        return []
    governed = [
        {**event,
         **({"evidence_semantics": "historical_record"} if historical else {}),
         **({"correction_status": "later_corrected"} if event["event_id"] in decision.blocked_event_ids else {})}
        for event in selected if historical or event["event_id"] not in decision.blocked_event_ids
    ]
    await annotate_statements(memory, governed, owner_id=request.user_id)
    return await scope_chat_originals(governed, request.query)


async def attach_linked_chat_context(
    memory: Any, payload: RetrievalPayload, request: RetrievalQuery,
) -> None:
    """Expand only ranked originals, once. Keep inferred links scoped to their own hit."""
    requested = current_use() is not None and requests_prior_reply(request.query)
    if requested:
        # Failure to establish authorship cannot fall back to adjacent messages.
        payload.l1_evidence_bundles = []
        payload.l1_timeline_summary = []
    elif not callable(getattr(memory, "linked_chat_events", None)):
        return
    if not request.user_id or not payload.l1_events:
        return
    budget = 0.15
    if request.fallback_deadline is not None:
        budget = min(budget, request.fallback_deadline - time.monotonic())
    if budget <= 0:
        return
    try:
        expand = _pair_requested_replies if requested else _expand_chat_hits
        await asyncio.wait_for(expand(memory, payload, request), timeout=budget)
    except Exception as exc:
        logger.debug("Chat context expansion unavailable (error_type=%s)", type(exc).__name__)


async def _expand_chat_hits(
    memory: Any, payload: RetrievalPayload, request: RetrievalQuery,
) -> None:
    local = request.is_local_llm if request.is_local_llm is not None else is_active_chat_llm_local()
    accept = recall_event_filter(request, USER_VISIBLE_L1_RETRIEVAL_SCOPES)
    anchors: dict[str, dict[str, Any]] = {}
    for event in payload.l1_events:
        if (
            event.get("source") == "chat" and event.get("session_id") and event.get("turn_id")
            and event.get("correction_status") != "later_corrected"
            and accept(event)
        ):
            anchors[event["event_id"]] = event
            if len(anchors) == 4:
                break
    if not anchors:
        return
    links = await memory.linked_chat_events(
        user_id=request.user_id, event_ids=list(anchors), limit_per_event=1, is_local_llm=local,
    )
    if not links:
        return
    valid: list[tuple[str, list[dict[str, Any]]]] = []
    for key, anchor in anchors.items():
        pair = links.get(key, [])
        if (
            [row.get("author_type") for row in pair] == ["user", "assistant"]
            and pair[0].get("turn_id") and pair[0]["turn_id"] != anchor["turn_id"]
            and pair[0]["turn_id"] == pair[1].get("turn_id")
            and sum(len(row.get("content") or "") for row in pair) <= 3000
            and all(
                row.get("source") == "chat" and row.get("session_id") == anchor["session_id"]
                and accept(row) for row in pair
            )
        ):
            valid.append((key, pair))
    if not valid:
        return
    governed = await govern_recall_events(
        memory, [*anchors.values(), *(row for _, pair in valid for row in pair)], request,
        time_range=payload.trace.get("resolved_time_range") or request.time_range, historical=True,
    )
    permitted = {row["event_id"]: row for row in governed if row.get("correction_status") != "later_corrected"}
    mode = payload.mode_for(request)
    historical = MODE_REGISTRY[mode].historical_events
    for key, pair in valid:
        if key not in permitted or not all(row["event_id"] in permitted for row in pair):
            continue
        rows = [
            permitted[row["event_id"]] for row in pair if historical or (
                row["author_type"] == "user" and row["l1_retrieval_scope"] == "fact_authoritative"
            )
        ]
        if not historical:
            rows = select_evidence(rows, "", include_conversation=False)
        if rows:
            payload.l1_evidence_bundles.append({
                "session_id": anchors[key]["session_id"], "hit_event_ids": [key],
                "events": [], "answer_events": rows, "linked_chat": True,
            })


async def _pair_requested_replies(memory: Any, payload: RetrievalPayload, request: RetrievalQuery) -> None:
    """Attach a verified same-turn reply to a matching original, never a neighboring answer."""
    from .chat_turn_links import chat_turn_pairs, is_chat_original

    use = current_use()
    if not use or not use.state_enabled or not use.chat_receipt or not request.user_id:
        return
    targets: dict[str, dict[str, Any]] = {}
    for row in payload.l1_events:
        if row.get("source") == "chat" and row.get("session_id") and row.get("turn_id") and is_chat_original(row, role="user"):
            targets[row["turn_id"]] = row
            if len(targets) == 4:
                break
    if not targets:
        return
    # One bounded read even when the current source scope removed all session bundles.
    maximum = len(targets) * 2
    ids = await memory.l1.list_active_event_ids_by_chat_sources(
        user_id=request.user_id, turn_ids=list(targets), limit=maximum + 1,
    )
    if not ids or len(ids) > maximum:
        return
    rows = await memory.l1.fetch_events(ids, user_id=request.user_id, source_filters=["chat"])
    matched = []
    for turn, hit in targets.items():
        originals = [row for row in rows if row.get("turn_id") == turn]
        if len(originals) != 2:
            continue
        pair = chat_turn_pairs(originals, user_id=request.user_id, session_id=hit["session_id"]).get(turn)
        if pair and pair[0]["event_id"] == hit["event_id"] and pair[0]["source_item_id"] == hit["source_item_id"]:
            matched.append(pair)
    if not matched:
        return
    governed = await govern_recall_events(
        memory, [event for pair in matched for event in pair], request,
        time_range=payload.trace.get("resolved_time_range") or request.time_range, historical=True,
    )
    admitted = {row["event_id"]: row for row in governed if row.get("correction_status") != "later_corrected"}
    for user, response in matched:
        reply = admitted.get(response["event_id"])
        if not reply or user["event_id"] not in admitted:
            continue
        if reply.get("statement_attribution", {}).get("participation") != "current_persona":
            continue
        payload.l1_evidence_bundles.append({
            "session_id": user["session_id"], "hit_event_ids": [user["event_id"]], "events": [],
            "answer_events": [{**reply, "chat_relation": "same_turn_reply"}],
        })


async def read_recall_event(memory: Any, request: RetrievalQuery) -> RetrievalPayload:
    """Read an authorized original in bounded chunks, with governed neighbors."""
    from .hybrid_retrieval.intent_time import parse_raw_time_range
    from .hybrid_retrieval.timeline_condense import build_timeline_summary

    if not request.user_id or not request.read_event_id or request.read_offset < 0:
        raise ValueError("An event read requires a principal, a reference and a nonnegative offset")
    use = current_use()
    if use is not None and not use.permits_private(request.user_id):
        return RetrievalPayload()
    mode = request.query_mode or "episode_recall"
    historical = MODE_REGISTRY[mode].historical_events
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
            return RetrievalPayload(resolved_mode=mode, trace={"resolved_time_range": time_range})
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
    payload = RetrievalPayload(resolved_mode=mode, trace={"resolved_time_range": time_range})
    if not rows:
        return payload
    event = rows[0]
    if use is not None:
        await use.recheck()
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
    await attach_linked_chat_context(memory, payload, request)
    if use is not None:
        await use.recheck()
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
