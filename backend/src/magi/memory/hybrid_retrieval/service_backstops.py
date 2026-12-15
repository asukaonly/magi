"""Backstop and fallback execution helpers for hybrid retrieval service queries."""

from __future__ import annotations

from typing import Any, Optional, cast

from ..archives.models import ArchivedL1Evidence
from ..archives.progress import ArchiveCursorExpired, ArchiveScan, fingerprint
from ..evidence.recall import is_conversation_only, requests_conversation, select_evidence
from ..privacy_filter import is_active_chat_llm_local, resolve_privacy_filter_settings
from ..evidence import USER_VISIBLE_L1_RETRIEVAL_SCOPES
from ..recall_events import recall_event_filter
from .answerability import extract_query_tokens
from .archive_semantics import ArchivedOriginalRanker
from .fts_utils import CHINESE_GRAMMATICAL_PARTICLES
from .handlers import L1Handler
from .retained_scope import current_retained_scope
from .models import (
    IntentDeciderInput,
    L1Conditions,
    LayerQueryPlan,
    RetrievalPayload,
    RetrievalQuery,
)
from .service_plan_augmentation import _apply_request_constraints
from .service_policy import comparison_backstop_queries, rule_backstop_reason


_ARCHIVE_CANDIDATE_WINDOW = 20


def _covers_terms(content: str, terms: set[str]) -> bool:
    # Normalization only changes English suffixes. Reject missing stems before
    # segmenting the body, especially for unrelated retained records.
    lowered = content.lower()
    return all(term[:2] in lowered for term in terms) and terms.issubset(extract_query_tokens(content))


