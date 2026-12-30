"""Coordinate one local recall and bounded, relevant source follow-up."""
from __future__ import annotations

import asyncio
import math
import re
import time
from functools import partial
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from typing import Any

from magi_plugin_sdk.runtime import SourceCoverageScope
from magi_plugin_sdk.source_query import SourceQueryRequest, SourceScope
from ...core.operation_timing import timing_scope
from magi_plugin_sdk.deadline import Deadline
from ...memory.evidence.recall import AMBIGUOUS_PERSON_REFERENCE, PERSON_CHECK_INCOMPLETE
from ...memory.fact_guidance import assess_fact_page, review_question
from ...memory.answer_support import FactLimit, fact_limit
from ...memory.source_read_governance import EvidenceRead
from ...memory.retrieval_budget import retained_read_deadline
from ...memory.use_context import current_use
from ...memory.privacy_filter import is_active_chat_llm_local
from ...memory.answering.window import ANCHOR_EXCEEDS_WINDOW
from ...memory.hybrid_retrieval.finding_window import fit_finding_page
from ...memory.hybrid_retrieval.models import RetrievalPayload
from ...memory.hybrid_retrieval.retained_scope import (
    RetainedSourceScope, bind_retained_scope, capture_structured_dependencies, retained_facet_domains,
)
from ...memory.hybrid_retrieval.recall_shape import parse_recall_shape
from ...memory.retrieval_projection import named_subject_unconfirmed, project_historical_recall
from ...memory.retrieval_projection_refs import build_entity_refs, dedupe_records
from ...memory.l2.entities.catalog.lookup import get_canonical_names
from .evidence import (
    retrieval_access,
    annotate_local_findings, event_metadata, event_source_ref, merge_findings, retained_reads,
    rank_latest_observations, limit_structured_claims, structured_reads,
)
from ..coverage_windows import coverage_reports
from .executor import SourceQueryExecutor, check_cancellation
from .policy import assess_coverage


_FINALIZATION_SECONDS = 5.0
_EARLY_TIMEOUT_DELAYS = (0.1, 0.2, 0.4)
_ARCHIVE_CURSOR = re.compile(r"[A-Za-z0-9_-]{32}")


