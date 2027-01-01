"""Orchestration boundary for persisting grounded Phase 1 Claims."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, cast

import aiosqlite

from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues
from magi.memory.l2.pipeline.validation.graph_resolution import GraphEndpointResolver

from ....core.logger import get_logger
from ....core.sqlite import sqlite_connection_async
from ....utils.calendar_timezone import calendar_timezone_id_from_metadata
from ...event_contracts import MemoryEvent
from ...evidence import EvidenceClassification, classify_event_evidence
from ...evidence.independence import independent_evidence_key
from ...l1.event_store import L1EventStore
from ..claim_spans import ClaimSpan
from ..claim_text import claim_object_is_literal, grounded_reference_surface, load_claim_texts
from ..claims.identity import derive_claim_identity_key
from ..claims.models import (
    ClaimEntityRefInput,
    ClaimEvidenceInput,
    GroundedClaimInput,
    ProjectionOutcomeInput,
)
from ..claims.reprojection_write import apply_occurrence_conflict
from ..entities.identity import resolve_subject_ref
from ..document_policy import is_personal_document
from ..models import L2BatchEvent, L2Phase1FactClaim, ResolvedEntityMention
from ..ontology_aliases import canonicalize_predicate
from ..semantic_routing import (
    ROUTE_CONTRACT_VERSION,
    RouteDisposition,
    SemanticRouteDecision,
    SemanticRouteInput,
    derive_semantic_route,
)
from .claim_evidence import find_claim_evidence_occurrence, grounded_claim_evidence_class
from .extraction_contracts import ClaimProjectionOutcomeDraft, _PreparedExtractionBatch
from .source_time_policy import resolve_event_time_semantics
from .temporal_claims import resolve_claim_temporal_fields

logger = get_logger("magi.memory.l2.pipeline")
EXTRACTOR_CONTRACT_VERSION = 14
EVIDENCE_RULE_VERSION = 3
ENTITY_RESOLUTION_VERSION = 1


def _resolved_grounded_surface_id(
    claim: L2Phase1FactClaim,
    *,
    object_type: str | None,
    resolved_mentions: list[ResolvedEntityMention],
) -> str | None:
    """Bind a grounded source mention to its independently resolved identity.

    The extractor's proposed ID can be rejected and replaced by entity resolution.
    Never repair that ID text or look up an ungrounded name in the global catalog.
    """
    surface = str(claim.object_surface or "").strip().casefold()
    evidence_ids = set(claim.supporting_event_ids) | set(claim.antecedent_event_ids)
    if not surface or not object_type or not evidence_ids:
        return None
    matching_mentions = [
        mention for mention in resolved_mentions
        if mention.entity_type == object_type
        and evidence_ids.intersection(mention.evidence_event_ids)
        and surface in {
            mention.mention_text.strip().casefold(),
            mention.normalized_surface.strip().casefold(),
        }
    ]
    if not matching_mentions or any(not mention.resolved_entity_id for mention in matching_mentions):
        return None
    identities = {mention.resolved_entity_id for mention in matching_mentions}
    return next(iter(identities)) if len(identities) == 1 else None


def _declared_person_binding(
    claim: L2Phase1FactClaim, mentions: list[ResolvedEntityMention], *, role: str,
) -> tuple[bool, str | None]:
    """Override a conflicting catalog proposal only in its own naming event."""
    if (claim.object_type if role == "object" else claim.subject_type) != "person":
        return False, None
    raw_ref = claim.object_ref if role == "object" else claim.subject_ref
    surface = claim.object_surface if role == "object" else claim.subject_surface
    affected = [
        mention for mention in mentions
        if mention.declared_person
        and set(claim.supporting_event_ids).intersection(mention.evidence_event_ids)
    ]
    rejected_names = {mention.rejected_reference_names[raw_ref] for mention in affected
                      if raw_ref in mention.rejected_reference_names}
    if rejected_names:
        # A surface inferred from this very ID is circular. The catalog name of
        # the rejected candidate may still identify a separately mentioned actor.
        if len(rejected_names) == 1:
            old_name = rejected_names.pop()
            if surface == old_name and old_name not in {
                mention.mention_text for mention in affected
            }:
                return True, raw_ref
        return True, None
    matching = {
        mention.resolved_entity_id for mention in affected
        if mention.mention_text == (surface or raw_ref)
    }
    if not matching:
        return False, None
    return True, matching.pop() if len(matching) == 1 else None


def _claim_event_links(
    batch: _PreparedExtractionBatch,
    claim: L2Phase1FactClaim,
    *,
    antecedent_events: dict[str, MemoryEvent],
) -> list[ClaimEvidenceInput]:
    events = {batch_event.event_id: batch_event for batch_event in batch.event_window.events}
    raw_events = {event.event_id: event for event, _classification, _policy in batch.eligible_events}
    classifications: dict[str, EvidenceClassification] = {
        event.event_id: classification for event, classification, _policy in batch.eligible_events
    }
    evidence_mode = str(getattr(claim.evidence_mode, "value", claim.evidence_mode))
    links: list[ClaimEvidenceInput] = []
    for event_id in claim.supporting_event_ids:
        batch_event = events.get(event_id)
        if batch_event is None or batch_event.user_id != batch.stored_event.user_id:
            return []
        time_semantics = resolve_event_time_semantics(batch_event)
        classification = classifications.get(event_id)
        links.append(
            ClaimEvidenceInput(
                event_id=event_id,
                link_role="supporting",
                required_for_grounding=False,
                event_time=batch_event.timestamp,
                timestamp_confidence=time_semantics.timestamp_confidence,
                timestamp_quality=time_semantics.timestamp_quality,
                timestamp_anchor_source=time_semantics.timestamp_anchor_source,
                evidence_rule_version=EVIDENCE_RULE_VERSION,
                evidence_mode=evidence_mode,
                source_type=batch_event.source,
                source_domain=_event_memory_domain(batch, event_id),
                author_type=batch_event.author_type,
                evidence_class=(
                    grounded_claim_evidence_class(claim, classification)
                    if classification is not None
                    else None
                ),
                evidence_locator={
                    **(
                        _evidence_locator(
                            batch_event.content,
                            claim.evidence_text,
                            selected=_selected_range(batch_event, claim.evidence_span, claim.evidence_text),
                            event_type=batch_event.event_type,
                            source=batch_event.source,
                            author_type=batch_event.author_type,
                        )
                        or {}
                    ),
                    "content_source": batch_event.content_source,
                    "content_hash": hashlib.sha256(batch_event.content.encode("utf-8")).hexdigest(),
                    "independent_evidence_key": independent_evidence_key({
                        **batch_event.to_dict(), "content": raw_events[event_id].content,
                    }),
                    "assertion_mode": claim.assertion_mode.value,
                    "event_evidence_class": (
                        classification.evidence_class if classification else None
                    ),
                },
                calendar_timezone_id=calendar_timezone_id_from_metadata(batch_event.metadata_json),
            )
        )
    for event_id in claim.antecedent_event_ids:
        antecedent_event = antecedent_events.get(event_id)
        if antecedent_event is None:
            continue
        time_semantics = resolve_event_time_semantics(antecedent_event)
        classification = classify_event_evidence(antecedent_event)
        links.append(
            ClaimEvidenceInput(
                event_id=event_id,
                link_role="antecedent",
                required_for_grounding=True,
                event_time=antecedent_event.timestamp,
                timestamp_confidence=time_semantics.timestamp_confidence,
                timestamp_quality=time_semantics.timestamp_quality,
                timestamp_anchor_source=time_semantics.timestamp_anchor_source,
                evidence_rule_version=EVIDENCE_RULE_VERSION,
                evidence_mode=evidence_mode,
                source_type=antecedent_event.source,
                source_domain=antecedent_event.memory_domain.label,
                author_type=antecedent_event.author_type,
                evidence_class=classification.evidence_class,
                calendar_timezone_id=calendar_timezone_id_from_metadata(
                    antecedent_event.metadata_json
                ),
            )
        )
    return links


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


async def _load_antecedent_events(
    l1_store: L1EventStore | None,
    phase1_result: Any,
) -> dict[str, MemoryEvent]:
    event_ids = sorted(
        {
            str(event_id).strip()
            for claim in phase1_result.fact_claims
            for event_id in claim.antecedent_event_ids
            if str(event_id).strip()
        }
    )
    if not event_ids:
        return {}
    if l1_store is None:
        raise RuntimeError("L1 event store is unavailable for Claim antecedents")
    hydrated: dict[str, MemoryEvent] = {}
    for event_id in event_ids:
        event = await l1_store.get_memory_event(event_id)
        if event is None:
            raise RuntimeError(f"Claim antecedent event is unavailable: {event_id}")
        hydrated[event_id] = event
    return hydrated


def _event_memory_domain(batch: _PreparedExtractionBatch, event_id: str) -> str | None:
    for event, _classification, _policy in batch.eligible_events:
        if event.event_id == event_id:
            return cast(str | None, event.memory_domain.label)
    return None


def _selected_range(
    event: L2BatchEvent, span: ClaimSpan | None, quote: str,
) -> tuple[int, int] | None:
    if span is None:
        return None
    occurrence = span.locate(event, quote)
    if occurrence is None:
        raise ValueError("Selected claim evidence changed after grounding")
    return occurrence


def _evidence_locator(
    content: str,
    evidence_text: str,
    *,
    event_type: str = "",
    source: str = "",
    author_type: str = "user",
    selected: tuple[int, int] | None = None,
) -> dict[str, Any]:
    quote = str(evidence_text or "")
    requires_authored_prose = author_type.strip().casefold() == "user" or is_personal_document(
        source=source, event_type=event_type
    )
    occurrence = selected or find_claim_evidence_occurrence(
        content, quote, event_type=event_type, source=source, author_type=author_type
    )
    start, end = occurrence if occurrence is not None else (-1, -1)
    locator = {
        "start": start if start >= 0 else None,
        "end": end if end >= 0 else None,
        "quote_hash": hashlib.sha256(quote.encode("utf-8")).hexdigest(),
    }
    if requires_authored_prose:
        locator["attribution"] = "author_prose" if start >= 0 else None
    return locator


@dataclass(eq=False)
class ClaimWriter:
    """Persist grounded Claims before entity resolution and deterministic projection."""

    endpoints: GraphEndpointResolver
    state: PipelineState
    values: ProjectionValues

    async def assert_current_projection_attempt(
        self,
        batch: _PreparedExtractionBatch,
    ) -> None:
        if not batch.projection_leases:
            return
        if self.state.cognition_store is None:
            raise RuntimeError("L2 cognition store is unavailable")
        touched = await self.state.cognition_store.touch_running_projection_jobs(batch.projection_leases)
        if touched != len(batch.projection_leases):
            raise RuntimeError("projection_attempt_fenced")

    async def persist_grounded_phase1_claims(
        self,
        batch: _PreparedExtractionBatch,
        phase1_result: Any,
    ) -> None:
        """Assign stable IDs by writing Claims and normalized event provenance."""

        if not batch.projection_leases:
            logger.warning(
                "L2 grounded Claims remain transient without a durable projection lease",
                event_id=batch.stored_event.event_id,
            )
            return
        if self.state.cognition_store is None:
            raise RuntimeError("L2 cognition store is unavailable")

        await self.assert_current_projection_attempt(batch)
        antecedent_events = await _load_antecedent_events(self.state.l1_store, phase1_result)
        retained_claims: list[L2Phase1FactClaim] = []
        blocked_count = 0
        for claim in phase1_result.fact_claims:
            event_links = _claim_event_links(
                batch,
                claim,
                antecedent_events=antecedent_events,
            )
            if not event_links:
                blocked_count += 1
                continue
            subject_ref = resolve_subject_ref(claim.subject_ref, claim.subject_type, batch.self_entity_id)
            if not subject_ref:
                blocked_count += 1
                continue
            object_surface = grounded_reference_surface(
                claim,
                phase1_result,
                role="object",
                antecedent_texts=[
                    antecedent_events[event_id].content
                    for event_id in claim.antecedent_event_ids
                    if event_id in antecedent_events
                ],
            )
            claim.object_surface = object_surface
            subject_surface = grounded_reference_surface(
                claim,
                phase1_result,
                role="subject",
                antecedent_texts=[
                    antecedent_events[event_id].content
                    for event_id in claim.antecedent_event_ids
                    if event_id in antecedent_events
                ],
            )
            claim.subject_surface = subject_surface
            event_links = [
                replace(
                    link,
                    evidence_locator={
                        **(link.evidence_locator or {}),
                        "reference_surfaces": {
                            role: surface
                            for role, surface in (
                                ("object", object_surface),
                                ("subject", subject_surface),
                            )
                            if surface
                            and surface
                            in (
                                claim.evidence_text
                                if link.link_role == "supporting"
                                else antecedent_events[link.event_id].content
                            )
                        },
                    },
                )
                for link in event_links
            ]
            canonical_predicate = (
                canonicalize_predicate(claim.predicate) or str(claim.predicate or "").strip()
            )
            fact_kind = str(getattr(claim.fact_kind, "value", claim.fact_kind) or "explicit_fact")
            evidence_mode = str(getattr(claim.evidence_mode, "value", claim.evidence_mode))
            temporal = resolve_claim_temporal_fields(
                raw_expression=claim.raw_time_expression,
                calendar_expression=claim.calendar_expression,
                future_intent=fact_kind == "future_intent",
                evidence=event_links,
            )
            claim.fact_valid_from = temporal.fact_valid_from
            claim.fact_valid_to = temporal.fact_valid_to
            claim.target_from = temporal.target_from
            claim.target_to = temporal.target_to
            claim.raw_time_frame = temporal.raw_time_frame
            identity_key = derive_claim_identity_key(
                extractor_contract_version=EXTRACTOR_CONTRACT_VERSION,
                evidence_rule_version=EVIDENCE_RULE_VERSION,
                user_id=batch.stored_event.user_id,
                subject_ref=subject_ref,
                subject_type=str(claim.subject_type or "user"),
                canonical_predicate=canonical_predicate,
                fact_kind=fact_kind,
                object_type=str(claim.object_type or "entity"),
                polarity=str(claim.polarity or "positive"),
                specificity=str(claim.specificity or "concrete"),
                temporal_cue=str(getattr(claim.temporal_cue, "value", claim.temporal_cue)),
                fact_valid_from=claim.fact_valid_from,
                fact_valid_to=claim.fact_valid_to,
                target_from=claim.target_from,
                target_to=claim.target_to,
                raw_time_frame=claim.raw_time_frame,
                evidence_mode=evidence_mode,
                object_surface=object_surface,
                object_value=str(claim.object_ref or ""),
                supporting_event_ids=claim.supporting_event_ids,
                antecedent_event_ids=claim.antecedent_event_ids,
            )
            stored = await self.state.cognition_store.upsert_grounded_claim(
                claim=GroundedClaimInput(
                    identity_key=identity_key,
                    extractor_contract_version=EXTRACTOR_CONTRACT_VERSION,
                    evidence_rule_version=EVIDENCE_RULE_VERSION,
                    origin_attempt_key=batch.attempt_key,
                    profile_id=batch.extraction_profile.profile_id,
                    user_id=batch.stored_event.user_id,
                    subject_ref=subject_ref,
                    subject_type=str(claim.subject_type or "user"),
                    canonical_predicate=canonical_predicate,
                    fact_kind=fact_kind,
                    object_type=str(claim.object_type or "entity"),
                    polarity=str(claim.polarity or "positive"),
                    specificity=str(claim.specificity or "concrete"),
                    confidence=float(claim.confidence or 0.0),
                    object_value=str(claim.object_ref or ""),
                    object_surface=object_surface,
                    temporal_cue=str(getattr(claim.temporal_cue, "value", claim.temporal_cue)),
                    fact_valid_from=claim.fact_valid_from,
                    fact_valid_to=claim.fact_valid_to,
                    target_from=claim.target_from,
                    target_to=claim.target_to,
                    raw_time_frame=claim.raw_time_frame,
                ),
                evidence=event_links,
                projection_leases=batch.projection_leases,
            )
            if stored.get("replay_blocked") or not stored.get("claim_id"):
                blocked_count += 1
                continue
            claim.subject_ref = subject_ref
            claim.claim_id = str(stored["claim_id"])
            claim.object_surface = stored.get("object_surface")
            claim.fact_valid_from = _optional_float(stored.get("fact_valid_from"))
            claim.fact_valid_to = _optional_float(stored.get("fact_valid_to"))
            claim.target_from = _optional_float(stored.get("target_from"))
            claim.target_to = _optional_float(stored.get("target_to"))
            stored_time_frame = stored.get("raw_time_frame")
            claim.raw_time_frame = (
                dict(stored_time_frame) if isinstance(stored_time_frame, Mapping) else None
            )
            retained_claims.append(claim)
            if batch.self_entity_id and subject_ref == batch.self_entity_id:
                await self.state.cognition_store.upsert_claim_entity_ref(
                    ClaimEntityRefInput(
                        claim_id=claim.claim_id,
                        ref_role="subject",
                        entity_id=batch.self_entity_id,
                        resolution_version=ENTITY_RESOLUTION_VERSION,
                    ),
                    projection_leases=batch.projection_leases,
                )
        phase1_result.fact_claims = retained_claims
        if blocked_count:
            phase1_result.diagnostics["replay_blocked_claim_count"] = blocked_count
            logger.info(
                "L2 grounded Claims blocked by source governance",
                event_id=batch.stored_event.event_id,
                blocked_claim_count=blocked_count,
            )

    async def persist_grounded_claim_entity_refs(
        self,
        batch: _PreparedExtractionBatch,
        phase1_result: Any,
        resolved_mentions: list[ResolvedEntityMention],
    ) -> dict[str, tuple[str, str]]:
        """Append versioned object resolver enrichments without mutating Claims."""

        if self.state.cognition_store is None or not batch.projection_leases:
            return {}
        await self.assert_current_projection_attempt(batch)
        object_refs: dict[str, tuple[str, str]] = {}
        for claim in phase1_result.fact_claims:
            existing_refs = await self.state.cognition_store.list_claim_entity_refs(
                claim_id=claim.claim_id
            )
            current_refs = {
                str(ref["ref_role"]): ref
                for ref in sorted(
                    existing_refs,
                    key=lambda item: (int(item["resolution_version"]), float(item["created_at"])),
                )
            }
            current_subject = current_refs.get("subject")
            subject_ref = claim.subject_ref
            if current_subject is not None:
                claim.subject_ref = str(current_subject["entity_id"])
            elif subject_ref != batch.self_entity_id:
                declared, subject_id = _declared_person_binding(
                    claim, resolved_mentions, role="subject",
                )
                claim.subject_binding_blocked = declared and not subject_id
                if not declared:
                    subject_id = self.endpoints.resolve_grounded_object_id(
                        raw_object_ref=subject_ref,
                        object_type=self.values.normalize_entity_type(claim.subject_type),
                        resolved_mentions=resolved_mentions,
                        catalog_name_index=batch.catalog_name_index,
                    )
                if subject_id:
                    subject_id = resolve_subject_ref(subject_id, claim.subject_type, batch.self_entity_id)
                    claim.subject_binding_blocked = subject_id is None
                if subject_id:
                    stored_subject = await self.state.cognition_store.upsert_claim_entity_ref(
                        ClaimEntityRefInput(
                            claim_id=claim.claim_id,
                            ref_role="subject",
                            entity_id=subject_id,
                            resolution_version=ENTITY_RESOLUTION_VERSION,
                        ),
                        projection_leases=batch.projection_leases,
                    )
                    if stored_subject is not None and stored_subject.get("invalidated_at") is None:
                        claim.subject_ref = str(stored_subject["entity_id"])
            if claim_object_is_literal(claim.predicate):
                continue
            object_type = self.values.normalize_entity_type(claim.object_type)
            current_object = current_refs.get("object")
            if current_object is not None:
                object_refs[claim.claim_id] = (
                    str(current_object["entity_id"]),
                    object_type or str(claim.object_type or "other"),
                )
                continue
            declared, object_id = _declared_person_binding(claim, resolved_mentions, role="object")
            if not declared:
                object_id = self.endpoints.resolve_grounded_object_id(
                    raw_object_ref=claim.object_ref,
                    object_type=object_type,
                    resolved_mentions=resolved_mentions,
                    catalog_name_index=batch.catalog_name_index,
                )
                if not object_id:
                    object_id = _resolved_grounded_surface_id(
                        claim, object_type=object_type, resolved_mentions=resolved_mentions
                    )
            if not object_id:
                continue
            stored_ref = await self.state.cognition_store.upsert_claim_entity_ref(
                ClaimEntityRefInput(
                    claim_id=claim.claim_id,
                    ref_role="object",
                    entity_id=object_id,
                    resolution_version=ENTITY_RESOLUTION_VERSION,
                ),
                projection_leases=batch.projection_leases,
            )
            if stored_ref is None or stored_ref.get("invalidated_at") is not None:
                continue
            persisted_object_id = str(stored_ref["entity_id"])
            object_refs[claim.claim_id] = (
                persisted_object_id,
                object_type or str(claim.object_type or "other"),
            )
        return object_refs

    async def route_grounded_phase1_claims(
        self,
        batch: _PreparedExtractionBatch,
        phase1_result: Any,
        *,
        object_refs: dict[str, tuple[str, str]],
    ) -> dict[str, SemanticRouteDecision]:
        """Derive and persist one exhaustive self route outcome per Claim."""

        if self.state.cognition_store is None or not batch.projection_leases:
            return {}
        await self.assert_current_projection_attempt(batch)
        decisions: dict[str, SemanticRouteDecision] = {}
        async with sqlite_connection_async(self.state.cognition_store.db_path) as db:
            claim_texts = await load_claim_texts(
                db, [claim.claim_id for claim in phase1_result.fact_claims]
            )
        for claim in phase1_result.fact_claims:
            resolved_text = claim_texts.get(claim.claim_id)
            if resolved_text is None:
                raise RuntimeError("Active grounded Claim text context is unavailable")
            object_ref = object_refs.get(claim.claim_id)
            canonical_predicate = (
                canonicalize_predicate(claim.predicate)
                or str(claim.predicate or "").strip().upper()
            )
            decision = derive_semantic_route(
                SemanticRouteInput(
                    claim_id=claim.claim_id,
                    subject_id=resolved_text.subject_entity_id or claim.subject_ref,
                    subject_type=str(claim.subject_type or "user"),
                    canonical_predicate=canonical_predicate,
                    fact_kind=str(claim.fact_kind or "explicit_fact"),
                    polarity=claim.polarity,
                    object_type=(
                        object_ref[1]
                        if object_ref is not None
                        else str(claim.object_type or "other")
                    ),
                    object_value=(
                        claim.object_ref
                        if claim_object_is_literal(canonical_predicate)
                        else resolved_text.object_surface or ""
                    ),
                    object_entity_id=resolved_text.object_entity_id,
                    temporal_cue=str(getattr(claim.temporal_cue, "value", claim.temporal_cue)),
                    specificity=str(claim.specificity or "concrete"),
                    target_from=claim.target_from,
                    target_to=claim.target_to,
                    raw_time_expression=claim.raw_time_expression,
                    time_resolution=(
                        str(claim.raw_time_frame.get("resolution") or "")
                        if claim.raw_time_frame is not None
                        else "unscheduled"
                    ),
                    time_frame=claim.raw_time_frame,
                )
            )
            if claim.subject_binding_blocked:
                decision = SemanticRouteDecision(
                    claim_id=claim.claim_id, disposition=RouteDisposition.DEFERRED,
                    reason_code="unresolved_subject",
                )
            async with sqlite_connection_async(self.state.cognition_store.db_path) as route_db:
                route_db.row_factory = aiosqlite.Row
                decision = await apply_occurrence_conflict(route_db, decision)
            stored = await self.state.cognition_store.append_claim_projection_outcome(
                ProjectionOutcomeInput(
                    claim_id=claim.claim_id,
                    attempt_key=batch.attempt_key,
                    target_kind="route",
                    target_id=decision.route_key or f"predicate:{canonical_predicate}",
                    target_slot_key=decision.slot_key,
                    route_contract_version=ROUTE_CONTRACT_VERSION,
                    outcome=decision.disposition.value,
                    reason_code=decision.reason_code,
                    details=decision.outcome_details(
                        subject_resolution_version=resolved_text.subject_resolution_version,
                        object_resolution_version=resolved_text.object_resolution_version,
                    ),
                ),
                projection_leases=batch.projection_leases,
            )
            if stored is None:
                raise RuntimeError("active grounded Claim did not accept a route outcome")
            decisions[claim.claim_id] = decision
        return decisions

    async def persist_claim_projection_outcomes(
        self,
        batch: _PreparedExtractionBatch,
        outcomes: list[ClaimProjectionOutcomeDraft],
    ) -> None:
        """Append final target outcomes while the exact projection lease is live."""

        if self.state.cognition_store is None or not batch.projection_leases:
            return
        await self.assert_current_projection_attempt(batch)
        seen: set[tuple[str, str, str]] = set()
        for draft in outcomes:
            claim_id = str(draft.claim_id or "").strip()
            if not claim_id:
                continue
            key = (claim_id, draft.target_kind, draft.target_id)
            if key in seen:
                continue
            seen.add(key)
            stored = await self.state.cognition_store.append_claim_projection_outcome(
                ProjectionOutcomeInput(
                    claim_id=claim_id,
                    attempt_key=batch.attempt_key,
                    target_kind=draft.target_kind,
                    target_id=draft.target_id,
                    target_slot_key=draft.target_slot_key,
                    route_contract_version=ROUTE_CONTRACT_VERSION,
                    outcome=draft.outcome,
                    reason_code=draft.reason_code,
                    details=draft.details,
                ),
                projection_leases=batch.projection_leases,
            )
            if stored is None:
                raise RuntimeError("active grounded Claim did not accept a target outcome")
