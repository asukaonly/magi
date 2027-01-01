"""L2 fact extraction prompt execution."""

from __future__ import annotations

import time
from functools import partial
from typing import Any

from ...core.logger import get_logger
from ...i18n import get_effective_language
from ...utils.diagnostic_logging import full_content_logging_enabled
from .claim_spans import ClaimSpanIndex
from .chat_intent import ground_remember_requests
from .model_egress import bind_recipient, prepare_window
from .models import L2EventWindow, L2Phase1Result
from .person_aliases import bind_person_aliases
from .prompt_evidence_refs import evidence_ref_labels, restore_evidence_refs
from .llm_json_client import L2LLMJsonClientMixin
from .llm_priority import l2_llm_priority_for_event_window
from .self_report_review import review_person_aliases, review_self_report_claims
from .pipeline.claim_grounding import (
    normalize_phase1_claim_contract,
)
from .pipeline.entity_grounding import (
    evidence_script_names,
    normalize_phase1_entity_contract,
)
from .pipeline.prompts import (
    PHASE1_EXTRACT_SYSTEM_PROMPT,
    render_phase1_extract_prompt,
)

logger = get_logger(__name__)


class L2LLMExtractionMixin(L2LLMJsonClientMixin):
    """Execute the L2 fact extraction prompt."""

    async def extract_phase1(
        self,
        *,
        event_window: L2EventWindow,
        focal_subject: dict[str, Any],
        existing_entities: list[dict[str, Any]] | None = None,
        context_messages: list[dict[str, Any]] | None = None,
        extraction_instructions: str | None = None,
    ) -> L2Phase1Result:
        """Phase 1: extract entities, resolve references, produce fact claims."""
        with bind_recipient(self) as policy:
            window = prepare_window(event_window, policy)
            if not window.events:
                return L2Phase1Result()
            messages = [
                {**clean, "event_id": row.get("event_id") or ""}
                for row in context_messages or []
                if (clean := policy.prepare_record(row)) is not None
            ]
            entities = [
                clean for row in existing_entities or []
                if (clean := policy.prepare_record(row)) is not None
            ]
            return await self._extract_window(
                event_window=window, focal_subject=focal_subject, existing_entities=entities,
                context_messages=messages, extraction_instructions=extraction_instructions,
            )

    async def _extract_window(
        self,
        *,
        event_window: L2EventWindow,
        focal_subject: dict[str, Any],
        existing_entities: list[dict[str, Any]],
        context_messages: list[dict[str, Any]],
        extraction_instructions: str | None,
    ) -> L2Phase1Result:
        started_at = time.perf_counter()
        event_ids = list(event_window.event_ids)
        session_id = event_window.summary.session_id
        user_id = event_window.summary.user_id
        logger.info(
            "L2 Phase 1 extraction started",
            event_ids=event_ids,
            batch_event_count=len(event_window.events),
            session_id=session_id,
            user_id=user_id,
        )
        ref_labels = evidence_ref_labels(event_window, context_messages)
        spans = ClaimSpanIndex.build(event_window, ref_labels)
        prompt = render_phase1_extract_prompt(
            claim_spans=spans,
            event_window=event_window,
            focal_subject=focal_subject,
            existing_entities=existing_entities,
            context_messages=context_messages,
            extraction_instructions=extraction_instructions,
            user_language=get_effective_language(default="") or None,
            evidence_scripts=evidence_script_names(event_window),
            event_ref_labels=ref_labels,
        )
        payload = await self._generate_json(
            system_prompt=PHASE1_EXTRACT_SYSTEM_PROMPT,
            prompt=prompt,
            request_kind="memory:l2_phase1_extract",
            turn_id=event_ids[0] if event_ids else None,
            session_id=session_id,
            log_context={
                "event_ids": event_ids,
                "batch_event_count": len(event_window.events),
                "session_id": session_id,
                "user_id": user_id,
                "existing_entity_count": len(existing_entities) if existing_entities else 0,
                "context_message_count": len(context_messages) if context_messages else 0,
            },
            priority=l2_llm_priority_for_event_window(event_window),
            required_fields={
                "entities": list,
                "fact_claims": list,
                "resolved_refs": list,
            },
            contract_normalizer=lambda response: _normalize_phase1_contract(
                response,
                event_window,
                context_messages=context_messages,
                ref_labels=ref_labels,
                claim_spans=spans,
            ),
        )
        result = L2Phase1Result.from_dict(payload)
        result.remember_event_ids = ground_remember_requests(payload.get("remember_requests"), event_window)
        review_json = partial(
            self._generate_json,
            source_records=[
                *(event.to_dict() for event in event_window.events),
                *(row.to_dict() for row in event_window.history_contexts),
                *context_messages,
                *existing_entities,
            ],
        )
        result.person_alias_declarations = await review_person_aliases(
            review_json, event_window, bind_person_aliases(payload.get("person_alias_declarations"), spans)
        )
        await review_self_report_claims(
            generate_json=review_json,
            result=result,
            event_window=event_window,
            context_messages=context_messages,
            self_subject_ref=focal_subject.get("entity_ref"),
        )
        duration_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        logger.info(
            "L2 Phase 1 extraction completed",
            duration_ms=duration_ms,
            event_ids=event_ids,
            entity_count=len(result.entities),
            fact_claim_count=len(result.fact_claims),
            resolved_ref_count=len(result.resolved_refs),
            entity_status=result.diagnostics.get("entity_status"),
        )
        if full_content_logging_enabled():
            logger.debug(
                "L2 Phase 1 candidate summary",
                event_ids=event_ids,
                entities=_summarize_phase1_entities(result),
                fact_claims=_summarize_phase1_fact_claims(result),
            )
        return result


def _normalize_phase1_contract(
    payload: dict[str, object],
    event_window: L2EventWindow,
    *,
    context_messages: list[dict[str, object]] | None = None,
    ref_labels: dict[str, str],
    claim_spans: ClaimSpanIndex,
) -> list[str]:
    restore_evidence_refs(payload, ref_labels)
    normalizations = normalize_phase1_entity_contract(payload, event_window)
    normalizations.extend(
        normalize_phase1_claim_contract(
            payload,
            event_window,
            claim_spans=claim_spans,
            context_messages=context_messages,
        )
    )
    return normalizations


def _summarize_phase1_entities(result: L2Phase1Result) -> list[dict[str, Any]]:
    return [
        {
            "surface": entity.surface,
            "normalized_name": entity.normalized_name,
            "entity_type": entity.entity_type,
            "resolved_id": entity.resolved_id,
            "confidence": entity.confidence,
        }
        for entity in result.entities[:20]
    ]


def _summarize_phase1_fact_claims(result: L2Phase1Result) -> list[dict[str, Any]]:
    return [
        {
            "subject_ref": claim.subject_ref,
            "claim_id": claim.claim_id,
            "predicate": claim.predicate,
            "object_ref": claim.object_ref,
            "object_type": claim.object_type,
            "fact_kind": claim.fact_kind,
            "evidence_text": claim.evidence_text,
            "confidence": claim.confidence,
        }
        for claim in result.fact_claims[:20]
    ]


__all__ = ["L2LLMExtractionMixin"]
