"""Entity resolution methods for L2Pipeline."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace

from magi.memory.l2.pipeline.model_window import projection_model_window
from magi.memory.l2.pipeline.entities.helpers import EntityEvidence
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues

from .....core.logger import get_logger
from .....events.events import EventTypes
from ...claim_spans import ClaimSpan
from ...entities.catalog import L2EntityCatalog
from ...entities.catalog.query_encoding import entity_query_sources
from ...entities.identity import entity_hint_id, normalized_entity_name
from ...entity_names import valid_entity_name
from ...entity_types import EXTRACTABLE_ENTITY_TYPES
from ...llm_json_client import L2LLMBudgetExceededError, L2LLMJsonError
from ...models import (
    L2BatchEntityResolutionItem,
    L2BatchEvent,
    L2EventWindow,
    L2EntityCandidate,
    L2EntityResolution,
    L2EntityResolutionMention,
    L2Phase1Entity,
    L2Phase1Result,
    L2ProjectionLease,
    ResolvedEntityMention,
)
from ...literal_grounding import grounded_literal_surface
from ...ontology import is_profile_signal_predicate
from ...ontology_aliases import canonicalize_predicate
from ...person_aliases import PersonAliasDeclaration
from ...phase1_models import L2EntityReferentKind
from .id_resolution import allocate_identity
from .mention_evidence import PendingEntityResolution

logger = get_logger(__name__)

_STANDALONE_ENTITY_ALLOCATION_CONFIDENCE = 0.9
_CLAIM_REFERENCED_ENTITY_ALLOCATION_CONFIDENCE = 0.5


def _is_profile_literal(entity: L2Phase1Entity, result: L2Phase1Result) -> bool:
    """Exclude only literals belonging to a profile claim on this exact sentence."""
    span = entity.evidence_span
    for claim in result.fact_claims:
        if span is None or span != claim.evidence_span:
            continue
        if is_profile_signal_predicate(canonicalize_predicate(claim.predicate)):
            value = grounded_literal_surface(claim.predicate, claim.object_ref, [span.text])
            if value and entity.surface in value:
                return True
    return False


@dataclass(eq=False)
class EntityResolver:
    """Resolve extracted entity mentions against the catalog and their supporting events."""

    entity_evidence: EntityEvidence
    catalog: L2EntityCatalog
    state: PipelineState
    values: ProjectionValues

    async def resolve_phase1_entities(
        self,
        event_window: L2EventWindow,
        phase1_result: L2Phase1Result,
        *,
        allowed_entity_types: frozenset[str] | None = None,
        projection_leases: Iterable[L2ProjectionLease] = (),
    ) -> list[ResolvedEntityMention]:
        """Register Phase 1 entities in the entity catalog and return resolved mentions.

        Uses a two-pass approach to batch LLM entity resolution calls:
        Pass 1 — validate explicit identities and collect unresolved entities.
        Batch LLM call for all unresolved entities.
        Pass 2 — apply LLM results, finalize catalog records.
        """
        lease_items = tuple(projection_leases)

        source_events = {event.event_id: event for event in event_window.events}
        declared_mentions: list[ResolvedEntityMention] = []
        declared_labels: set[tuple[ClaimSpan, str]] = set()
        declarations = phase1_result.person_alias_declarations
        if allowed_entity_types is not None and "person" not in allowed_entity_types:
            declarations = []
        for declaration in declarations:
            source = source_events.get(declaration.event_id)
            if source is None or (offset := declaration.locate(source)) is None:
                continue
            declared_labels.update(declaration.labels)
            declared_mentions.extend(await self._resolve_declared_person_alias(
                declaration, offset, phase1_result, lease_items,
            ))
        (
            pending,
            llm_batch_items,
            shared_mentions,
        ) = await self._prepare_phase1_entity_resolution_plan(
            phase1_result=phase1_result,
            source_events=source_events,
            allowed_entity_types=allowed_entity_types,
            projection_leases=lease_items,
            declared_labels=declared_labels,
        )
        sources = {event.source for event in event_window.events}
        llm_results = await self._resolve_phase1_entity_batch(
            llm_batch_items, source=next(iter(sources)) if len(sources) == 1 else None,
        )
        if llm_results is None:
            degraded_stages = phase1_result.diagnostics.get("degraded_stages")
            if not isinstance(degraded_stages, list):
                degraded_stages = []
                phase1_result.diagnostics["degraded_stages"] = degraded_stages
            if "entity_resolution" not in degraded_stages:
                degraded_stages.append("entity_resolution")

        resolved_mentions = declared_mentions + shared_mentions
        for pending_item in pending:
            await self._finalize_phase1_entity_resolution(
                pending_item,
                llm_results=llm_results,
                projection_leases=lease_items,
            )
            resolved = await self._record_phase1_entity_mention(
                pending_item, projection_leases=lease_items,
                introduce_alias=source_events[pending_item.source_event_ids[0]].source != "chat",
            )
            if resolved is not None:
                resolved_mentions.append(resolved)
        return resolved_mentions

    async def _resolve_declared_person_alias(
        self, declaration: PersonAliasDeclaration, offset: int,
        result: L2Phase1Result,
        projection_leases: tuple[L2ProjectionLease, ...],
    ) -> list[ResolvedEntityMention]:
        """Bind both source spans to the introduced person within this event."""
        name, alias = declaration.name, declaration.alias
        source_ids = (declaration.event_id,)
        source_mentions = [
            entity for entity in result.entities if entity.entity_type == "person"
            and (entity.evidence_span, entity.surface) in declaration.labels
        ]
        proposed_ids = {entity.resolved_id for entity in source_mentions if entity.resolved_id}
        canonical_proposals = {entity.resolved_id for entity in source_mentions if entity.surface == name}
        matches = [
            row["entity_id"] for row in await self.catalog.find_by_canonical_name(
                name, entity_type="person",
            ) if row["entity_id"] in canonical_proposals
        ]
        if not matches and not any(e.surface == name and e.is_new for e in source_mentions):
            # A clarification may identify a known owner by both labels, never by one alone.
            owners = await self.catalog.person_alias_owners(alias)
            matches = [
                key for key, canonical in owners.items()
                if normalized_entity_name(canonical) == normalized_entity_name(name)
            ]
        entity_id = matches[0] if len(matches) == 1 else None
        for surface in (name, alias):
            active = await self.catalog.filter_projection_source_event_ids(
                target_entity_id=entity_id, normalized_surface=surface, entity_type="person",
                event_ids=source_ids, projection_leases=projection_leases,
            )
            if not active:
                return []
        if not matches:
            # The same source span may be projected again after a retry or restart.
            # Neither the person's spelling nor the nickname is an identity key.
            entity_id = await allocate_identity(
                self.catalog, canonical_name=name, entity_type="person", confidence=1.0,
                allocation_key=f"person-declaration:{declaration.event_id}:{offset}",
                source_event_ids=source_ids, projection_leases=projection_leases,
            )
        rejected_ids = [value for value in proposed_ids if value and value != entity_id]
        rejected_names = {
            row["entity_id"]: row["canonical_name"]
            for row in await self.catalog.list_entities(entity_ids=rejected_ids, limit=None)
        } if rejected_ids else {}
        mentions = []
        for span, surface in declaration.labels:
            mention = L2Phase1Entity(
                surface=surface, normalized_name=surface, entity_type="person", evidence_span=span,
            )
            pending = PendingEntityResolution(
                entity=mention, mention_text=surface, normalized_surface=surface,
                entity_type="person", mention_confidence=1.0, resolved_entity_id=entity_id,
                resolved_confidence=1.0 if entity_id else 0.0, source_event_ids=source_ids,
            )
            recorded = await self._record_phase1_entity_mention(
                pending, projection_leases=projection_leases, introduce_alias=True,
            )
            if recorded is not None:
                recorded.declared_person = True
                recorded.rejected_reference_names = rejected_names
                mentions.append(recorded)
        return mentions

    async def _prepare_phase1_entity_resolution_plan(
        self,
        *,
        phase1_result: L2Phase1Result,
        source_events: dict[str, L2BatchEvent],
        allowed_entity_types: frozenset[str] | None,
        projection_leases: tuple[L2ProjectionLease, ...],
        declared_labels: set[tuple[ClaimSpan, str]],
    ) -> tuple[
        list[PendingEntityResolution],
        list[L2BatchEntityResolutionItem],
        list[ResolvedEntityMention],
    ]:
        pending: list[PendingEntityResolution] = []
        llm_batch_items: list[L2BatchEntityResolutionItem] = []
        shared_mentions: list[ResolvedEntityMention] = []
        for entity_index, entity in enumerate(phase1_result.entities):
            span = entity.evidence_span
            if span is None or entity.surface not in span.text:
                continue
            event = source_events.get(span.event_id)
            if event is None or span.locate(event, span.text) is None or _is_profile_literal(entity, phase1_result):
                continue
            pending_item = self._build_phase1_entity_resolution_candidate(
                entity=entity,
                event=event,
                allowed_entity_types=allowed_entity_types,
            )
            if pending_item is None:
                continue
            pending_item.local_mention_key = str(entity_index)
            if projection_leases:
                from ...batch_models import derive_projection_attempt_key

                pending_item.allocation_key = (
                    f"{derive_projection_attempt_key(projection_leases)}:{entity_index}"
                )
            pending_item.source_event_ids = (event.event_id,)
            if pending_item.entity_type == "person":
                if (span, pending_item.mention_text) in declared_labels:
                    continue
                shared = await self._record_shared_person_alias(pending_item, event, projection_leases)
                if shared is not None:
                    shared_mentions.extend(shared)
                    continue
            pending_item.referenced_by_claim = any(
                claim.evidence_span == span
                and entity.surface in (claim.subject_surface, claim.object_surface, claim.subject_ref, claim.object_ref)
                for claim in phase1_result.fact_claims
            )
            with entity_query_sources([event], resolution=True):
                await self._resolve_phase1_entity_candidate_locally(
                    pending_item, event=event, llm_batch_items=llm_batch_items,
                )
            pending.append(pending_item)
        return pending, llm_batch_items, shared_mentions

    async def _record_shared_person_alias(
        self, pending: PendingEntityResolution,
        source: L2BatchEvent,
        leases: tuple[L2ProjectionLease, ...],
    ) -> list[ResolvedEntityMention] | None:
        """Require independent current or clarified identity for a shared nickname."""
        if source.source != "chat" or source.event_type != EventTypes.USER_MESSAGE or source.author_type != "user":
            return None
        owners = await self.catalog.person_alias_owners(pending.mention_text)
        if len(owners) < 2:
            return None
        owner_ids = self._grounded_person_owners(source, pending.mention_text, owners)
        entity_id = next(iter(owner_ids)) if len(owner_ids) == 1 else None
        scoped = replace(
            pending, normalized_surface=pending.mention_text,
            resolved_entity_id=entity_id, resolved_confidence=pending.mention_confidence if entity_id else 0.0,
        )
        mention = await self._record_phase1_entity_mention(
            scoped, projection_leases=leases, introduce_alias=False,
        )
        if mention is None:
            return []
        mention.declared_person = True
        mention.rejected_reference_names = {key: name for key, name in owners.items() if key != entity_id}
        return [mention]

    @staticmethod
    def _grounded_person_owners(
        source: L2BatchEvent, surface: str, owners: dict[str, str],
    ) -> set[str]:
        matches: set[str] = set()
        for hint in (source.metadata_json or {}).get("structured_entity_hints", []):
            if (isinstance(hint, dict) and hint.get("source_entity_key")
                and hint.get("mention_text") == surface and hint.get("entity_type") == "person"):
                entity_id = entity_hint_id(hint, source=source.source, event_id=source.event_id)
                if entity_id in owners:
                    matches.add(entity_id)
        return matches

    def _build_phase1_entity_resolution_candidate(
        self,
        *,
        entity: L2Phase1Entity,
        event: L2BatchEvent,
        allowed_entity_types: frozenset[str] | None,
    ) -> PendingEntityResolution | None:
        if not entity.surface or entity.referent_kind is not L2EntityReferentKind.ENTITY:
            return None
        if str(entity.specificity or "").strip().casefold() != "concrete":
            logger.debug(
                "L2 Phase 1 entity filtered as underspecified",
                mention_text=entity.surface,
                entity_type=entity.entity_type,
                event_id=event.event_id,
            )
            return None
        mention_text = entity.surface
        entity_type = self.values.normalize_entity_type(entity.entity_type)
        if event.source == "chat" and entity_type == "person":
            entity = replace(entity, normalized_name=mention_text, alias_signals=[])
        normalized_surface = entity.normalized_name or mention_text
        if entity_type not in EXTRACTABLE_ENTITY_TYPES and not entity.resolved_id:
            return None
        if not self._phase1_entity_passes_filters(
            mention_text=mention_text,
            normalized_surface=normalized_surface,
            entity_type=entity_type,
            event=event,
            allowed_entity_types=allowed_entity_types,
        ):
            return None
        return PendingEntityResolution(
            entity=entity,
            mention_text=mention_text,
            normalized_surface=normalized_surface,
            entity_type=entity_type,
            mention_confidence=entity.confidence,
        )

    def _phase1_entity_passes_filters(
        self,
        *,
        mention_text: str,
        normalized_surface: str,
        entity_type: str | None,
        event: L2BatchEvent,
        allowed_entity_types: frozenset[str] | None,
    ) -> bool:
        if allowed_entity_types is not None and entity_type not in allowed_entity_types:
            logger.debug(
                "L2 Phase 1 entity filtered by profile",
                mention_text=mention_text,
                entity_type=entity_type,
                event_id=event.event_id,
            )
            return False

        if not valid_entity_name(normalized_surface):
            logger.debug(
                "L2 Phase 1 entity filtered by name shape",
                mention_text=mention_text,
                entity_type=entity_type,
                event_id=event.event_id,
            )
            return False

        return True

    async def _bind_existing(self, pending: PendingEntityResolution, entity_id: str, confidence: float) -> bool:
        rows = await self.catalog.list_entities(entity_ids=[entity_id], limit=1)
        if not rows:
            return False
        pending.resolved_entity_id = rows[0]["entity_id"]
        pending.resolved_confidence = confidence
        return True

    async def _resolve_phase1_entity_candidate_locally(
        self,
        pending_item: PendingEntityResolution,
        *,
        event: L2BatchEvent,
        llm_batch_items: list[L2BatchEntityResolutionItem],
    ) -> None:
        for hint in (event.metadata_json or {}).get("structured_entity_hints", []):
            if (
                isinstance(hint, dict)
                and hint.get("source_entity_key")
                and normalized_entity_name(str(hint.get("mention_text") or ""))
                == normalized_entity_name(pending_item.mention_text)
                and hint.get("entity_type") == pending_item.entity_type
            ):
                hint_id = entity_hint_id(
                    hint, source=event.source, event_id=event.event_id
                )
                if await self._bind_existing(pending_item, hint_id, pending_item.mention_confidence):
                    return
        if pending_item.entity.resolved_id:
            if await self._bind_existing(pending_item, pending_item.entity.resolved_id, pending_item.mention_confidence):
                return
            pending_item.had_invalid_resolved_id = True
            pending_item.entity.resolved_id = None

        cached = self.state.cached_resolution(pending_item.cache_key)
        if cached is not None:
            cached_id, cached_confidence = cached
            logger.debug(
                "L2 entity resolution cache hit",
                mention_text=pending_item.mention_text,
                entity_type=pending_item.entity_type,
                cached_entity_id=cached_id,
            )
            pending_item.resolved_entity_id = cached_id
            pending_item.resolved_confidence = cached_confidence
            return

        await self._queue_phase1_entity_llm_resolution(
            pending_item,
            event=event,
            llm_batch_items=llm_batch_items,
        )

    async def _queue_phase1_entity_llm_resolution(
        self,
        pending_item: PendingEntityResolution,
        *,
        event: L2BatchEvent,
        llm_batch_items: list[L2BatchEntityResolutionItem],
    ) -> None:
        if self.state.llm_service is None or not pending_item.entity_type:
            return

        candidate_entities = await self.catalog.find_resolution_candidates(
            pending_item.mention_text,
            entity_type=pending_item.entity_type,
            limit=20,
        )
        pending_item.had_catalog_candidates = bool(candidate_entities)
        if not candidate_entities:
            return

        candidate_entities = await self.entity_evidence.enrich_resolution_candidates(
            candidate_entities, current_texts=[event.content]
        )
        if not candidate_entities:
            return
        mention_key = f"{len(llm_batch_items)}"
        pending_item.llm_mention_key = mention_key
        llm_batch_items.append(
            L2BatchEntityResolutionItem(
                mention_key=mention_key,
                mention=L2EntityResolutionMention(
                    mention_text=pending_item.mention_text,
                    entity_type=pending_item.entity_type,
                    context_text=event.content,
                    source_metadata=event.metadata_json or {},
                ),
                candidate_entities=[
                    L2EntityCandidate.from_dict(item) for item in candidate_entities
                ],
            )
        )

    async def _resolve_phase1_entity_batch(
        self,
        llm_batch_items: list[L2BatchEntityResolutionItem],
        *,
        source: str | None = None,
    ) -> dict[str, L2EntityResolution] | None:
        if not llm_batch_items or self.state.llm_service is None:
            return {}
        try:
            async with projection_model_window():
                return await self.state.llm_service.resolve_entities_batch(
                    items=llm_batch_items,
                    source=source,
                )
        except L2LLMBudgetExceededError:
            raise
        except L2LLMJsonError as exc:
            logger.warning(
                "L2 Phase 1 entity resolution degraded",
                source=source,
                mention_count=len(llm_batch_items),
                error_type=type(exc).__name__,
            )
            return None

    async def _finalize_phase1_entity_resolution(
        self,
        pending_item: PendingEntityResolution,
        *,
        llm_results: dict[str, L2EntityResolution] | None,
        projection_leases: tuple[L2ProjectionLease, ...],
    ) -> None:
        if not pending_item.unresolved:
            return
        if pending_item.llm_mention_key is not None:
            if llm_results is None:
                pending_item.resolved_confidence = 0.0
                return
            await self._apply_phase1_llm_resolution(
                pending_item, llm_results.get(pending_item.llm_mention_key), projection_leases=projection_leases,
            )
        else:
            await self._finalize_unresolved_phase1_entity(pending_item, projection_leases=projection_leases)
        self.state.remember_resolution(pending_item.cache_key, pending_item.resolved_entity_id, pending_item.resolved_confidence)

    async def _apply_phase1_llm_resolution(
        self,
        pending_item: PendingEntityResolution,
        resolution: L2EntityResolution | None,
        *,
        projection_leases: tuple[L2ProjectionLease, ...],
    ) -> None:
        if resolution is not None:
            match = resolution.matched_entity_id
            if resolution.decision == "match" and match:
                pending_item.resolved_entity_id = match
                pending_item.resolved_confidence = resolution.confidence
                return
            if resolution.decision == "create_new_candidate":
                pending_item.entity.is_new = True
                await self._finalize_unresolved_phase1_entity(pending_item, projection_leases=projection_leases)
                return
        pending_item.resolved_confidence = 0.0

    async def _finalize_unresolved_phase1_entity(
        self,
        pending_item: PendingEntityResolution,
        *,
        projection_leases: tuple[L2ProjectionLease, ...],
    ) -> None:
        if pending_item.had_invalid_resolved_id:
            pending_item.resolved_confidence = 0.0
            return
        allow_new_allocation = pending_item.entity.is_new
        if not allow_new_allocation and not pending_item.had_catalog_candidates:
            if self.state.llm_service is not None:
                allow_new_allocation = True
            elif pending_item.entity_type:
                existing_candidates = await self.catalog.find_resolution_candidates(
                    pending_item.mention_text,
                    entity_type=pending_item.entity_type,
                    limit=1,
                )
                allow_new_allocation = not existing_candidates
        if not allow_new_allocation:
            pending_item.resolved_confidence = 0.0
            return
        pending_item.resolved_confidence = pending_item.mention_confidence or None
        min_confidence = (
            _CLAIM_REFERENCED_ENTITY_ALLOCATION_CONFIDENCE
            if pending_item.referenced_by_claim
            else _STANDALONE_ENTITY_ALLOCATION_CONFIDENCE
        )
        if not pending_item.entity_type or pending_item.mention_confidence < min_confidence:
            return
        pending_item.resolved_entity_id = await allocate_identity(
            self.catalog, canonical_name=pending_item.normalized_surface, entity_type=pending_item.entity_type,
            allocation_key=pending_item.allocation_key, confidence=pending_item.mention_confidence,
            alias_signals=pending_item.entity.alias_signals,
            source_event_ids=pending_item.source_event_ids, projection_leases=projection_leases,
        )

    async def _record_phase1_entity_mention(
        self,
        pending_item: PendingEntityResolution,
        *,
        projection_leases: tuple[L2ProjectionLease, ...],
        introduce_alias: bool,
    ) -> ResolvedEntityMention | None:
        entity_id = pending_item.resolved_entity_id
        current = None
        if entity_id:
            rows = await self.catalog.list_entities(entity_ids=[entity_id], limit=1)
            if not rows:
                return None
            current = rows[0]
            pending_item.entity_type = current["entity_type"]
            if (
                current["entity_type"] == "person" and not introduce_alias
                and normalized_entity_name(current["canonical_name"]) != normalized_entity_name(pending_item.mention_text)
                and entity_id not in await self.catalog.person_alias_owners(pending_item.mention_text)
            ):
                return None
        allowed_event_ids = await self.catalog.filter_projection_source_event_ids(
            target_entity_id=entity_id,
            normalized_surface=pending_item.normalized_surface,
            entity_type=pending_item.entity_type,
            event_ids=pending_item.source_event_ids,
            projection_leases=projection_leases,
        )
        if not allowed_event_ids:
            return None

        if current is not None:
            pending_item.entity.resolved_id = current["entity_id"]
            if normalized_entity_name(current["canonical_name"]) == normalized_entity_name(pending_item.normalized_surface):
                await self.catalog.upsert_entity(
                    canonical_name=current["canonical_name"],
                    entity_type=current["entity_type"],
                    entity_id=current["entity_id"],
                    source_event_ids=allowed_event_ids,
                    projection_leases=projection_leases,
                )
            if introduce_alias or current["entity_type"] != "person":
                await self.catalog.add_alias(
                    entity_id=current["entity_id"],
                    alias_text=pending_item.mention_text,
                    confidence=float(pending_item.resolved_confidence or 0.5),
                    source_event_ids=allowed_event_ids,
                    projection_leases=projection_leases,
                )

        mention_event_ids = list(allowed_event_ids)
        await self.catalog.record_mention(
            mention_text=pending_item.mention_text,
            normalized_surface=pending_item.normalized_surface,
            entity_type=pending_item.entity_type,
            evidence_event_ids=mention_event_ids,
            evidence_text=pending_item.mention_text,
            resolved_entity_id=pending_item.resolved_entity_id,
            confidence=pending_item.resolved_confidence,
            projection_leases=projection_leases,
        )
        return ResolvedEntityMention(
            mention_text=pending_item.mention_text,
            normalized_surface=pending_item.normalized_surface,
            entity_type=pending_item.entity_type,
            resolved_entity_id=pending_item.resolved_entity_id,
            confidence=pending_item.resolved_confidence,
            evidence_event_ids=mention_event_ids,
            evidence_span=pending_item.entity.evidence_span,
        )
