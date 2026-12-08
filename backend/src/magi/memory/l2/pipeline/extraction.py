"""L2 extraction orchestration flow."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from magi.memory.l2.pipeline.model_window import projection_model_window
from magi.memory.l2.pipeline.claim_persistence import ClaimWriter
from magi.memory.l2.pipeline.context import ProjectionContext
from magi.memory.l2.pipeline.entities.helpers import EntityEvidence
from magi.memory.l2.pipeline.entities.resolution import EntityResolver
from magi.memory.l2.pipeline.entities.side_effects import EntityLinks
from magi.memory.l2.pipeline.persistence import ProjectionWriter
from magi.memory.l2.pipeline.projection_flow import ClaimMaterializer
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues
from magi.memory.l2.pipeline.validation.structured_entity_hints import StructuredEntityHints
from magi.memory.l2.pipeline.validation.structured_facet_hints import StructuredFacetHints
from magi.memory.l2.pipeline.validation.structured_graph_hints import StructuredGraphHints

from ....core.logger import get_logger
from ...event_contracts import MemoryEvent
from ...evidence import (
    EvidenceClassification,
    PolicyDecision,
    classify_event_evidence,
    resolve_l2_extraction_policy,
)
from ..model_egress import bind_recipient, extraction_policy, prepare_window, review_source_metadata
from ..extraction_profiles import resolve_extraction_profile
from ..models import (
    L2BatchEvent,
    L2BatchJob,
    L2EventWindow,
    L2EventWindowSummary,
    L2ProjectionLease,
    ResolvedEntityMention,
)
from ..storage.utils import normalize_event_ids
from .claim_grounding import ground_phase1_fact_claims
from .external_dialogue_grounding import ground_phase1_external_dialogue_refs
from .extraction_contracts import (
    L2ExtractionEventDecision,
    L2ExtractionPlan,
    _Phase1ExtractionFlow,
    _PreparedExtractionBatch,
)
from .history_markdown import HISTORY_DOCUMENT_EVENT_TYPE

logger = get_logger("magi.memory.l2.pipeline")


def event_allows_llm_extraction(event: Any) -> bool:
    """Whether an event may drive model extraction.

    A source can set ``allow_llm_extraction=False`` (carried in ``metadata_json``) to run
    in "structured-only" mode: deterministic direct-writes still happen, but the LLM
    extractor is skipped. A missing key defaults to True (full extraction).
    """
    metadata = getattr(event, "metadata_json", None) or {}
    return bool(metadata.get("allow_llm_extraction", True))


async def resolve_llm_extraction(event: Any, counter: Any) -> bool:
    """Final per-event LLM-extraction decision: P4 override, then P1 flag + P2 gate.

    - P4: a per-event ``promotion_override`` (metadata_json) is the escape hatch —
      ``force_full`` runs full extraction and ``force_structured_only`` skips it,
      either way beating both P1 and P2. An unknown value is ignored.
    - P1: if ``allow_llm_extraction`` is False -> structured-only (skip LLM).
    - P2: a source declaring ``promotion_threshold`` (metadata_json) + a per-event
      ``promotion_key`` runs structured-only until the key has been seen >= threshold
      times, then is promoted to full extraction (and stays promoted).
    No counter or no frequency policy -> falls back to the P1 flag.
    """
    metadata = getattr(event, "metadata_json", None) or {}
    override = str(metadata.get("promotion_override") or "").strip()
    if override == "force_full":
        return True
    if override == "force_structured_only":
        return False
    if not event_allows_llm_extraction(event):
        return False
    threshold = int(metadata.get("promotion_threshold") or 0)
    key = str(metadata.get("promotion_key") or "").strip()
    if threshold <= 0 or not key or counter is None:
        return True
    source_type = str(getattr(event, "source", "") or "")
    event_id = str(getattr(event, "event_id", "") or "")
    _count, promoted = await counter.bump(source_type, key, event_id, threshold=threshold)
    return bool(promoted)


def resolve_extraction_events(
    events: Sequence[MemoryEvent], pinned_by_id: dict[str, str]
) -> list[L2BatchEvent]:
    """Bind each event to one frozen body without rewriting its raw L1 row.

    Imported documents already own their complete normalized body. Other events
    prefer their capture-time payload; absent or empty payloads use row content.
    """
    resolved: list[L2BatchEvent] = []
    for event in events:
        payload = event.to_dict()
        pinned = pinned_by_id.get(event.event_id)
        if pinned and event.event_type != HISTORY_DOCUMENT_EVENT_TYPE:
            payload["metadata_json"] = review_source_metadata(extraction_policy(), payload)
            payload["content"] = pinned
            payload["content_source"] = "pinned_payload"
        resolved.append(L2BatchEvent.from_dict(payload))
    return resolved


def _l2_extraction_skip_result(
    *,
    skip_reason: str,
    evidence_class: str | None,
) -> dict[str, Any]:
    return {
        "relation_count": 0,
        "assertion_count": 0,
        "touched_entity_ids": [],
        "touched_place_ids": [],
        "touched_topic_keys": [],
        "skipped": True,
        "skip_reason": skip_reason,
        "evidence_class": evidence_class,
        "contradiction_hint_count": 0,
    }


def _policy_requires_extraction_context(policy: PolicyDecision) -> bool:
    return (
        policy.allow_entity_extraction or policy.allow_assertion_write or policy.allow_graph_write
    )


def _structured_only_result(batch: _PreparedExtractionBatch) -> dict[str, Any]:
    return {
        "relation_count": batch.direct_write_count,
        "assertion_count": 0,
        "touched_entity_ids": [],
        "touched_place_ids": [],
        "touched_topic_keys": [],
        "snapshot_refresh_entity_ids": [],
        "skipped": False,
        "evidence_class": batch.classification.evidence_class,
        "profile_id": batch.extraction_profile.profile_id,
        "mention_count": 0,
        "direct_write_count": batch.direct_write_count,
        "graph_candidate_count": 0,
        "materialization_count": 0,
        "rejected_graph_candidate_count": 0,
        "contradiction_hint_count": 0,
        "structured_only": True,
    }


def _empty_phase1_result_payload(
    batch: _PreparedExtractionBatch,
    phase1_flow: _Phase1ExtractionFlow,
) -> dict[str, Any]:
    return {
        "relation_count": batch.direct_write_count,
        "assertion_count": 0,
        "touched_entity_ids": [],
        "touched_place_ids": [],
        "touched_topic_keys": [],
        "snapshot_refresh_entity_ids": [],
        "skipped": False,
        "evidence_class": batch.classification.evidence_class,
        "profile_id": batch.extraction_profile.profile_id,
        "mention_count": len(phase1_flow.phase1_result.entities),
        "direct_write_count": batch.direct_write_count,
        "graph_candidate_count": 0,
        "materialization_count": 0,
        "rejected_graph_candidate_count": 0,
        "contradiction_hint_count": 0,
        "degraded_stages": list(phase1_flow.phase1_result.diagnostics.get("degraded_stages", [])),
    }


def _prepared_extraction_batch(
    *,
    job: L2BatchJob,
    event: MemoryEvent,
    classification: EvidenceClassification,
    policy: PolicyDecision,
    eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
    batch_event_ids: list[str],
    context_messages: list[dict[str, Any]],
    history_contexts: list[dict[str, Any]],
    extraction_profile: Any,
    self_entity_id: str | None,
    event_window: L2EventWindow,
    existing_entities: list[dict[str, Any]],
    catalog_name_index: dict[str, Any],
    direct_write_candidates: list[dict[str, Any]],
    direct_write_count: int,
) -> _PreparedExtractionBatch:
    return _PreparedExtractionBatch(
        attempt_key=job.attempt_key,
        batch_key=job.bucket_key,
        projection_leases=list(job.projection_leases),
        stored_event=event,
        classification=classification,
        policy=policy,
        eligible_events=eligible_events,
        batch_event_ids=batch_event_ids,
        context_messages=context_messages,
        history_contexts=history_contexts,
        extraction_profile=extraction_profile,
        self_entity_id=self_entity_id,
        event_window=event_window,
        focal_subject={
            "entity_ref": self_entity_id,
            "entity_type": "user" if self_entity_id else None,
        },
        existing_entities=existing_entities,
        catalog_name_index=catalog_name_index,
        direct_write_candidates=direct_write_candidates,
        direct_write_count=direct_write_count,
    )


def build_l2_extraction_plan(stored_events: list[MemoryEvent]) -> L2ExtractionPlan:
    """Classify a batch and select the write-eligible L2 extraction workset."""
    if not stored_events:
        return L2ExtractionPlan(
            decisions=[],
            eligible_decisions=[],
            primary=None,
            batch_event_ids=[],
            skip_result=_l2_extraction_skip_result(
                skip_reason="empty_batch",
                evidence_class=None,
            ),
        )

    decisions = [
        L2ExtractionEventDecision(
            event=event,
            classification=(classification := classify_event_evidence(event)),
            policy=resolve_l2_extraction_policy(classification),
        )
        for event in stored_events
    ]
    eligible_decisions = [decision for decision in decisions if decision.is_extraction_eligible]
    if not eligible_decisions:
        last_decision = decisions[-1]
        return L2ExtractionPlan(
            decisions=decisions,
            eligible_decisions=[],
            primary=None,
            batch_event_ids=[],
            skip_result=_l2_extraction_skip_result(
                skip_reason=last_decision.policy.skip_reason or "no_eligible_events",
                evidence_class=last_decision.classification.evidence_class,
            ),
        )

    return L2ExtractionPlan(
        decisions=decisions,
        eligible_decisions=eligible_decisions,
        primary=eligible_decisions[-1],
        batch_event_ids=normalize_event_ids(
            [decision.event.event_id for decision in eligible_decisions]
        ),
        skip_result=None,
    )


@dataclass(eq=False)
class BatchExtractor:
    """Run the end-to-end L2 extraction and deterministic projection flow."""

    claims: ClaimWriter
    context: ProjectionContext
    entities: EntityResolver
    entity_evidence: EntityEvidence
    entity_hints: StructuredEntityHints
    facet_hints: StructuredFacetHints
    graph_hints: StructuredGraphHints
    links: EntityLinks
    materializer: ClaimMaterializer
    persistence: ProjectionWriter
    state: PipelineState
    values: ProjectionValues

    async def _fetch_pinned_payloads(self, event_ids: Any) -> dict[str, str]:
        """Load frozen bodies once; storage failures must retry the extraction."""
        ids = [e for e in (event_ids or []) if e]
        if not ids:
            return {}
        l1 = self.state.l1_store
        if l1 is None:
            return {}
        return await l1.get_pinned_payloads(ids)

    async def extract_and_persist(self, job: L2BatchJob) -> dict[str, Any]:
        with bind_recipient(self.state.llm_service):
            return await self._extract_for_recipient(job)

    async def _extract_for_recipient(self, job: L2BatchJob) -> dict[str, Any]:
        if self.state.cognition_store is None:
            return {
                "relation_count": 0,
                "assertion_count": 0,
                "touched_entity_ids": [],
                "touched_place_ids": [],
                "touched_topic_keys": [],
                "skipped": True,
            }

        stored_events = await self.context.load_batch_events(job)
        extraction_plan = build_l2_extraction_plan(stored_events)
        self._record_extraction_decisions(extraction_plan)

        if extraction_plan.skip_result is not None:
            skip_reason = str(extraction_plan.skip_result.get("skip_reason") or "")
            if skip_reason:
                self.values.increment_bucket(self.state.stats.skip_by_reason, skip_reason)
            await self.links.replace_event_entity_links_with_empty(job.projection_leases)
            return extraction_plan.skip_result

        primary_decision = extraction_plan.primary
        if primary_decision is None:  # pragma: no cover - defensive guard
            await self.links.replace_event_entity_links_with_empty(job.projection_leases)
            return _l2_extraction_skip_result(
                skip_reason="no_eligible_events",
                evidence_class=None,
            )
        policy_skip = self._policy_skip_result(primary_decision)
        if policy_skip is not None:
            await self.links.replace_event_entity_links_with_empty(job.projection_leases)
            return policy_skip

        batch = await self._prepare_extraction_batch(
            extraction_plan,
            primary_decision,
            job=job,
        )
        structured_only_result = await self._maybe_structured_only(batch)
        if structured_only_result is not None:
            await self.links.replace_event_entity_links_with_empty(batch.projection_leases)
            return structured_only_result

        phase1_flow = await self._run_phase1_extraction(batch)
        await self.claims.assert_current_projection_attempt(batch)
        await self._persist_phase1_outputs(batch, phase1_flow)
        if not phase1_flow.phase1_result.has_content:
            return await self._empty_phase1_result(batch, phase1_flow)

        return await self.materializer.run_projection_flow(batch, phase1_flow)

    def _record_extraction_decisions(self, extraction_plan: L2ExtractionPlan) -> None:
        self.state.stats.events_evaluated += len(extraction_plan.decisions)
        self.state.stats.events_eligible += len(extraction_plan.eligible_decisions)
        for decision in extraction_plan.decisions:
            if not decision.is_extraction_eligible:
                self.values.increment_bucket(self.state.stats.eligibility_by_reason, decision.policy.skip_reason or "policy_ineligible")
            event = decision.event
            classification = decision.classification
            policy = decision.policy
            self.values.increment_bucket(
                self.state.stats.extract_by_evidence_class,
                classification.evidence_class,
            )
            logger.debug(
                "L2 evidence classified",
                event_id=event.event_id,
                evidence_class=classification.evidence_class,
                grounding_type=classification.grounding_type,
                semantic_owner=classification.semantic_owner,
                originality_type=classification.originality_type,
                source_event_ids=classification.source_event_ids,
            )
            logger.debug(
                "L2 policy resolved",
                event_id=event.event_id,
                evidence_class=classification.evidence_class,
                allow_entity_extraction=policy.allow_entity_extraction,
                allow_graph_write=policy.allow_graph_write,
                allow_assertion_write=policy.allow_assertion_write,
                allow_snapshot_impact=policy.allow_snapshot_impact,
                graph_scope=policy.graph_scope,
                skip_reason=policy.skip_reason,
            )

    def _policy_skip_result(
        self,
        primary_decision: L2ExtractionEventDecision,
    ) -> dict[str, Any] | None:
        policy = primary_decision.policy
        if primary_decision.is_extraction_eligible:
            return None
        if policy.skip_reason:
            self.values.increment_bucket(self.state.stats.skip_by_reason, policy.skip_reason)
        return _l2_extraction_skip_result(
            skip_reason=policy.skip_reason,
            evidence_class=primary_decision.classification.evidence_class,
        )

    async def _prepare_extraction_batch(
        self,
        extraction_plan: L2ExtractionPlan,
        primary_decision: L2ExtractionEventDecision,
        *,
        job: L2BatchJob,
    ) -> _PreparedExtractionBatch:
        event, policy = primary_decision.event, primary_decision.policy
        eligible_events = self._eligible_event_tuples(extraction_plan)
        batch_event_ids = extraction_plan.batch_event_ids
        egress = extraction_policy()
        promoted_events = []
        for item in eligible_events:
            candidate = item[0]
            if egress.allows(candidate.to_dict()) and await resolve_llm_extraction(candidate, self.state.promotion_counter):
                promoted_events.append(item)
        pinned_by_id = await self._fetch_pinned_payloads([item[0].event_id for item in promoted_events])
        admitted_events = []
        for item in promoted_events:
            candidate = item[0]
            pinned = pinned_by_id.get(candidate.event_id)
            if pinned and candidate.event_type != HISTORY_DOCUMENT_EVENT_TYPE:
                if not egress.allows({**candidate.to_dict(), "content": pinned}):
                    continue
            admitted_events.append(item)
        self.state.stats.events_model_admitted += len(admitted_events)
        if admitted_events:
            event, classification, policy = admitted_events[-1]
            context_messages, history_contexts = await self._load_batch_contexts(
                event, policy, admitted_events, batch_event_ids,
            )
        else:
            classification = primary_decision.classification
            context_messages, history_contexts = [], []
        extraction_profile = self._resolve_batch_extraction_profile(event)
        self_entity_id = self.entity_evidence.resolve_self_entity_id(event)
        event_window = await self._build_extraction_event_window(
            event=event,
            eligible_events=admitted_events,
            context_messages=context_messages,
            history_contexts=history_contexts,
            pinned_by_id=pinned_by_id,
        )
        existing_entities = await self._load_batch_existing_entities(
            eligible_events,
            event_window=event_window,
            projection_leases=list(job.projection_leases),
        )
        catalog_name_index = await self.entity_evidence.build_catalog_name_index()
        direct_write_candidates, direct_write_count = await self._prepare_direct_graph_writes(
            eligible_events=eligible_events,
            catalog_name_index=catalog_name_index,
            projection_leases=list(job.projection_leases),
        )
        return _prepared_extraction_batch(
            job=job,
            event=event,
            classification=classification,
            policy=policy,
            eligible_events=eligible_events,
            batch_event_ids=batch_event_ids,
            context_messages=context_messages,
            history_contexts=history_contexts,
            extraction_profile=extraction_profile,
            self_entity_id=self_entity_id,
            event_window=event_window,
            existing_entities=existing_entities,
            catalog_name_index=catalog_name_index,
            direct_write_candidates=direct_write_candidates,
            direct_write_count=direct_write_count,
        )

    def _eligible_event_tuples(
        self,
        extraction_plan: L2ExtractionPlan,
    ) -> list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]]:
        return [
            (decision.event, decision.classification, decision.policy)
            for decision in extraction_plan.eligible_decisions
        ]

    async def _load_batch_contexts(
        self,
        event: MemoryEvent,
        policy: PolicyDecision,
        eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
        batch_event_ids: list[str],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        context_messages = await self._load_batch_context_messages(
            event,
            policy,
            batch_event_ids,
        )
        history_contexts = await self._load_batch_history_contexts(
            event,
            policy,
            eligible_events,
            batch_event_ids,
        )
        return context_messages, history_contexts

    async def _load_batch_context_messages(
        self,
        event: MemoryEvent,
        policy: PolicyDecision,
        batch_event_ids: list[str],
    ) -> list[dict[str, Any]]:
        if not _policy_requires_extraction_context(policy):
            return []
        return await self.context.load_context_messages(event, exclude_event_ids=batch_event_ids)

    async def _load_batch_history_contexts(
        self,
        event: MemoryEvent,
        policy: PolicyDecision,
        eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
        batch_event_ids: list[str],
    ) -> list[dict[str, Any]]:
        if not _policy_requires_extraction_context(policy):
            return []
        return await self.context.load_history_contexts(
            anchor_event=event,
            batch_events=[item[0] for item in eligible_events],
            exclude_event_ids=batch_event_ids,
        )

    def _resolve_batch_extraction_profile(self, event: MemoryEvent) -> Any:
        profile_specs = (
            list(self.state.extraction_profile_provider())
            if self.state.extraction_profile_provider is not None
            else None
        )
        return resolve_extraction_profile(event, plugin_profile_specs=profile_specs)

    async def _build_extraction_event_window(
        self,
        *,
        event: MemoryEvent,
        eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
        context_messages: list[dict[str, Any]],
        history_contexts: list[dict[str, Any]],
        pinned_by_id: dict[str, str],
    ) -> L2EventWindow:
        batch_events = [item[0] for item in eligible_events]
        window = L2EventWindow(
            event_ids=[item.event_id for item in batch_events],
            events=resolve_extraction_events(batch_events, pinned_by_id),
            context_texts=[
                msg.get("content", "") for msg in context_messages if msg.get("content", "").strip()
            ],
            history_contexts=history_contexts,
            summary=L2EventWindowSummary(
                event_count=len(eligible_events),
                session_id=event.session_id,
                user_id=event.user_id,
                history_context_count=len(history_contexts),
            ),
        )

        return prepare_window(window, extraction_policy())

    async def _load_batch_existing_entities(
        self,
        eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
        *,
        event_window: L2EventWindow,
        projection_leases: Sequence[L2ProjectionLease] = (),
    ) -> list[dict[str, Any]]:
        profiles = {
            event.event_id: self._resolve_batch_extraction_profile(event)
            for event, _, _ in eligible_events
        }
        existing_entities: list[dict[str, Any]] = []
        if self.state.entity_catalog is not None:
            for event, _classification, _policy in eligible_events:
                await self.entity_hints.upsert_structured_hint_entities(
                    event, profile=profiles[event.event_id],
                    projection_leases=projection_leases,
                )
            seen_ids: set[str] = set()
            for evidence_event in event_window.events:
                candidates = await self.state.entity_catalog.resolve_query_entities(
                    evidence_event.content, limit=30
                )
                for candidate in candidates:
                    entity_id = str(candidate["entity_id"])
                    if entity_id not in seen_ids:
                        existing_entities.append(candidate)
                        seen_ids.add(entity_id)
            existing_entities = await self.state.entity_catalog.describe_resolution_candidates(existing_entities[:30])
            existing_entities = await self.entity_evidence.enrich_resolution_candidates(
                existing_entities, current_texts=[event.content for event in event_window.events],
            )
        hint_events: Sequence[MemoryEvent | L2BatchEvent] = (
            [event for event, _classification, _policy in eligible_events]
            if extraction_policy().is_local else event_window.events
        )
        for hint_event in hint_events:
            self.entity_hints.inject_structured_entity_hints(
                hint_event, existing_entities, profile=profiles[hint_event.event_id],
            )
        return existing_entities

    async def _prepare_direct_graph_writes(
        self,
        *,
        eligible_events: list[tuple[MemoryEvent, EvidenceClassification, PolicyDecision]],
        catalog_name_index: dict[str, Any],
        projection_leases: list[L2ProjectionLease],
    ) -> tuple[list[dict[str, Any]], int]:
        all_candidates: list[dict[str, Any]] = []
        direct_write_count = 0
        for event, classification, policy in eligible_events:
            profile = self._resolve_batch_extraction_profile(event)
            candidates, _direct_rejected = self.graph_hints.build_structured_graph_candidates(
                event=event,
                profile=profile,
                policy=policy,
                evidence_event_ids=[event.event_id],
                catalog_name_index=catalog_name_index,
                classification=classification,
            )
            direct_write_count += await self.persistence.direct_write_graph_candidates(
                event=event,
                candidates=candidates,
                projection_leases=projection_leases,
            )
            all_candidates.extend(candidates)
        return all_candidates, direct_write_count

    async def _maybe_structured_only(
        self,
        batch: _PreparedExtractionBatch,
    ) -> dict[str, Any] | None:
        facet_count = await self._upsert_structured_facets(batch)
        if batch.event_window.events:
            return None
        logger.info(
            "L2 structured-only mode: skipped model extraction",
            event_id=batch.stored_event.event_id,
            profile_id=batch.extraction_profile.profile_id,
            direct_write_count=batch.direct_write_count,
            facet_count=facet_count,
        )
        return _structured_only_result(batch)

    async def _upsert_structured_facets(self, batch: _PreparedExtractionBatch) -> int:
        written = 0
        for event, _classification, _policy in batch.eligible_events:
            candidates = self.facet_hints.build_structured_facet_candidates(
                event=event, evidence_event_ids=[event.event_id],
            )
            written += await self.persistence.upsert_entity_facets(
                candidates, projection_leases=batch.projection_leases,
            )
        return written

    async def _run_phase1_extraction(
        self,
        batch: _PreparedExtractionBatch,
    ) -> _Phase1ExtractionFlow:
        logger.info(
            "L2 Phase 1 extraction started",
            event_id=batch.stored_event.event_id,
            profile_id=batch.extraction_profile.profile_id,
            context_message_count=len(batch.context_messages),
            history_context_count=len(batch.history_contexts),
            existing_entity_count=len(batch.existing_entities),
        )
        async with projection_model_window():
            phase1_result = await self.state.llm_service.extract_phase1(
                event_window=batch.event_window,
                focal_subject=batch.focal_subject,
                existing_entities=batch.existing_entities,
                context_messages=batch.context_messages,
                extraction_instructions=batch.extraction_profile.extraction_instructions,
            )
        self._ground_phase1_result(batch, phase1_result)
        await self.claims.persist_grounded_phase1_claims(batch, phase1_result)
        profile_signal_object_refs = self.values.collect_profile_signal_object_refs(phase1_result)
        resolved_mentions = await self._resolve_phase1_mentions(
            batch,
            phase1_result,
            profile_signal_object_refs,
        )
        object_refs = await self.claims.persist_grounded_claim_entity_refs(
            batch,
            phase1_result,
            resolved_mentions,
        )
        semantic_routes = await self.claims.route_grounded_phase1_claims(
            batch,
            phase1_result,
            object_refs=object_refs,
        )
        logger.debug(
            "L2 Phase 1 completed",
            event_id=batch.stored_event.event_id,
            entity_count=len(phase1_result.entities),
            fact_claim_count=len(phase1_result.fact_claims),
            resolved_ref_count=len(phase1_result.resolved_refs),
            resolved_mention_count=len(resolved_mentions),
        )
        return _Phase1ExtractionFlow(
            phase1_result=phase1_result,
            resolved_mentions=resolved_mentions,
            profile_signal_object_refs=profile_signal_object_refs,
            semantic_routes=semantic_routes,
            claim_outcomes=[],
        )

    def _ground_phase1_result(
        self, batch: _PreparedExtractionBatch, phase1_result: Any
    ) -> None:
        external_dialogue_stats = ground_phase1_external_dialogue_refs(
            phase1_result,
            batch.event_window,
        )
        if any(external_dialogue_stats.values()):
            logger.info(
                "L2 external dialogue speaker grounding applied",
                event_id=batch.stored_event.event_id,
                **external_dialogue_stats,
            )
        rejected_count = self.values.filter_ungrounded_profile_signal_claims(
            phase1_result,
            batch.event_window.events,
        )
        if rejected_count:
            logger.info(
                "L2 Phase 1 profile signal claims filtered by user evidence",
                event_id=batch.stored_event.event_id,
                rejected_profile_signal_claim_count=rejected_count,
            )
        claim_grounding_stats = ground_phase1_fact_claims(
            phase1_result,
            batch.event_window,
            context_messages=batch.context_messages,
        )
        self.state.stats.claims_grounded += claim_grounding_stats["kept"]
        self.state.stats.claims_rejected += (claim_grounding_stats["rejected"] + rejected_count + int(phase1_result.diagnostics.get("rejected_fact_claim_count", 0)))
        if claim_grounding_stats["rejected"] or claim_grounding_stats["rebound"]:
            logger.info(
                "L2 Phase 1 claim evidence grounding applied",
                event_id=batch.stored_event.event_id,
                **claim_grounding_stats,
            )

    async def _resolve_phase1_mentions(
        self,
        batch: _PreparedExtractionBatch,
        phase1_result: Any,
        profile_signal_object_refs: set[str],
    ) -> list[ResolvedEntityMention]:
        if not batch.policy.allow_entity_extraction:
            return []
        primary_evidence = next(
            event for event in batch.event_window.events
            if event.event_id == batch.stored_event.event_id
        )
        return await self.entities.resolve_phase1_entities(
            primary_evidence,
            phase1_result,
            evidence_event_ids=batch.event_window.event_ids,
            evidence_events=batch.event_window.events,
            allowed_entity_types=batch.extraction_profile.allowed_entity_types,
            profile_signal_object_refs=profile_signal_object_refs,
            projection_leases=batch.projection_leases,
        )

    async def _persist_phase1_outputs(
        self,
        batch: _PreparedExtractionBatch,
        phase1_flow: _Phase1ExtractionFlow,
    ) -> None:
        await self.links.drain_event_entity_link_outbox()
        await self.links.write_event_entity_links(
            event=batch.stored_event,
            batch_event_ids=batch.batch_event_ids,
            resolved_mentions=phase1_flow.resolved_mentions,
            projection_leases=batch.projection_leases,
        )
        await self.claims.assert_current_projection_attempt(batch)
        await self.links.build_entity_semantic_edges(
            event=batch.stored_event,
            resolved_mentions=phase1_flow.resolved_mentions,
            projection_leases=batch.projection_leases,
        )

    async def _empty_phase1_result(
        self,
        batch: _PreparedExtractionBatch,
        phase1_flow: _Phase1ExtractionFlow,
    ) -> dict[str, Any]:
        logger.info(
            "L2 Phase 1 returned empty result, skipping Claim projection",
            event_id=batch.stored_event.event_id,
            profile_id=batch.extraction_profile.profile_id,
            evidence_class=batch.classification.evidence_class,
            direct_write_count=batch.direct_write_count,
        )
        return _empty_phase1_result_payload(batch, phase1_flow)
