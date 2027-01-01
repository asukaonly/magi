"""Bind a Claim endpoint to a decision grounded in its own evidence."""

from __future__ import annotations

from typing import Literal

from ...models import L2ClaimEvidenceMode, L2Phase1FactClaim, ResolvedEntityMention
from ...ontology import normalize_entity_type


def resolve_claim_endpoint(
    claim: L2Phase1FactClaim,
    *,
    role: Literal["subject", "object"],
    mentions: list[ResolvedEntityMention],
    catalog_name_index: dict[str, str],
) -> str | None:
    """A name elsewhere in the batch or catalog is not an identity decision."""
    span = claim.evidence_span
    if span is None or span.event_id not in claim.supporting_event_ids:
        return None
    ref = claim.object_ref if role == "object" else claim.subject_ref
    surface = claim.object_surface if role == "object" else claim.subject_surface
    kind = normalize_entity_type(claim.object_type if role == "object" else claim.subject_type)
    # Reviewed introductions establish both labels for this authored message.
    # Ordinary proposals are decisions only about the cited sentence.
    ids = {
        mention.resolved_entity_id for mention in mentions
        if mention.evidence_span == span and span.event_id in mention.evidence_event_ids
        and mention.entity_type == kind and surface and surface == mention.mention_text
    }
    declared, owner = _declared_person_binding(claim, mentions, role=role)
    if declared:
        ids.add(owner)
    if ids:
        return ids.pop() if len(ids) == 1 else None
    if (
        claim.evidence_mode in {L2ClaimEvidenceMode.CLARIFICATION, L2ClaimEvidenceMode.CONFIRMATION}
        and claim.antecedent_event_ids and ref and catalog_name_index.get(ref.casefold()) == ref
    ):
        return ref
    return None


def _declared_person_binding(
    claim: L2Phase1FactClaim, mentions: list[ResolvedEntityMention], *, role: str,
) -> tuple[bool, str | None]:
    """Constrain an endpoint to reviewed names from its own introduction."""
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
        if mention.mention_text == (surface or raw_ref) and mention.mention_text in claim.evidence_text
    }
    if not matching:
        return False, None
    return True, matching.pop() if len(matching) == 1 else None
