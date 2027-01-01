"""Result fusion: deduplication and token-budget truncation."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any, Dict, List

from magi.llm.window_budget import estimate_context_tokens
from magi.memory.answering.window import memory_window_budget
from .candidate_pool import merge_reviewed_matches, prefer_qualified_lead
from .evidence_selection import distinct_leads, is_single_fact
from .fusion_window import compact_anchor_metadata, fit_fusion_window, mark_anchor_overflow
from .models import RetrievalConfig, RetrievalPayload
from .recorded_value import observation_anchor

logger = logging.getLogger(__name__)


def estimate_tokens(items: List[Dict[str, Any]], char_per_token: float = 3.0) -> int:
    """Estimate token count from a list of dict items using char-ratio."""
    total_chars = 0
    for item in items:
        for v in item.values():
            total_chars += len(str(v))
    return int(total_chars / char_per_token)


def truncate_to_budget(
    items: List[Dict[str, Any]],
    budget_tokens: float,
    char_per_token: float = 3.0,
) -> List[Dict[str, Any]]:
    """Truncate a list of items to fit within a token budget."""
    if budget_tokens <= 0:
        return []
    result: list[Dict[str, Any]] = []
    used = 0.0
    for item in items:
        item_tokens = estimate_tokens([item], char_per_token)
        if used + item_tokens > budget_tokens:
            continue
        result.append(item)
        used += item_tokens
    return result


def preserve_l1_rerank_window(items: list[dict[str, Any]], backend_for: Callable[[dict[str, Any]], object]) -> None:
    """Keep reviewed hits ahead of their raw-RRF tail in an ordered L1 list.

    Only rearrange slots occupied by retrieval hits. Context and archive
    supplements have independent scores and retain their positions.
    """
    slots: list[int] = []
    reviewed: list[dict[str, Any]] = []
    tail: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        backend = backend_for(item)
        if backend == "noop":
            tail.append(item)
        elif backend:
            reviewed.append(item)
        else:
            continue
        slots.append(index)
    if reviewed and tail:
        for index, item in zip(slots, reviewed + tail, strict=True):
            items[index] = item


class ResultFusion:
    """Deduplicate and apply token-budget truncation to RetrievalPayload."""

    def __init__(self, config: RetrievalConfig | None = None) -> None:
        self._config = config or RetrievalConfig()

    def apply(
        self,
        payload: RetrievalPayload,
        max_tokens: int | None = None,
        *,
        question: str = "",
        finding_limit: int | None = None,
    ) -> RetrievalPayload:
        """Deduplicate and truncate payload within token budget."""
        # 1. Dedup
        payload = self._dedup(payload)

        # 2. Token budget truncation
        ceiling = self._config.default_max_tokens if max_tokens is None else max(0, max_tokens)
        window = memory_window_budget(self._config.answer_model_context)
        budget = min(ceiling, max(0, window.input_capacity - estimate_context_tokens(question)))
        ranked = self._rank_l1_items(payload.l1_events)
        selected = prefer_qualified_lead(ranked)
        if is_single_fact(payload):
            selected = distinct_leads(selected)
        if selected is not ranked:
            payload.trace["ordered_l1_evidence"] = True
            ranked = selected
        payload.l1_events = ranked
        if finding_limit is not None:
            # The host still needs full provenance for visibility checks, field eligibility,
            # conflict resolution, and plugin artifacts. Charge only projected findings.
            anchor = observation_anchor(question, ranked, payload.trace)
            if anchor is not None:
                ranked = [anchor, *(row for row in ranked if row is not anchor)]
            payload.l1_events = ranked[:max(0, min(100, finding_limit))]
            payload.trace["finding_input_capacity"] = min(ceiling, window.input_capacity)
            self.fit_window(payload, question)
            return payload
        primary = observation_anchor(question, payload.l1_events, payload.trace)
        if primary is None:
            primary = next(iter(ranked), None)
        cpt = self._config.char_per_token_ratio
        def select(available: int) -> None:
            self._apply_budget(
                payload, available, cpt, self._config.l0_max_tokens, self._config.l0_budget_ratio,
                self._config.l1_budget_ratio, self._config.l2_budget_ratio, self._config.l3_budget_ratio,
            )

        select(budget)
        if primary is not None and (not payload.l1_events or payload.l1_events[0] is not primary):
            candidate = primary
            if estimate_tokens([candidate], cpt) > budget:
                candidate = compact_anchor_metadata(primary)
            cost = min(estimate_tokens([candidate], cpt), estimate_context_tokens(candidate))
            if cost > budget:
                mark_anchor_overflow(payload)
                return payload
            payload.l1_events = [item for item in payload.l1_events if item is not primary]
            select(budget - cost)
            payload.l1_events.insert(0, candidate)
        self.fit_window(payload, question)
        return payload

    def fit_window(self, payload: RetrievalPayload, question: str) -> None:
        fit_fusion_window(payload, question, memory_window_budget(self._config.answer_model_context))

    def _dedup(self, payload: RetrievalPayload) -> RetrievalPayload:
        """Remove duplicate items across layers."""
        # L1 events: dedup by event_id
        payload.l1_events = merge_reviewed_matches(payload.l1_events)

        # L2 entity cards: dedup by entity_id
        payload.l2_entity_cards = self._dedup_by_key(payload.l2_entity_cards, "entity_id")
        payload.l2_assertions = self._dedup_by_key(payload.l2_assertions, "assertion_id")
        payload.l2_experiences = self._dedup_by_key(payload.l2_experiences, "experience_id")

        # L3 reflections: dedup by summary_id or id
        payload.l3_reflections = self._dedup_by_key(payload.l3_reflections, "summary_id", "id")

        # L4 procedures: dedup by id
        payload.l4_procedures = self._dedup_by_key(payload.l4_procedures, "id")

        return payload

    @staticmethod
    def _dedup_by_key(items: List[Dict[str, Any]], *keys: str) -> List[Dict[str, Any]]:
        """Dedup a list of dicts by the first matching key."""
        seen: set[str] = set()
        result: list[Dict[str, Any]] = []
        for item in items:
            item_id = None
            for key in keys:
                if key in item:
                    item_id = str(item[key])
                    break
            if item_id is None:
                logger.debug("Dedup: item without any expected key (%s), passing through", keys)
                result.append(item)
                continue
            if item_id not in seen:
                seen.add(item_id)
                result.append(item)
        return result

    @staticmethod
    def _apply_budget(
        payload: RetrievalPayload,
        budget: int,
        char_per_token: float,
        l0_max_tokens: int,
        l0_budget_ratio: float,
        l1_budget_ratio: float = 0.5,
        l2_budget_ratio: float = 0.4,
        l3_budget_ratio: float = 0.4,
    ) -> RetrievalPayload:
        """Apply token budget in priority order: L0 > L1 > L2 > L3 > L4.

        L1 events are the factual foundation of personal memory and get
        first pick after L0 working context.  L2 entity knowledge, L3
        reflections, and L4 procedures share the remainder.
        """
        refill_fields = (
            "l1_events", "l2_entity_cards", "l2_relationships", "l2_assertions", "l2_experiences",
            "l3_reflections", "l4_procedures",
        )
        candidates = {name: list(getattr(payload, name)) for name in refill_fields}
        # Expanded query plans can append reviewed hits after an earlier plan's tail.
        preserve_l1_rerank_window(candidates["l1_events"], lambda item: item.get("reranker_backend"))
        remaining = float(budget)
        remaining = ResultFusion._apply_l0_budget(
            payload,
            remaining,
            char_per_token,
            l0_max_tokens,
            l0_budget_ratio,
        )
        remaining = ResultFusion._apply_l1_budget(
            payload, remaining, char_per_token, l1_budget_ratio
        )
        remaining = ResultFusion._apply_l2_budget(
            payload, remaining, char_per_token, l2_budget_ratio
        )
        remaining = ResultFusion._apply_l3_budget(
            payload, remaining, char_per_token, l3_budget_ratio
        )
        ResultFusion._apply_l4_budget(payload, remaining, char_per_token)

        remaining = budget - estimate_tokens(payload.l0_workbench, char_per_token) - sum(
            estimate_tokens(getattr(payload, name), char_per_token) for name in refill_fields
        )
        for name in refill_fields:
            selected = getattr(payload, name)
            retained = {id(item) for item in selected}
            for item in candidates[name]:
                cost = estimate_tokens([*selected, item], char_per_token) - estimate_tokens(selected, char_per_token)
                if id(item) not in retained and cost <= remaining:
                    selected.append(item)
                    remaining -= cost

        return payload

    @staticmethod
    def _apply_l0_budget(
        payload: RetrievalPayload,
        remaining: float,
        char_per_token: float,
        l0_max_tokens: int,
        l0_budget_ratio: float,
    ) -> float:
        l0_budget = min(float(max(l0_max_tokens, 0)), remaining * max(l0_budget_ratio, 0.0))
        payload.l0_workbench = truncate_to_budget(payload.l0_workbench, l0_budget, char_per_token)
        return remaining - estimate_tokens(payload.l0_workbench, char_per_token)

    @staticmethod
    def _apply_l1_budget(
        payload: RetrievalPayload,
        remaining: float,
        char_per_token: float,
        l1_budget_ratio: float,
    ) -> float:
        payload.l1_events = ResultFusion._truncate_l1_with_session_coverage(
            payload.l1_events,
            remaining * l1_budget_ratio,
            char_per_token,
        )
        return remaining - estimate_tokens(payload.l1_events, char_per_token)

    @staticmethod
    def _apply_l2_budget(
        payload: RetrievalPayload,
        remaining: float,
        char_per_token: float,
        l2_budget_ratio: float,
    ) -> float:
        l2_budget = remaining * l2_budget_ratio
        l2_all = ResultFusion._l2_items(payload)
        if estimate_tokens(l2_all, char_per_token) > l2_budget:
            ResultFusion._truncate_l2_sections(payload, l2_budget, char_per_token)
            l2_all = ResultFusion._l2_items(payload)
        return remaining - estimate_tokens(l2_all, char_per_token)

    @staticmethod
    def _truncate_l2_sections(
        payload: RetrievalPayload,
        l2_budget: float,
        char_per_token: float,
    ) -> None:
        payload.l2_experiences = truncate_to_budget(
            payload.l2_experiences, l2_budget * 0.35, char_per_token
        )
        l2_budget_left = l2_budget - estimate_tokens(payload.l2_experiences, char_per_token)
        payload.l2_entity_cards = truncate_to_budget(
            payload.l2_entity_cards, l2_budget_left * 0.25, char_per_token
        )
        l2_budget_left -= estimate_tokens(payload.l2_entity_cards, char_per_token)
        payload.l2_relationships = truncate_to_budget(
            payload.l2_relationships, l2_budget_left * 0.5, char_per_token
        )
        l2_budget_left -= estimate_tokens(payload.l2_relationships, char_per_token)
        payload.l2_assertions = truncate_to_budget(
            payload.l2_assertions, l2_budget_left, char_per_token
        )

    @staticmethod
    def _l2_items(payload: RetrievalPayload) -> List[Dict[str, Any]]:
        return (
            payload.l2_experiences
            + payload.l2_entity_cards
            + payload.l2_relationships
            + payload.l2_assertions
        )

    @staticmethod
    def _apply_l3_budget(
        payload: RetrievalPayload,
        remaining: float,
        char_per_token: float,
        l3_budget_ratio: float,
    ) -> float:
        payload.l3_reflections = truncate_to_budget(
            payload.l3_reflections,
            remaining * l3_budget_ratio,
            char_per_token,
        )
        return remaining - estimate_tokens(payload.l3_reflections, char_per_token)

    @staticmethod
    def _apply_l4_budget(
        payload: RetrievalPayload,
        remaining: float,
        char_per_token: float,
    ) -> None:
        payload.l4_procedures = truncate_to_budget(
            payload.l4_procedures,
            remaining,
            char_per_token,
        )

    @staticmethod
    def _truncate_l1_with_session_coverage(
        items: List[Dict[str, Any]],
        budget_tokens: float,
        char_per_token: float,
    ) -> List[Dict[str, Any]]:
        """Truncate L1 while preserving high-value anchors across sessions when possible."""
        if budget_tokens <= 0 or not items:
            return []

        ranked_items = items
        best_by_session: dict[str, Dict[str, Any]] = {}
        for item in ranked_items:
            session_id = str(item.get("session_id") or "").strip()
            if not session_id:
                continue
            best_by_session.setdefault(session_id, item)

        selected: list[Dict[str, Any]] = []
        used = 0.0
        selected_ids: set[str] = set()

        for item in best_by_session.values():
            item_id = str(item.get("event_id") or "")
            item_tokens = estimate_tokens([item], char_per_token)
            if used + item_tokens > budget_tokens:
                continue
            selected.append(item)
            used += item_tokens
            if item_id:
                selected_ids.add(item_id)

        for item in ranked_items:
            item_id = str(item.get("event_id") or "")
            if item_id and item_id in selected_ids:
                continue
            item_tokens = estimate_tokens([item], char_per_token)
            if used + item_tokens > budget_tokens:
                continue
            selected.append(item)
            used += item_tokens
            if item_id:
                selected_ids.add(item_id)

        return selected

    @staticmethod
    def _rank_l1_items(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Rank L1 items by answerability-oriented metadata before truncation."""

        def _sort_key(item: Dict[str, Any]) -> tuple[float, float, int]:
            retrieval_score = float(item.get("retrieval_score") or 0.0)
            timestamp = float(item.get("timestamp") or 0.0)
            author_bonus = 1 if str(item.get("author_type") or "").strip().lower() == "user" else 0
            return (retrieval_score, timestamp, author_bonus)

        ranked = sorted(items, key=_sort_key, reverse=True)
        preserve_l1_rerank_window(ranked, lambda item: item.get("reranker_backend"))
        return ranked
