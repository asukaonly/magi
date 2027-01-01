"""Resolve explicit or embedded graph predicates before family-based grounding."""

from __future__ import annotations

import logging
from typing import Any

from ..l2.predicate_catalog import get_spec
from .entity_semantic_builder import cosine_similarity
from .models import L2Conditions
from .predicate_label_embeddings import get_predicate_label_embeddings

logger = logging.getLogger(__name__)

DEFAULT_TOP_K = 3
DEFAULT_THRESHOLD = 0.45


def _dominant_family(predicates: list[str]) -> str | None:
    """Family of the top-ranked hit (predicates are already cosine-ranked)."""
    for p in predicates:
        spec = get_spec(p)
        if spec is not None:
            return spec.family
    return None


async def resolve_predicates(
    conditions: L2Conditions,
    *,
    embedding_service: Any,
    top_k: int = DEFAULT_TOP_K,
    threshold: float = DEFAULT_THRESHOLD,
) -> None:
    """Resolve caller inputs and registered single-hop slots before approximate matches."""
    if conditions.predicates:
        conditions.predicate_source = "explicit"
        return

    frame = conditions.semantic_frame
    if frame and frame.assertion_query and not conditions.hop2_target_type and frame.relation_shape != "two_hop":
        slots = frame.assertion_query.predicates
        if slots and all(get_spec(slot) for slot in slots):
            conditions.predicates = list(slots)
            conditions.predicate_family = _dominant_family(slots)
            conditions.predicate_source = "assertion_query"
            return

    conditions.predicate_source = (
        "llm_family" if conditions.predicate_family and conditions.predicate_family != "unknown" else None
    )
    text = (conditions.relation_intent or "").strip()
    if not text or embedding_service is None:
        return

    try:
        qresult = await embedding_service.embed_text(text)
        vectors = await get_predicate_label_embeddings(embedding_service)
        qvec = getattr(qresult, "vector", None)
        if not qvec or not vectors:
            return
        ranked = sorted(
            ((p, cosine_similarity(qvec, v)) for p, v in vectors.items()),
            key=lambda x: x[1],
            reverse=True,
        )
        hits = [p for p, score in ranked[:top_k] if score >= threshold]
    except Exception:
        logger.warning("Predicate resolver embedding failed", exc_info=True)
        return

    if hits:
        conditions.predicates = hits
        conditions.predicate_family = _dominant_family(hits) or conditions.predicate_family
        conditions.predicate_source = "embedding"


__all__ = ["resolve_predicates"]
