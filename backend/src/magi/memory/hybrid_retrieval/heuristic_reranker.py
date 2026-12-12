"""Heuristic reranking backend for hybrid memory retrieval."""

from __future__ import annotations

import math
import time
from typing import Any, Dict, List

from ..evidence import EvidenceClass
from ..evidence.policy import _POLICY_MATRIX
from .answerability import (
    extract_query_phrases,
    extract_query_tokens,
    extract_quoted_spans,
)
from ..evidence.recall import is_conversation_only, requests_conversation
from magi.memory.answering.window import newest_timeline_first
from .fts_utils import CHINESE_GRAMMATICAL_PARTICLES
from .reranker_base import BaseRetrievalReranker, NoopRetrievalReranker
from .reranker_utils import (
    _best_distance,
    _identifier_key_for_layer,
    _recency_bonus,
    _secondary_timestamp,
)


# Default evidence weight for L2 edges with NULL evidence_class (rows that
# pre-date the evidence-aware backfill). Sits between USER_SELF_REPORT (1.0)
# and ASSISTANT_QUOTE (0.0) so pre-backfill rows compete fairly with
# backfilled ones but still lose to declared user self-reports.
_DEFAULT_EVIDENCE_WEIGHT = 0.5


def _evidence_weight(label: str | None) -> float:
    """Look up the evidence_weight prior for an L2 edge's evidence_class label.

    Unknown or NULL labels fall back to ``_DEFAULT_EVIDENCE_WEIGHT`` so that
    pre-backfill rows are neither boosted nor zeroed out.
    """
    if not label:
        return _DEFAULT_EVIDENCE_WEIGHT
    try:
        cls = EvidenceClass.from_value(label)
    except ValueError:
        return _DEFAULT_EVIDENCE_WEIGHT
    decision = _POLICY_MATRIX.get(cls)
    if decision is None:
        return _DEFAULT_EVIDENCE_WEIGHT
    return float(decision.evidence_weight)


def _l1_evidence_weight(label: str | None) -> float:
    """evidence_weight prior for L1 events.

    Differs from the L2 helper: missing/unknown evidence_class returns 1.0 (no
    penalty), so un-backfilled rows are never down-ranked. Only explicitly
    classified rows take their policy weight. This keeps the prior a pure
    down-weight on KNOWN low-authority evidence — zero collateral damage on
    legacy data.
    """
    if not label:
        return 1.0
    try:
        cls = EvidenceClass.from_value(label)
    except ValueError:
        return 1.0
    # UNKNOWN is intentionally neutral (1.0). It is not in _POLICY_MATRIX today,
    # but the explicit guard keeps that contract even if a row were ever added.
    if cls == EvidenceClass.UNKNOWN:
        return 1.0
    decision = _POLICY_MATRIX.get(cls)
    return float(decision.evidence_weight) if decision is not None else 1.0


def _l1_vector_relevance(
    candidates: list[dict[str, Any]], distances: dict[str, float],
) -> dict[str, float]:
    """Compare distances within the filtered rerank window on the current query."""
    usable = {}
    for item in candidates:
        event_id = str(item.get("event_id") or "")
        distance = distances.get(event_id)
        if distance is not None and math.isfinite(distance) and distance >= 0:
            usable[event_id] = distance
    if not usable:
        return {}
    # A farther tail should not inflate similarity for the same nearest neighbors.
    ordered = sorted(usable.values())
    worst = ordered[min(len(ordered), 20) - 1]
    if math.isclose(min(usable.values()), worst, rel_tol=1e-6):
        return {}
    # Distances from a single hit or an equidistant set provide no separation.
    # Near-ties stay near-ties regardless of the vector backend's distance units.
    return {event_id: max(0.0, (worst - distance) / worst) for event_id, distance in usable.items()}