class HybridRetrievalBackstopMixin:
    """Run deterministic backstops and fallback plans when primary retrieval is weak."""

    async def _run_backstops(
        self,
        request: RetrievalQuery,
        decision: Any,
        intent_input: IntentDeciderInput,
        payload: RetrievalPayload,
        *,
        l1: Optional[L1Handler],
        primary_plans: list[LayerQueryPlan],
    ) -> None:
        """Run rule-based and comparison backstops when primary results are insufficient."""
        host = cast(Any, self)
        backstop_reason = self._rule_backstop_reason(
            query=request.query,
            payload=payload,
            decision_source=decision.source,
        )
        if backstop_reason is not None:
            rule_decision = host._intent_decider._rule_engine.evaluate(intent_input)
            existing_signatures = {self._plan_signature(p) for p in primary_plans}
            rule_primary_plans = [
                plan
                for plan in rule_decision.plans
                if not plan.is_fallback and self._plan_signature(plan) not in existing_signatures
            ]
            if not payload.l1_events:
                rule_l1_fallback_plans = [
                    plan
                    for plan in rule_decision.plans
                    if plan.is_fallback and getattr(plan, "layer", "") == "L1"
                    and self._plan_signature(plan) not in existing_signatures
                ]
                rule_primary_plans.extend(rule_l1_fallback_plans)
            for plan in rule_primary_plans:
                plan.time_range = decision.time_range
            _apply_request_constraints(
                rule_primary_plans,
                request=request,
                time_range=decision.time_range,
            )
            await self._execute_and_merge_plans(
                rule_primary_plans, payload, l1=l1, request=request, label="Rule backstop plan",
            )
            if rule_primary_plans:
                payload.trace["rule_backstop_triggered"] = True
                payload.trace["rule_backstop_reason"] = backstop_reason
                payload.trace["rule_backstop_count"] = host._count_results(payload)

        backstop_queries = self._comparison_backstop_queries(
            query=request.query,
            payload=payload,
            decision_source=decision.source,
        )
        if backstop_queries:
            comparison_plans = [
                LayerQueryPlan(
                    layer="L1",
                    conditions=L1Conditions(
                        content_query=content_query,
                        source_filters=request.source_filters or None,
                        domain_filters=request.domain_filters or None,
                        context_scope=dict(request.context_scope or {}),
                        limit=request.limit,
                    ),
                    time_range=decision.time_range,
                    is_fallback=False,
                )
                for content_query in backstop_queries
            ]
            await self._execute_and_merge_plans(
                comparison_plans, payload, l1=l1, request=request, label="Comparison backstop plan",
            )
            payload.trace["comparison_backstop_triggered"] = True
            payload.trace["comparison_backstop_count"] = host._count_results(payload)

    async def _run_fallback_if_needed(
        self,
        decision: Any,
        payload: RetrievalPayload,
        *,
        l1: Optional[L1Handler],
        request: RetrievalQuery,
    ) -> None:
        """Run fallback plans when primary + backstop results are insufficient or low-confidence."""
        host = cast(Any, self)
        primary_count = host._count_results(payload)
        payload.trace["primary_count"] = primary_count

        should_fallback = primary_count < host._config.fallback_trigger_threshold
        if (
            not should_fallback
            and host._config.confidence_fallback_enabled
            and payload.l1_events
        ):
            top_k = min(host._config.confidence_fallback_top_k, len(payload.l1_events))
            avg_score = sum(
                float(e.get("retrieval_score") or 0.0)
                for e in payload.l1_events[:top_k]
            ) / top_k
            if avg_score < host._config.confidence_fallback_min_score:
                should_fallback = True
                payload.trace["confidence_fallback_triggered"] = True
                payload.trace["confidence_fallback_avg_score"] = round(avg_score, 6)

        if should_fallback:
            fallback_plans = [p for p in decision.plans if p.is_fallback]
            _apply_request_constraints(
                fallback_plans,
                request=request,
                time_range=decision.time_range,
            )
            await self._execute_and_merge_plans(
                fallback_plans, payload, l1=l1, request=request, label="Fallback plan",
            )
            if fallback_plans:
                payload.trace["fallback_triggered"] = True

    async def _maybe_supplement_cold_archives(
        self,
        decision: Any,
        *,
        request: RetrievalQuery,
        payload: RetrievalPayload,
        l1: L1Handler | None,
    ) -> None:
        """Consult retained originals when active records only cover part of a fact query."""
        host = cast(Any, self)
        memory = getattr(host, "_memory", None)
        archives = getattr(memory, "archives", None) if memory is not None else None
        if archives is None:
            if request.archive_cursor:
                payload.trace["archive_coverage"] = ArchiveScan(b"", False).report("stale", "restart_search")
            return

        time_range = getattr(decision, "time_range", None)
        start_time = getattr(time_range, "start", None) if time_range is not None else None
        end_time = getattr(time_range, "end", None) if time_range is not None else None
        if start_time is None and request.time_range:
            start_time = request.time_range.get("start")
        if end_time is None and request.time_range:
            end_time = request.time_range.get("end")

        has_historical_range = start_time is not None or end_time is not None
        scopes = payload.trace.get("l1_retrieval_scopes") or USER_VISIBLE_L1_RETRIEVAL_SCOPES
        conversations = request.include_conversation or requests_conversation(request.query)
        if conversations:
            scopes = USER_VISIBLE_L1_RETRIEVAL_SCOPES
        allowed = recall_event_filter(request, scopes)

        def accept_l1(event: dict[str, Any]) -> bool:
            return allowed(event) and (conversations or not is_conversation_only(event))

        visible_hits = select_evidence(
            [event for event in payload.l1_events if accept_l1(event)], request.query,
            include_conversation=conversations,
        )
        hot_sparse = len(visible_hits) < max(1, int(host._config.fallback_trigger_threshold))
        check_originals = not has_historical_range and not hot_sparse
        terms: set[str] = set()
        if check_originals:
            shape = payload.trace.get("recall_shape", {})
            reason = ""
            if shape.get("operation", "search") != "search" or shape.get("freshness") == "current":
                reason = "current_or_structured"
            elif l1 is None or not any(plan.layer == "L1" for plan in decision.plans):
                reason = "no_l1_plan"
            else:
                terms = set(extract_query_tokens(request.query)) - CHINESE_GRAMMATICAL_PARTICLES
                if not terms:
                    reason = "no_search_terms"
                elif any(
                    not is_conversation_only(hit) and _covers_terms(hit.get("content") or "", terms)
                    for hit in visible_hits
                ):
                    reason = "active_term_match"
            if reason:
                payload.trace["archive_coverage"] = (
                    ArchiveScan(b"", False).report("stale", "restart_search") if request.archive_cursor
                    else ArchiveScan(b"", False).report("skipped", reason)
                )
                return

        limit = max(1, min(int(request.limit or 10), _ARCHIVE_CANDIDATE_WINDOW))
        source_filters = tuple(request.source_filters) if request.source_filters else None
        local = request.is_local_llm if request.is_local_llm is not None else is_active_chat_llm_local()
        retained = current_retained_scope()
        ranker = await ArchivedOriginalRanker.prepare(
            getattr(memory, "l1", None), request.query or "",
        ) if request.user_id and l1 is not None else None
        scan = ArchiveScan(
            scope=fingerprint(
                request.query, request.user_id, request.session_id, request.query_mode, request.time_range,
                request.domain_filters, source_filters, request.context_scope, sorted(scopes),
                request.include_conversation, local, resolve_privacy_filter_settings().model_dump(mode="json"),
                start_time, end_time, check_originals, limit, ranker.identity if ranker else None,
                *([retained.key] if retained else []),
            ),
            bounded=not has_historical_range, cursor=request.archive_cursor,
            rank_local=ranker.rank if ranker else None,
        )
        try:
            result = await archives.search(
                query="" if check_originals else request.query or "",
                layer="l1" if check_originals else None,
                start_time=float(start_time) if start_time is not None else None,
                end_time=float(end_time) if end_time is not None else None,
                source_filters=source_filters,
                accept_l1=accept_l1,
                match_l1_text=(lambda content: _covers_terms(content, terms)) if check_originals else None,
                limit=_ARCHIVE_CANDIDATE_WINDOW if check_originals else limit,
                scan=scan,
            )
            # A dated question can ask for the day's events without naming their content.
            browse = (request.query_mode or getattr(decision, "query_mode", None)) in {
                "activity_summary", "summary", "event_stream",
            }
            if (
                not result.items and not result.partial and start_time is not None and (request.query or "").strip()
                and not request.archive_cursor and (ranker is None or browse)
            ):
                scan = ArchiveScan(scope=scan.scope, bounded=False)
                result = await archives.search(
                    query="",
                    start_time=float(start_time),
                    end_time=float(end_time) if end_time is not None else None,
                    source_filters=source_filters,
                    accept_l1=accept_l1,
                    limit=limit,
                    scan=scan,
                )
        except ArchiveCursorExpired:
            payload.trace["archive_coverage"] = scan.report("stale", "restart_search")
            return
        except Exception:
            # Avoid leaking the owner's filenames or raw SQL exceptions into the prompt.
            scan.errors += 1
            payload.trace["archive_coverage"] = scan.report("failed", "archive_read_failed")
            return

        if result.partial and not scan.budget_exhausted and not scan.errors and not scan.semantic_incomplete:
            scan.errors = max(1, sum(issue.count for issue in result.issues))
        if scan.errors:
            status = "partial" if result.items or scan.budget_exhausted else "failed"
            payload.trace["archive_coverage"] = scan.report(status, "archive_read_failed")
        else:
            payload.trace["archive_coverage"] = scan.report(
                reason="scan_budget" if scan.budget_exhausted else "range" if has_historical_range else "undated",
            )
        if not result.items:
            return

        existing_l1_ids = {str(item.get("event_id") or "") for item in payload.l1_events}
        existing_l3_ids = {str(item.get("summary_id") or "") for item in payload.l3_reflections}
        added = 0
        originals = []
        for record in result.items:
            if isinstance(record, ArchivedL1Evidence):
                if record.record_id in existing_l1_ids:
                    continue
                originals.append(
                    {
                        **record.event,
                        "archived": True,
                        "retrieval_source": "archive_lead" if record.record_id in scan.semantic_ids else "cold_archive",
                        "retrieval_score": 0.45,
                    }
                )
                existing_l1_ids.add(record.record_id)
            elif record.layer == "l3":
                if record.record_id in existing_l3_ids:
                    continue
                payload.l3_reflections.append(
                    {
                        "summary_id": record.record_id,
                        "summary_type": record.event_type,
                        "period_start": float(record.occurred_at),
                        "period_end": float(record.period_end or record.occurred_at),
                        "content": record.content,
                        "source_event_ids": list(record.evidence_event_ids),
                        "archived": True,
                        "retrieval_source": "cold_archive",
                    }
                )
                existing_l3_ids.add(record.record_id)
                added += 1
        if originals and check_originals and l1 is not None:
            if not scan.semantic_ids:
                originals = await l1.rank_archived_originals(originals, query=request.query)
            originals = originals[:limit]
        payload.l1_events.extend(originals)
        added += len(originals)
        if added:
            payload.trace["cold_archive_hits"] = added

    @staticmethod
    def _rule_backstop_reason(
        *,
        query: str,
        payload: RetrievalPayload,
        decision_source: str,
    ) -> str | None:
        return rule_backstop_reason(query=query, payload=payload, decision_source=decision_source)

    @staticmethod
    def _comparison_backstop_queries(
        *,
        query: str,
        payload: RetrievalPayload,
        decision_source: str,
    ) -> list[str]:
        return comparison_backstop_queries(query=query, payload=payload, decision_source=decision_source)


__all__ = ["HybridRetrievalBackstopMixin"]