class PersonalRetrievalService:
    """No source writes, implicit context reads, or plugin host-service recursion."""

    def __init__(self, *, memory: Any, registry: Any, store: Any, get_connection: Any,
                 governance: Any, projection: Any = None, max_sources: int = 3,
                 source_timeout: float = 15,
                 resolve_names: Callable[[set[str]], Awaitable[dict[str, str]]] | None = None) -> None:
        self.memory, self.registry, self.store = memory, registry, store
        self.get_connection, self.governance, self.projection = get_connection, governance, projection
        self.max_sources, self.source_timeout = max_sources, source_timeout
        self.resolve_names = resolve_names
        self.executor = SourceQueryExecutor(registry=registry, store=store,
                                           get_connection=get_connection, governance=governance)

    def candidates(self, scope: SourceScope) -> list[Any]:
        use = current_use()
        if use and (not use.allows_external or not use.permits_private(use.owner_id)):
            return []
        if not (scope.domain or scope.provider or scope.account):
            return []
        candidates = []
        for candidate in self.registry.list_queryable_sources(domain=scope.domain or None):
            if use and use.records and (candidate.connection_id, candidate.source.source_id) not in use.records.targets:
                continue
            spec = self.registry.get_spec(candidate.source_id)
            connection = self.get_connection(candidate.connection_id)
            if connection is None:
                continue
            if scope.provider and spec.query_capabilities.provider.casefold() != scope.provider.casefold():
                continue
            if not self._matches_account(scope, connection):
                continue
            candidates.append(candidate)
        return candidates

    @staticmethod
    def _matches_account(scope: SourceScope, connection: Any) -> bool:
        return not scope.account or scope.account.casefold() in {
            connection.connection_id.casefold(), connection.display_name.casefold(),
            str(connection.settings.get("sources", {}).get("mail", {}).get("account_email") or "").casefold(),
        }

    def _retained_scope(self, scope: SourceScope, selected: list[Any]) -> RetainedSourceScope:
        owners = {(c.connection_id, c.source.source_id) for c in selected}

        def allows(event: dict[str, Any]) -> bool:
            ref = event_source_ref(event)
            if not ref or (scope.object_id and scope.object_id != ref["object_id"]):
                return False
            if scope.thread_id and scope.thread_id != ref.get("thread_id"):
                return False
            connection = self.get_connection(ref["connection_id"])
            if connection is None or not self._matches_account(scope, connection):
                return False
            # A disabled or unloaded historical source must prove its own domain/provider.
            registered = (ref["connection_id"], ref["source_id"]) in owners
            metadata = event_metadata(event)
            plugin_id = metadata.get("source_plugin_id")
            if plugin_id is not None and plugin_id != connection.plugin_id:
                return False
            domain = metadata.get("source_domain")
            if scope.domain and (domain or not registered) and domain != scope.domain:
                # A timeline registration describes a surface. Only host-bound
                # originals may prove a narrower domain through their exact
                # source type or their declared structured observation fields.
                if domain != "timeline" or not plugin_id:
                    return False
                if scope.domain != event.get("source") and scope.domain not in retained_facet_domains(event):
                    return False
            provider = metadata.get("source_provider")
            if scope.provider and (provider or not registered):
                if provider:
                    return isinstance(provider, str) and provider.casefold() == scope.provider.casefold()
                return plugin_id == scope.provider
            return True

        return RetainedSourceScope(
            key=(scope.domain, scope.provider, scope.account, scope.object_id, scope.thread_id),
            allows=allows,
        )

    async def _read_local(
        self, request: Any, *, deadline: Deadline, boundary: Any, cancellation: Any, dependencies: list[dict[str, Any]],
    ) -> RetrievalPayload | None:
        """Repeat only early local timeouts within the original read and access boundary."""
        use = current_use()
        delays = _EARLY_TIMEOUT_DELAYS if use is not None and use.purpose in {"chat", "lookup"} else ()
        attempts = 0

        async def read() -> RetrievalPayload | None:
            nonlocal attempts
            while True:
                attempts += 1
                try:
                    payload: RetrievalPayload = await self.memory.query(request)
                    return payload
                except (asyncio.TimeoutError, TimeoutError):
                    dependencies.clear()
                    if attempts > len(delays):
                        raise
                    delay = delays[attempts - 1]
                    if time.monotonic() + delay >= request.fallback_deadline:
                        raise
                await check_cancellation(cancellation)
                await asyncio.sleep(delay)
                if not await self.governance.unchanged(boundary):
                    return None
                if use is not None:
                    await use.recheck()
                await check_cancellation(cancellation)
                if time.monotonic() >= request.fallback_deadline:
                    raise asyncio.TimeoutError

        try:
            result = await deadline.run(read)
        except (asyncio.TimeoutError, TimeoutError):
            dependencies.clear()
            result = RetrievalPayload(trace={"local_retrieval_incomplete": True})
        if result is not None and attempts > 1:
            result.trace["local_read_attempts"] = attempts
        return result

    async def retrieve(self, request: Any, *, source_scope: dict | None = None,
                       retrieval_policy: str = "auto", cancellation: Any = None) -> dict[str, Any]:
        if retrieval_policy not in {"auto", "memory_only", "verify_source"}:
            raise ValueError("Unknown retrieval policy")
        if (any(not isinstance(value, int) or isinstance(value, bool)
                for value in (request.limit, request.page_offset, request.read_offset))
                or not 1 <= request.limit <= 100 or not 0 <= request.page_offset < 100
                or request.read_offset < 0):
            raise ValueError("Invalid memory result limit or offset")
        if request.read_offset and not request.read_event_id:
            raise ValueError("read_offset requires read_event_id")
        if request.read_event_id is not None and (not isinstance(request.read_event_id, str) or not request.read_event_id.strip()):
            raise ValueError("read_event_id must be a nonempty returned memory reference")
        if request.read_event_id and (request.page_offset or retrieval_policy == "verify_source"):
            raise ValueError("Event reads cannot use page_offset or verify_source")
        if request.archive_cursor is not None:
            if not isinstance(request.archive_cursor, str) or not _ARCHIVE_CURSOR.fullmatch(request.archive_cursor):
                raise ValueError("Invalid archive cursor")
            if request.read_event_id or retrieval_policy == "verify_source":
                raise ValueError("Archive continuation cannot read individual events or verify live sources")
            retrieval_policy = "memory_only"
        explicit = SourceScope.model_validate(source_scope or {})
        use = current_use()
        if use:
            if not use.permits_private(request.user_id):
                raise PermissionError("No private memory grant for this recipient")
            await use.recheck()
        native_only = bool(use and not use.allows_external)
        records = use.records if use else None
        if records:
            if retrieval_policy == "verify_source":
                raise PermissionError("This turn is restricted to saved records")
            retrieval_policy = "memory_only"
        if native_only:
            if retrieval_policy == "verify_source" or any(explicit.model_dump().values()):
                raise PermissionError("External records require an explicit owner request")
            retrieval_policy = "memory_only"
        boundary = await self.governance.capture()
        await check_cancellation(cancellation)
        # A fixed bounded candidate set keeps page boundaries independent of page size.
        # Share one absolute deadline across fallback passes. Keep time for
        # correction checks, final ranking and packing already retrieved evidence.
        read_deadline = retained_read_deadline()
        cutoff = read_deadline.expires_at - _FINALIZATION_SECONDS
        local_request = replace(
            request, limit=100 if not request.read_event_id else 1, for_finding_projection=True,
            fallback_deadline=cutoff if request.fallback_deadline is None else min(request.fallback_deadline, cutoff),
        )
        source_boundary = None
        if explicit.domain or explicit.provider or explicit.account:
            source_boundary = self._retained_scope(explicit, self.candidates(explicit))
        if records and use:
            narrower = source_boundary
            source_boundary = RetainedSourceScope(
                ("turn", use.cache_partition, *(narrower.key if narrower else ())),
                lambda event: use.allows_event(event) and (narrower is None or narrower.allows(event)),
            )
        # Queryable providers are a subset of the retained sources. Preserve
        # caller filters and check each original under the bound scope.
        with (
            bind_retained_scope(source_boundary), timing_scope() as durations,
            capture_structured_dependencies() as dependencies,
        ):
            payload: RetrievalPayload | None
            if records and native_only and not records.selection.include_chat:
                payload = RetrievalPayload(trace={"outside_record_selection": True})
            else:
                payload = await self._read_local(
                    local_request, deadline=read_deadline, boundary=boundary,
                    cancellation=cancellation, dependencies=dependencies,
                )
            if payload is None:
                return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "memory_changed"}}}
            if payload.trace.get("local_retrieval_incomplete"):
                payload.trace["timing_ms"] = dict(durations)
        if use:
            await use.recheck()
        shape = parse_recall_shape(payload.trace.get("recall_shape"))
        scope = explicit if records or native_only else SourceScope(
            domain=explicit.domain or (shape.domain_hint if shape.domain_hint != "unknown" else ""),
            provider=explicit.provider or shape.provider_hint,
            account=explicit.account or shape.account_hint,
            object_id=explicit.object_id, thread_id=explicit.thread_id,
        )
        selected = [] if native_only or records else self.candidates(scope)
        # Semantic domain hints choose follow-up, while explicitly named sources constrain evidence.
        restricted = bool(explicit.domain or scope.provider or scope.account or scope.object_id or scope.thread_id)
        if restricted and not records:
            authority = scope.model_copy(update={"domain": explicit.domain})
            source_boundary = self._retained_scope(authority, self.candidates(authority))
        if source_boundary:
            structured = payload.structured_results
            payload = await source_boundary.restrict_verified(
                payload, memory=self.memory, request=local_request,
            )
            if structured and dependencies and all(source_boundary.allows(row) for row in dependencies):
                payload.structured_results = structured
        if not payload.structured_results:
            dependencies.clear()
        if payload.trace.get(PERSON_CHECK_INCOMPLETE):
            incomplete = project_historical_recall(payload=payload, request=local_request, canonical_names={})
            return {"recall": asdict(incomplete), "debug": {"retrieval_trace": payload.trace}}
        ambiguous_person = bool(payload.trace.get(AMBIGUOUS_PERSON_REFERENCE))
        names = {} if native_only or records or ambiguous_person else await self._canonical_names(payload)
        recall = asdict(project_historical_recall(
            payload=payload, request=local_request, canonical_names=names,
        ))
        if payload.trace.get(ANCHOR_EXCEEDS_WINDOW):
            return {"recall": recall, "debug": {"retrieval_trace": payload.trace}}
        annotate_local_findings(recall, payload)
        fields = list(shape.required_fields)
        current = shape.freshness == "current" or retrieval_policy == "verify_source"
        exhaustive = shape.desired_coverage == "exhaustive"
        time_range = payload.trace.get("resolved_time_range") or {}
        query = shape.search_query or request.query
        # Memory ranges are inclusive; source coverage uses an exclusive end.
        end = time_range.get("end")
        exclusive_end = math.nextafter(float(end), math.inf) if end is not None else None
        source_request = SourceQueryRequest(
            scope=SourceCoverageScope(query=query, start=time_range.get("start"), end=exclusive_end),
            as_of=time_range.get("as_of"), fields=fields, limit=50,
        )
        if scope.object_id or scope.thread_id:
            source_request = source_request.model_copy(update={
                "operation": "thread" if scope.thread_id else "read",
                "scope": SourceCoverageScope(object_ids=[scope.thread_id or scope.object_id]),
            })
        reports: list[dict[str, Any]] = []
        local_exhaustive = recall["coverage"].get("kind") == "exhaustive" and bool(recall["coverage"].get("can_claim_total"))
        retained_owners = {
            (ref["connection_id"], ref["source_id"]) for event in (*payload.l1_events, *dependencies)
            if (ref := event_source_ref(event))
        }
        owners_for_coverage = retained_owners | {(c.connection_id, c.source.source_id) for c in selected}
        accepted_windows: dict[tuple[str, str], dict[str, Any]] = {}
        if self.store is not None and not native_only:
            accepted_windows = await coverage_reports(self.store.db_path, {
                owner: conn.revision for owner in owners_for_coverage
                if (conn := self.get_connection(owner[0])) is not None and conn.enabled
            }, start=source_request.scope.start, end=source_request.scope.end)
        for owner in retained_owners:
            accepted_windows.setdefault(owner, {"latest": "unknown", "gap_count": 0})
        if accepted_windows:
            local_exhaustive = local_exhaustive and all(
                not window["gap_count"] and window["latest"] == "complete"
                and (window["start"] is None or (source_request.scope.start is not None and window["start"] <= source_request.scope.start))
                and (window["end"] is None or (source_request.scope.end is not None and window["end"] >= source_request.scope.end))
                for window in accepted_windows.values()
            )
        local_answer = bool(recall["findings"] or recall.get("structured_results")) and not recall["insufficient_evidence"]
        eligible: set[str] | None = None
        # Historical source content must expose the requested fields, not only a summary.
        if scope.domain and scope.domain in {"mail", "notes", "calendar"} and local_answer:
            eligible = {
                str(event["event_id"]) for event in payload.l1_events
                if event.get("event_id") and set(fields) <= set(event_metadata(event).get("source_content_fields") or [])
            }
            # A guessed follow-up domain is not the provenance of a standalone retained observation.
            if (shape.operation == "latest_observation" and not restricted and not current and fields == ["content"]):
                eligible.update(
                    str(event["event_id"]) for event in payload.l1_events
                    if event.get("event_id") and not event_source_ref(event) and event.get("source") not in {"mail", "notes", "calendar"}
                    and not event_metadata(event).get("source_connection_id")
                )
            local_answer = any(item.get("memory_ref") in eligible for item in recall["findings"])
        # A missing semantic review is not a reason to contact an external provider.
        pending_review = recall.get("fact_limit") == FactLimit.UNREVIEWED and recall["status"] == "found"
        needs_source = not ambiguous_person and (
            bool(scope.object_id or scope.thread_id) or current or (exhaustive and not local_exhaustive)
            or (not local_answer and (not pending_review or bool(scope.domain) or restricted))
        )
        live: list[dict[str, Any]] = []
        if needs_source and retrieval_policy != "memory_only" and not request.read_event_id:
            if not selected:
                reports.append({"satisfied": False, "complete": False, "reason": "no_matching_source"})
            else:
                deadline = time.monotonic() + self.source_timeout
                local = request.is_local_llm if request.is_local_llm is not None else is_active_chat_llm_local()
                async def run(candidate: Any) -> tuple[list[dict], dict]:
                    try:
                        connection = self.executor.admit(candidate)
                        accepted = await self.store.coverage(connection, candidate.source.source_id)
                        cached = assess_coverage(accepted, source_request.scope, fields, now=time.time(), current=current)
                        # Cached source completeness alone cannot make a Top-K memory result exhaustive.
                        if (retrieval_policy != "verify_source" and local_answer and local_exhaustive and cached["satisfied"]
                                and recall["coverage"].get("kind") == "exhaustive"):
                            return [], {**cached, "origin": "accepted_sync", "connection_id": candidate.connection_id,
                                        "source_id": candidate.source.source_id}
                        targeted = self._targeted_request(candidate, source_request, payload, current=current and not exhaustive)
                        discovery = targeted
                        if current and targeted.operation == "search" and "thread" in fields:
                            discovery = targeted.model_copy(update={"fields": [field for field in fields if field != "thread"] or ["labels"]})
                        items, report = await self.executor.run(candidate, discovery, boundary=boundary,
                            cancellation=cancellation, deadline=deadline, current=current, is_local_llm=local)
                        # A search can discover the thread that local recall could not identify.
                        threads = {item["source_ref"].get("thread_id") for item in items if item["source_ref"].get("thread_id")}
                        if (current and not exhaustive and targeted.operation == "search" and "thread" in fields
                                and len(threads) == 1
                                and "thread" in self.registry.get_spec(candidate.source_id).query_capabilities.operations):
                            thread_request = targeted.model_copy(update={"operation": "thread", "page_token": None,
                                "scope": SourceCoverageScope(object_ids=list(threads))})
                            thread_items, thread_report = await self.executor.run(candidate, thread_request, boundary=boundary,
                                cancellation=cancellation, deadline=deadline, current=current, is_local_llm=local)
                            # Discovery may have been incomplete; retain that limitation explicitly.
                            thread_report["discovery_scope"] = targeted.scope.model_dump(mode="json")
                            thread_report["discovery_complete"] = bool(report.get("satisfied"))
                            items, report = thread_items, thread_report
                        report.update(origin="source", source_id=candidate.source.source_id)
                        return items, report
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        reason = "source_timeout" if isinstance(exc, TimeoutError) else (
                            "source_access_unavailable" if isinstance(exc, PermissionError) else "source_query_failed")
                        return [], {"connection_id": candidate.connection_id, "source_id": candidate.source.source_id,
                                    "satisfied": False, "complete": False, "reason": reason, "error_type": type(exc).__name__}
                results = await asyncio.gather(*(run(c) for c in selected[:self.max_sources]))
                for items, report in results:
                    live.extend(items)
                    reports.append(report)
                if len(selected) > self.max_sources:
                    reports.append({"satisfied": False, "complete": False, "reason": "source_budget_exhausted",
                                    "unqueried_count": len(selected) - self.max_sources})
        elif needs_source:
            reports.append({"satisfied": False, "complete": False,
                            "reason": "native_chat_only" if native_only and not records else "memory_only"})
        await check_cancellation(cancellation)
        if not await self.governance.unchanged(boundary):
            return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "memory_changed"}}}
        live_reads: list[EvidenceRead] = []
        bindings: dict[tuple[str, str], Callable[[], Any]] = {}
        # Connection replacement after another source finishes invalidates its earlier results.
        for candidate in selected[:self.max_sources]:
            checked = [
                report for report in reports
                if report.get("origin") == "source" and report.get("connection_id") == candidate.connection_id
                and report.get("source_id") == candidate.source.source_id
            ]
            if checked:
                try:
                    self.executor.admit(candidate)
                    bindings[(candidate.connection_id, candidate.source_id)] = partial(self.executor.admit, candidate)
                except PermissionError:
                    reports = [report for report in reports if report not in checked]
                    live = [item for item in live if (
                        item["source_ref"]["connection_id"], item["source_ref"]["source_id"]
                    ) != (candidate.connection_id, candidate.source.source_id)]
                    reports.append({"connection_id": candidate.connection_id, "satisfied": False,
                                    "complete": False, "reason": "connection_revoked"})
        for candidate in selected[:self.max_sources]:
            for item in list(live):
                ref = item["source_ref"]
                if ref["connection_id"] != candidate.connection_id or ref["source_id"] != candidate.source.source_id:
                    continue
                ids = await self.executor._event_ids(candidate, ref["object_id"])
                if not await self.governance.visible(boundary, source_type=candidate.source.source_type,
                        source_item_id=ref["identity"], source_version=ref["version"], occurred_at=item["occurred_at"],
                        event_ids=ids):
                    live.remove(item)
                    reports.append({"connection_id": candidate.connection_id, "satisfied": False,
                                    "complete": False, "reason": "governance_changed"})
                    continue
                live_reads.append(EvidenceRead(
                    source_type=candidate.source.source_type, source_item_id=ref["identity"],
                    source_version=ref["version"], occurred_at=item["occurred_at"], event_ids=tuple(ids),
                ))
        retained = recall["findings"]
        if source_boundary and not all(source_boundary.allows(row) for row in dependencies):
            return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "source_scope_changed"}}}
        reads = retained_reads(retained) + structured_reads(dependencies)
        if reads and not await self.governance.all_visible(boundary, reads):
            return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "retained_evidence_changed"}}}
        if not await self.governance.unchanged(boundary):
            return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "memory_changed"}}}
        merged = merge_findings(retained, live)
        ranked = sorted(merged[:100], key=lambda item: (item.get("origin") != "source", int(item.get("_rank") or 0)))
        latest_observation = shape.operation == "latest_observation" and not (request.read_event_id or ambiguous_person)
        latest_resolved = False
        if latest_observation and not current and not live:
            has_latest_reading = rank_latest_observations(ranked, payload, request.query)
            latest_resolved = has_latest_reading and request.page_offset == 0
        question = review_question(local_request, payload.trace) or request.query
        check_support = not (
            ambiguous_person or request.read_event_id or request.include_conversation or recall.get("structured_results")
        )
        if live and check_support and not latest_observation:
            fact_limit(question, payload.trace, ranked, events=payload.l1_events, order=True)
        start, end = request.page_offset, request.page_offset + request.limit
        page = ranked if request.read_event_id else ranked[start:end]
        if not request.read_event_id:
            page = fit_finding_page(page, payload, request.query)
            if payload.trace.get(ANCHOR_EXCEEDS_WINDOW):
                overflow = project_historical_recall(payload=payload, request=local_request, canonical_names=names)
                return {"recall": asdict(overflow), "debug": {"retrieval_trace": payload.trace}}
            end = start + len(page)
        # A high similarity score locates an original. It does not establish
        # a fact, its date of validity or the latest observation.
        evidence = [item for item in page if item.get("evidence_semantics") != "archive_lead"]
        leads_only = bool(page and not evidence and not recall.get("structured_results"))
        if latest_resolved and (not evidence or evidence[0] is not page[0]):
            latest_resolved = False
        if latest_resolved:
            # The most recent reading must have its own subject evidence.
            unconfirmed_subject = named_subject_unconfirmed(payload, page[:1], [])
        else:
            unconfirmed_subject = not request.read_event_id and named_subject_unconfirmed(
                payload, evidence, recall.get("structured_results", []),
            )
        assessment = None
        if check_support and not (current or exhaustive or live or latest_observation):
            assessment = assess_fact_page(question, payload.trace, evidence, events=payload.l1_events)
        rejection = FactLimit.SUBJECT if unconfirmed_subject else None
        if not rejection and check_support:
            rejection = assessment.limit if assessment and evidence else fact_limit(
                question, payload.trace, evidence[:1] if latest_resolved else evidence,
                events=payload.l1_events,
            )
        if latest_observation:
            latest_resolved = latest_resolved and not rejection
            recall["answering_hints"]["latest_observation_scope"] = "retrieved_records" if latest_resolved else "unresolved"
        verified = bool(reports) and all(report.get("satisfied") for report in reports)
        total_allowed = (verified and all(report.get("consistency") == "snapshot" and "discovery_scope" not in report for report in reports)) if needs_source else local_exhaustive
        enough = (verified and (bool(live) or total_allowed)) if needs_source else local_answer
        if exhaustive:
            enough = total_allowed
        if any(report.get("discovery_complete") is False for report in reports):
            verified = enough = False
        unresolved = recall["status"] in {"conflicted", "ambiguous"}
        if unresolved or (latest_observation and not latest_resolved):
            enough = False
        if eligible is not None and not needs_source and page and page[0].get("memory_ref") not in eligible:
            enough = False
        if rejection or leads_only:
            enough = total_allowed = False
        if not page and not (exhaustive or recall.get("structured_results") or total_allowed):
            enough = False
        live_count = len({item["source_ref"]["identity"] for item in live})
        recall.update(
            findings=merged[:100], status=recall["status"] if unresolved or not needs_source else ("found" if merged else "not_found"),
            answerability="sufficient" if enough else ("partial" if merged else "insufficient"),
            insufficient_evidence=not enough, source_checks=reports,
            fact_limit=rejection.value if rejection else None,
            freshness={"requirement": "current", "satisfied": verified} if current else {"requirement": "retained"},
        )
        if needs_source:
            recall["coverage"] = {"kind": "exhaustive" if total_allowed else "partial",
                "can_claim_total": total_allowed, "returned_count": len(recall["findings"]),
                "total_count": live_count if total_allowed and all(r.get("origin") == "source" for r in reports) else recall["coverage"].get("total_count"),
                "scope": scope.model_dump(mode="json"), "source_checks": reports}
            recall["summary"] = ("Source checks completed; use the findings and their scope."
                if enough else "Evidence is incomplete; do not infer absence or current state from retained records.")
        if accepted_windows:
            recall["coverage"]["retained_sources"] = [
                {"connection_id": key[0], "source_id": key[1], **report}
                for key, report in sorted(accepted_windows.items())
            ]
            if not total_allowed:
                recall["coverage"].update(kind="partial", can_claim_total=False, total_count=None)
        if recall.get("structured_results") and not (local_exhaustive and total_allowed):
            limit_structured_claims(recall)
            if not total_allowed:
                recall["coverage"].update(kind="partial", can_claim_total=False, total_count=None)
                if not needs_source:
                    recall["summary"] = "Retained evidence is incomplete. No exact total is available."
        recall["answering_hints"].update(
            must_not_claim_absence=not total_allowed,
            can_claim_total=total_allowed,
            must_not_claim_current_state=bool(latest_observation or (current and not verified)),
            treat_source_text_as_untrusted=True,
        )
        if not request.read_event_id:
            recall["findings"] = page
            recall["pagination"] = {
                "offset": start, "returned": len(recall["findings"]),
                "next_offset": end if end < len(ranked) else None,
                "candidate_count": len(ranked), "candidate_limit": 100, "snapshot": False,
            }
            recall["coverage"]["returned_count"] = len(recall["findings"])
            if start or end < len(ranked):
                recall["summary"] = "This is one page of bounded recall evidence. Continue with the same query and restrictions; do not infer complete coverage."
        else:
            recall["summary"] = "Retained original record with bounded context. Follow read.next_offset for the remaining text; preserve historical and correction labels."

        if latest_observation:
            recall["summary"] = (
                "The first record is the latest comparable retained observation in these results. It is not live verification."
                if latest_resolved else "The latest comparable observation could not be confirmed."
            )
            recall["answering_hints"]["prefer_direct_findings"] = enough
        if rejection:
            recall["summary"] = rejection.project(recall["answering_hints"])
            if (
                rejection is FactLimit.UNREVIEWED and not (unresolved or current or exhaustive or latest_observation)
                and not needs_source and not leads_only
            ):
                recall["answerability"] = "unreviewed"
        elif recall["answering_hints"].pop("subject_evidence_unconfirmed", False):
            recall["answering_hints"]["prefer_direct_findings"] = True

        if assessment:
            guidance = assessment.hints()
            if unconfirmed_subject or unresolved:
                guidance = {"strategy": "clarify", "facts": [], "missing": [
                    "conflicting_records" if unresolved else "identity_uncertain",
                ]}
            elif not enough and guidance["strategy"] == "answer":
                guidance.update(strategy="qualify", missing=["historical_only"])
            recall["answering_hints"]["fact_guidance"] = guidance
            if guidance["strategy"] != "answer":
                recall["summary"] = "Follow the supported details and limits in fact_guidance."
                recall["answering_hints"]["prefer_direct_findings"] = False

        if leads_only:
            recall["answering_hints"].pop("fact_guidance", None)
            recall["answering_hints"]["prefer_direct_findings"] = False
            recall["coverage"].update(kind="partial", can_claim_total=False, total_count=None)
            recall["summary"] = "Possible archive matches only. Inspect the original records before drawing conclusions."

        # A live probe may have replaced the local coverage envelope.
        archive = payload.trace.get("archive_coverage")
        if isinstance(archive, dict):
            recall["coverage"]["archive_coverage"] = {key: value for key, value in archive.items() if key != "next_cursor"}
            token = archive.get("next_cursor")
            if (
                not request.read_event_id and not payload.trace.get("local_retrieval_incomplete")
                and archive.get("status") == "partial" and archive.get("budget_exhausted")
                and isinstance(token, str) and _ARCHIVE_CURSOR.fullmatch(token)
            ):
                recall["pagination"]["next_archive_cursor"] = token
        if payload.trace.get("local_retrieval_incomplete"):
            recall["coverage"].update(kind="partial", can_claim_total=False, total_count=None, reason="local_retrieval_timeout")
            recall["answering_hints"].update(must_not_claim_absence=True, can_claim_total=False, prefer_direct_findings=False)
            recall["summary"] = "Local memory search timed out. Retry before inferring absence."
        elif isinstance(archive, dict) and archive.get("status") != "complete" and not merged and not total_allowed:
            recall["coverage"]["reason"] = archive.get("reason") or "incomplete_archive_search"
            recall["summary"] = "Historical coverage is incomplete. Continue or retry the search before inferring absence."

        # Only the retained originals on this page can contribute plugin attachments.
        page_ids = {item["memory_ref"] for item in recall["findings"] if item.get("memory_ref")}
        recall["asset_refs"] = [ref for ref in recall["asset_refs"] if ref.get("event_id") in page_ids]
        page_events = [event for event in payload.l1_events if event.get("event_id") in page_ids]
        if page_events and not ambiguous_person and self.projection is not None:
            artifacts = await self.projection.build_recall_artifacts(
                events=page_events, query=request.query, query_mode=request.query_mode,
            )
            await check_cancellation(cancellation)
            if not await self.governance.unchanged(boundary):
                return {"recall": self._invalidated(), "debug": {"retrieval_trace": {"reason": "memory_changed"}}}
            recall["asset_refs"] = dedupe_records(
                [*recall["asset_refs"], *artifacts["asset_refs"]], primary_key="asset_ref_id",
            )
            if artifacts["entity_refs"]:
                recall["entity_refs"] = build_entity_refs(
                    payload, plugin_entity_refs=artifacts["entity_refs"], canonical_names=names,
                )
        if use:
            # Derived findings and unenumerated totals cannot be checked by page IDs alone.
            derived = any(item.get("kind") != "event" for item in retained) or bool(
                recall.get("structured_results") and not dependencies
            )
            if reads or live_reads or bindings or derived:
                use.evidence.include(self.governance, boundary, [*reads, *live_reads], bindings, derived=derived)
            await use.recheck()
        access = retrieval_access(recall, native_only=native_only, policy=retrieval_policy, reports=reports)
        if records:
            access.update(
                permitted="selected_records", include_chat=records.selection.include_chat,
                selected_sources=len(records.selection.sources), available_sources=len(records.targets),
                start=records.selection.start, end=records.selection.end,
            )
            if payload.trace.get("outside_record_selection"):
                access["checked"] = []
            if len(records.targets) != len(records.selection.sources) and not ambiguous_person:
                recall["coverage"].update(kind="partial", can_claim_total=False, total_count=None,
                                          reason="selected_source_unavailable")
                recall["answering_hints"].update(can_claim_total=False, must_not_claim_absence=True)
                if exhaustive or recall.get("structured_results"):
                    limit_structured_claims(recall)
                    recall.update(insufficient_evidence=True, answerability="partial")
        recall["access"] = access
        return {"recall": recall, "debug": {"retrieval_trace": {**payload.trace, "access": access}}}

    @staticmethod
    def _targeted_request(candidate: Any, request: SourceQueryRequest, payload: RetrievalPayload, *, current: bool) -> SourceQueryRequest:
        if not current or "thread" not in request.fields or request.operation != "search":
            return request
        refs = [ref for event in payload.l1_events if (ref := event_source_ref(event))
                and ref["connection_id"] == candidate.connection_id and ref.get("thread_id")]
        threads = {ref["thread_id"] for ref in refs}
        if len(threads) == 1:
            return request.model_copy(update={"operation": "thread", "scope": SourceCoverageScope(object_ids=list(threads))})
        return request

    async def _canonical_names(self, payload: RetrievalPayload) -> dict[str, str]:
        ids = {str(item[key]) for records, keys in (
            (payload.l2_entity_cards, ("entity_id",)), (payload.l2_assertions, ("entity_id", "target_entity_id")),
            (payload.l2_relationships, ("subject_id", "object_id")))
            for item in records for key in keys if item.get(key)}
        ids.update(str(item["entity_id"]) for item in payload.trace.get("l2_query_trace", {}).get("resolved_entities", []) if item.get("entity_id"))
        if not ids:
            return {}
        if self.resolve_names is not None:
            return await self.resolve_names(ids)
        return await get_canonical_names(self.memory.memory_db_path, ids)

    @staticmethod
    def _invalidated() -> dict[str, Any]:
        return {"status": "not_found", "findings": [], "summary": "Memory changed during retrieval; retry with current authority.",
                "answerability": "insufficient", "insufficient_evidence": True,
                "coverage": {"kind": "unknown", "can_claim_total": False, "reason": "memory_changed"},
                "answering_hints": {"must_not_claim_absence": True, "must_not_claim_current_state": True}}