class HeuristicRetrievalReranker(BaseRetrievalReranker):
    """Rule-based reranker shared across memory layers."""

    async def rerank(
        self,
        *,
        layer: str,
        results: List[Dict[str, Any]],
        query: str,
        fused_scores: Dict[str, float],
        l1_vector_distances: dict[str, float] | None = None,
    ) -> List[Dict[str, Any]]:
        if not results:
            return []
        if not self._enabled_for_layer(layer):
            return await NoopRetrievalReranker(self._config).rerank(
                layer=layer,
                results=results,
                query=query,
                fused_scores=fused_scores,
            )

        self._rerank_now = time.time()
        top_k = max(1, int(self._config.reranker_top_k))
        rerank_slice = list(results[:top_k])
        remainder = list(results[top_k:])
        if layer == "L1":
            vector_relevance = _l1_vector_relevance(rerank_slice, l1_vector_distances or {})
            scored = [
                self._score_l1_item(
                    item=item, query=query, fused_scores=fused_scores,
                    vector_relevance=(
                        vector_relevance.get(str(item.get("event_id") or ""), 0.0) if vector_relevance else None
                    ),
                )
                for item in rerank_slice
            ]
        else:
            scored = [
                self._score_item(layer=layer, item=item, query=query, fused_scores=fused_scores)
                for item in rerank_slice
            ]
        scored.sort(
            key=lambda pair: (
                pair[0],
                _secondary_timestamp(pair[1]),
            ),
            reverse=True,
        )
        reranked = [item for _, item in scored]
        remainder_annotated = await NoopRetrievalReranker(self._config).rerank(
            layer=layer,
            results=remainder,
            query=query,
            fused_scores=fused_scores,
        )
        return reranked + remainder_annotated

    def _score_item(
        self,
        *,
        layer: str,
        item: Dict[str, Any],
        query: str,
        fused_scores: Dict[str, float],
    ) -> tuple[float, Dict[str, Any]]:
        if layer == "L3":
            return self._score_l3_item(item=item, query=query, fused_scores=fused_scores)
        if layer == "L4":
            return self._score_l4_item(item=item, query=query, fused_scores=fused_scores)
        return self._score_generic_item(layer=layer, item=item, query=query, fused_scores=fused_scores)

    def _score_l1_item(
        self,
        *,
        item: Dict[str, Any],
        query: str,
        fused_scores: Dict[str, float],
        vector_relevance: float | None,
    ) -> tuple[float, Dict[str, Any]]:
        query_tokens = extract_query_tokens(query)
        query_phrases = extract_query_phrases(query_tokens)
        overlap_tokens = [
            token for token in query_tokens if token not in CHINESE_GRAMMATICAL_PARTICLES
        ]
        quoted_phrases = extract_quoted_spans(query)
        content = str(item.get("content") or "")
        lowered = content.lower()
        content_token_sequence = extract_query_tokens(content)
        content_tokens = set(content_token_sequence)
        normalized_content = " ".join(content_token_sequence)
        matched_tokens = [token for token in overlap_tokens if token in content_tokens]
        phrase_hits = [phrase for phrase in query_phrases if phrase and phrase in lowered]
        quoted_phrase_hits = [
            phrase for phrase in quoted_phrases if phrase and phrase in normalized_content
        ]

        item_id = str(item.get("event_id") or "")
        base_rrf_score = float(fused_scores.get(item_id, 0.0))
        author_type = str(item.get("author_type") or "").strip().lower()
        role_bias = 0.35 if author_type == "user" else (-0.1 if author_type == "assistant" else 0.0)
        token_overlap = (len(matched_tokens) / len(overlap_tokens)) if overlap_tokens else 0.0
        phrase_score = min(len(phrase_hits), 3) * 0.25
        quoted_phrase_weight = 0.45 if author_type == "user" else 0.15
        quoted_phrase_score = min(len(quoted_phrase_hits), 2) * quoted_phrase_weight

        verbosity_penalty = 0.0
        if author_type == "assistant" and len(content) > 240:
            verbosity_penalty = min((len(content) - 240) / 600.0, 0.25)
        path_ranks = item.get("_path_ranks") or {}
        vector_rank = path_ranks.get("vector")
        lexical = token_overlap
        semantic = 0.0
        if vector_relevance is not None:
            # Discount isolated generic words. Saturate distance separation so
            # one distant outlier cannot make every neighbor a strong match.
            lexical = token_overlap ** 1.5
            # For an explicit latest question tiny distance differences between
            # comparable observations should not overrule the date.
            decay = math.sqrt(2 / (1 + vector_rank)) if vector_rank and not newest_timeline_first(query) else 1.0
            semantic = 0.65 * decay * vector_relevance / (vector_relevance + 0.06)
        relevance = base_rrf_score + max(lexical, semantic) + phrase_score + quoted_phrase_score
        age_factor = _recency_bonus(item.get("timestamp"), now=getattr(self, "_rerank_now", None))
        # A vector lookup returns neighbors even when they barely match the query.
        # Let freshness amplify their relevance without making it a match by itself.
        if vector_relevance is not None:
            age_factor *= 1.0 if newest_timeline_first(query) else 0.15
            recency_bonus = relevance * age_factor
        else:
            recency_bonus = age_factor
        unweighted_score = relevance + recency_bonus + role_bias - verbosity_penalty
        # Evidence-class prior: down-weight KNOWN low-authority L1 events.
        # Applied to the positive score only — a negative score is already
        # bottom-ranked, and scaling it by a <1 weight would perversely raise
        # it. Unknown/missing class -> weight 1.0 (see _l1_evidence_weight).
        evidence_weight = _l1_evidence_weight(item.get("evidence_class"))
        if is_conversation_only(item):
            evidence_weight = 1.0 if requests_conversation(query) else 0.0
        final_score = unweighted_score * evidence_weight if unweighted_score > 0 else unweighted_score
        trace = {
            "backend": "heuristic",
            "base_rrf_score": round(base_rrf_score, 6),
            "role_bias": role_bias,
            "token_overlap": round(token_overlap, 6),
            "phrase_hits": phrase_hits,
            "quoted_phrase_hits": quoted_phrase_hits,
            "recency_bonus": round(recency_bonus, 6),
            "verbosity_penalty": round(verbosity_penalty, 6),
            "matched_tokens": matched_tokens,
            "evidence_weight": round(evidence_weight, 6),
            "unweighted_score": round(unweighted_score, 6),
        }
        if vector_relevance is not None:
            trace["vector_relevance"] = round(vector_relevance, 6)
            trace["semantic_score"] = round(semantic, 6)
        trace.update({f"{name}_rank": rank for name, rank in path_ranks.items()})
        enriched = dict(item)
        enriched.pop("_path_ranks", None)
        enriched["retrieval_score"] = final_score
        enriched["retrieval_trace"] = trace
        enriched["reranker_backend"] = "heuristic"
        enriched["reranker_score"] = final_score
        return final_score, enriched

    def _score_l3_item(
        self,
        *,
        item: Dict[str, Any],
        query: str,
        fused_scores: Dict[str, float],
    ) -> tuple[float, Dict[str, Any]]:
        text = "\n".join(
            part
            for part in [
                str(item.get("summary_type") or "").strip(),
                str(item.get("summary_category") or "").strip(),
                str(item.get("content") or "").strip(),
            ]
            if part
        )
        return self._score_generic_text_item(
            layer="L3",
            item=item,
            item_id=str(item.get("summary_id") or ""),
            text=text,
            query=query,
            fused_scores=fused_scores,
        )

    def _score_l4_item(
        self,
        *,
        item: Dict[str, Any],
        query: str,
        fused_scores: Dict[str, float],
    ) -> tuple[float, Dict[str, Any]]:
        text = "\n".join(
            part
            for part in [
                str(item.get("skill_name") or "").strip(),
                str(item.get("skill_category") or "").strip(),
                str(item.get("optimized_prompt") or "").strip(),
            ]
            if part
        )
        return self._score_generic_text_item(
            layer="L4",
            item=item,
            item_id=str(item.get("skill_id") or ""),
            text=text,
            query=query,
            fused_scores=fused_scores,
        )

    def _score_generic_item(
        self,
        *,
        layer: str,
        item: Dict[str, Any],
        query: str,
        fused_scores: Dict[str, float],
    ) -> tuple[float, Dict[str, Any]]:
        item_id = str(item.get(_identifier_key_for_layer(layer)) or "")
        text = str(item.get("content") or "")
        return self._score_generic_text_item(
            layer=layer,
            item=item,
            item_id=item_id,
            text=text,
            query=query,
            fused_scores=fused_scores,
        )

    def _score_generic_text_item(
        self,
        *,
        layer: str,
        item: Dict[str, Any],
        item_id: str,
        text: str,
        query: str,
        fused_scores: Dict[str, float],
    ) -> tuple[float, Dict[str, Any]]:
        query_tokens = extract_query_tokens(query)
        query_phrases = extract_query_phrases(query_tokens)
        lowered = text.lower()
        content_tokens = set(extract_query_tokens(text))
        matched_tokens = [token for token in query_tokens if token in content_tokens]
        phrase_hits = [phrase for phrase in query_phrases if phrase and phrase in lowered]
        matched_chunks = item.get("matched_chunks") if isinstance(item.get("matched_chunks"), list) else []
        best_distance = _best_distance(item, matched_chunks)
        token_overlap = (len(matched_tokens) / len(query_tokens)) if query_tokens else 0.0
        phrase_score = min(len(phrase_hits), 3) * 0.22
        chunk_bonus = min(len(matched_chunks), 3) * 0.08
        distance_bonus = max(0.0, 0.3 - best_distance) if best_distance is not None else 0.0
        generic_penalty = 0.0
        if "general" in lowered or "broad advice" in lowered:
            generic_penalty += 0.12

        ts_value = _secondary_timestamp(item)
        recency_bonus = _recency_bonus(ts_value if ts_value > 0 else None, now=getattr(self, "_rerank_now", None))

        base_rrf_score = float(fused_scores.get(item_id, 0.0))
        unweighted_score = (
            base_rrf_score
            + token_overlap
            + phrase_score
            + chunk_bonus
            + distance_bonus
            + recency_bonus
            - generic_penalty
        )

        # Apply evidence_weight as a multiplicative prior on L2 edges only.
        # evidence_class is an L2-specific column; for other layers the prior
        # is a no-op (weight = 1.0).
        if layer == "L2":
            evidence_weight = _evidence_weight(item.get("evidence_class"))
        else:
            evidence_weight = 1.0
        final_score = unweighted_score * evidence_weight

        trace = {
            "backend": "heuristic",
            "layer": layer,
            "base_rrf_score": round(base_rrf_score, 6),
            "token_overlap": round(token_overlap, 6),
            "phrase_hits": phrase_hits,
            "matched_tokens": matched_tokens,
            "chunk_bonus": round(chunk_bonus, 6),
            "best_distance": best_distance,
            "distance_bonus": round(distance_bonus, 6),
            "recency_bonus": round(recency_bonus, 6),
            "generic_penalty": round(generic_penalty, 6),
            "evidence_weight": round(evidence_weight, 6),
            "unweighted_score": round(unweighted_score, 6),
        }
        enriched = dict(item)
        enriched["retrieval_score"] = final_score
        enriched["retrieval_trace"] = trace
        enriched["reranker_backend"] = "heuristic"
        enriched["reranker_score"] = final_score
        return final_score, enriched


__all__ = ["HeuristicRetrievalReranker"]
