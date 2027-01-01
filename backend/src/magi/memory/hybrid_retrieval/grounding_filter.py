"""Review a governed retrieval page with the configured model.

Listwise review uses a single index space over L1 events and L2 relationships.
A failed judgment preserves both lists. Single-fact review asks for support on
leading originals and cannot remove any candidate. The filter checks visibility
for its own model audience before dispatch.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any

from ...config.models import ThinkingDepth
from magi.utils.diagnostic_logging import full_content_logging_enabled

from .debug_detail import event_records, log_detail, relationship_records
from ..fact_guidance import review_question
from ..use_context import current_use, native_chat
from .grounding_filter_prompt import (
    CONTENT_CAP_CHARS,
    FACT_VERIFICATION_PROMPT,
    OBSERVATION_PROMPT,
    OWNER_CONTEXT_PROMPT,
    SUBJECT_LINK_PROMPT,
    SYSTEM_PROMPT as _SYSTEM_PROMPT,
    build_unified_prompt_payload as _build_unified_prompt_payload,
    parse_keep_response as _parse_keep_response,
    response_object,
    verified_details,
)
from .model_egress import prepare_model_prompt, should_mask_model_previews
from .retained_scope import current_retained_scope
from .recall_shape import requests_latest_observation
from .models import RetrievalPayload, RetrievalQuery
from .observations import bind_observations, observation_timestamp

logger = logging.getLogger(__name__)


def _diagnostic_text(value: Any) -> Any:
    if full_content_logging_enabled():
        return value
    return "[content omitted by diagnostics setting]"


# Keep review requests bounded per evidence type.
MIN_CANDIDATES_TO_FILTER = 1
LISTWISE_LIMIT_PER_TYPE = 60
# For bounded fact lookups the model verifies leading originals. It does
# not eliminate other candidates, so the rest never needs to leave the host.
FACT_VERIFICATION_LIMIT = 16


@dataclass(slots=True)
class _GroundingCandidateWindow:
    query: str
    events: list[dict[str, Any]]
    rels: list[dict[str, Any]]
    sliced_events: list[dict[str, Any]]
    sliced_rels: list[dict[str, Any]]
    total: int
    latest_observation: bool
    planned_for_day: str | None
    verify_only: bool
    owner_context: list[dict[str, Any]]
    complete_window: bool
    linked_subject_ids: frozenset[str]


@dataclass(slots=True)
class _ParsedGroundingResponse:
    kept_indices: list[int]
    why: str | None
    valid_ev_indices: list[int]
    valid_rel_indices: list[int]
    event_count: int

    @property
    def has_valid_indices(self) -> bool:
        return bool(self.valid_ev_indices or self.valid_rel_indices)


@dataclass(slots=True)
class _GroundingResponseContext:
    payload: RetrievalPayload
    query: str
    events: list[dict[str, Any]]
    rels: list[dict[str, Any]]
    sliced_events: list[dict[str, Any]]
    sliced_rels: list[dict[str, Any]]
    total: int
    elapsed_ms: float


def _owner_context(events: list[dict[str, Any]], bundles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Supply only governed neighbors. They can limit a claim but cannot be cited as hits."""
    use = current_use()
    if not use:
        return []
    scope = current_retained_scope()
    seen = {event.get("event_id") for event in events}
    context = []
    for bundle in bundles:
        session = bundle.get("session_id")
        near = [
            i for i, event in enumerate(events, 1)
            if session and event.get("session_id") == session and native_chat(event)
            and event.get("event_id") in bundle.get("hit_event_ids", ())
        ]
        if not near:
            continue
        for row in bundle.get("answer_events", ()):
            key = row.get("event_id")
            if (
                key and key not in seen and row.get("session_id") == session
                and native_chat(row) and row.get("author_type") == "user" and use.allows_event(row)
                and row.get("correction_status") not in ("later_corrected", "unknown")
                and (scope is None or scope.allows(row))
            ):
                context.append({**row, "near": near})
                seen.add(key)
    return context


class GroundingFilter:
    """Judge event and relationship candidates while preserving provenance."""

    def __init__(
        self,
        *,
        llm_bridge: Any | None,
        timeout_seconds: float = 3.0,
        enabled: bool = True,
        min_candidates: int = MIN_CANDIDATES_TO_FILTER,
    ) -> None:
        self._bridge = llm_bridge
        self._timeout = float(timeout_seconds)
        self._enabled = bool(enabled) and llm_bridge is not None
        self._min_candidates = max(MIN_CANDIDATES_TO_FILTER, int(min_candidates))

    async def apply(
        self,
        payload: RetrievalPayload,
        request: RetrievalQuery,
    ) -> RetrievalPayload:
        """Filter L1 events and L2 relationships in one pass, returning payload."""
        if not self._enabled:
            return payload

        bundles = payload.l1_evidence_bundles
        if scope := current_retained_scope():
            payload = scope.restrict(payload)
        window = self._candidate_window(payload, request, bundles)
        skip_reason = self._skip_reason(window, payload.resolved_mode or request.query_mode)
        if skip_reason is not None:
            self._write_skip_trace(
                payload,
                query=window.query,
                reason=skip_reason,
                input_count=window.total,
            )
            return payload

        prompt_payload = prepare_model_prompt(
            self._bridge, self._build_logged_prompt(window),
            records=(*window.sliced_events, *window.sliced_rels, *window.owner_context),
        )
        if prompt_payload is None:
            self._write_skip_trace(
                payload, query=window.query, reason="recipient_privacy", input_count=window.total,
            )
            return payload
        system_prompt, temperature = self._review_options(window)
        raw, elapsed_ms = await self._call_grounding_llm(
            payload=payload,
            prompt_payload=prompt_payload,
            total=window.total,
            system_prompt=system_prompt,
            temperature=temperature,
            max_tokens=max(512, window.total * 32) if window.latest_observation else 512,
        )
        if raw is None:
            return payload

        if window.latest_observation:
            comparison = bind_observations(
                response_object(raw), window.sliced_events, content_cap=CONTENT_CAP_CHARS,
            )
            if comparison is None:
                self._write_degraded_trace(
                    payload, total=window.total, reason="bad_response_shape", elapsed_ms=elapsed_ms,
                )
                return payload
            payload.l1_events = comparison.events
            payload.trace["ordered_l1_evidence"] = True
            payload.trace["grounding_filter"] = {
                "applied": True, "input_count": window.total, "kept_events": len(comparison.events),
                "kept_count": len(comparison.events), "elapsed_ms": round(elapsed_ms, 1),
            }
            if comparison.latest and not payload.trace.get("observation_window_incomplete"):
                payload.trace["latest_observation"] = comparison.latest
            return payload

        if window.verify_only:
            review = verified_details(raw, window.sliced_events)
            if not review:
                review = {"degraded_reason": "bad_response_shape"}
            elif not window.complete_window:
                review["usable"] = False
            payload.trace["fact_verification"] = {
                **review,
                "input_count": window.total, "verified_count": len(review.get("details", [])),
                "elapsed_ms": round(elapsed_ms, 1),
            }
            return payload

        return self._apply_llm_response(
            context=_GroundingResponseContext(
                payload=payload,
                query=window.query,
                events=window.events,
                rels=window.rels,
                sliced_events=window.sliced_events,
                sliced_rels=window.sliced_rels,
                total=window.total,
                elapsed_ms=elapsed_ms,
            ),
            raw=raw,
        )

    @staticmethod
    def _review_options(window: _GroundingCandidateWindow) -> tuple[str, float]:
        if window.verify_only:
            note = OWNER_CONTEXT_PROMPT if window.owner_context else ""
            link = SUBJECT_LINK_PROMPT if window.linked_subject_ids else ""
            return FACT_VERIFICATION_PROMPT + note + link, 0.0
        # The page only needs comparable events. Preserve the full verification
        # contract for answer projection, mixed evidence and planned dates.
        if window.latest_observation:
            return OBSERVATION_PROMPT, 0.0
        return _SYSTEM_PROMPT, 0.2

    def _candidate_window(
        self,
        payload: RetrievalPayload,
        request: RetrievalQuery,
        bundles: list[dict[str, Any]],
    ) -> _GroundingCandidateWindow:
        query = str(request.query or "").strip()
        events = payload.l1_events or []
        rels = payload.l2_relationships or []
        planned_for_day = payload.trace.get("planned_for_day")
        latest = (
            requests_latest_observation(payload.trace)
            and not rels and not planned_for_day
        )
        if latest:
            # Show corrections in event order even when relevance ranking interleaves subjects.
            events = sorted(events, key=lambda event: observation_timestamp(event) or 0)
        question = None if planned_for_day else review_question(request, payload.trace)
        verify_only = bool(question and events and not rels)
        if verify_only and question:
            query = question
        sliced_events = events[:FACT_VERIFICATION_LIMIT if verify_only else LISTWISE_LIMIT_PER_TYPE]
        sliced_rels = rels[:LISTWISE_LIMIT_PER_TYPE]
        neighbors = _owner_context(sliced_events, bundles) if verify_only else []
        available = FACT_VERIFICATION_LIMIT - len(sliced_events)
        context = [
            row for row in neighbors[:max(0, available)]
            if isinstance(row.get("content"), str) and len(row["content"]) <= CONTENT_CAP_CHARS
            and prepare_model_prompt(self._bridge, row["content"], records=(row,)) is not None
        ]
        return _GroundingCandidateWindow(
            query=query,
            events=events,
            rels=rels,
            sliced_events=sliced_events,
            sliced_rels=sliced_rels,
            total=len(sliced_events) + len(sliced_rels),
            planned_for_day=planned_for_day,
            latest_observation=latest,
            verify_only=verify_only,
            owner_context=context,
            complete_window=len(sliced_events) == len(events) and len(context) == len(neighbors),
            linked_subject_ids=frozenset(payload.trace.get("linked_subject_event_ids", ())),
        )

    def _skip_reason(self, window: _GroundingCandidateWindow, mode: str | None) -> str | None:
        if window.latest_observation and not window.complete_window:
            return "incomplete_observation_window"
        needs_review = window.verify_only or window.latest_observation or window.planned_for_day
        minimum = 1 if needs_review or (mode == "exact_fact" and window.total == 1) else self._min_candidates
        available = len(window.events) if window.verify_only else window.total
        if available < minimum:
            return "trivial_count" if window.total < MIN_CANDIDATES_TO_FILTER else "below_candidate_threshold"
        if not window.query:
            return "empty_query"
        return None

    def _build_logged_prompt(self, window: _GroundingCandidateWindow) -> str:
        prompt_payload = _build_unified_prompt_payload(
            window.query,
            window.sliced_events,
            window.sliced_rels,
            latest_observation=window.latest_observation,
            planned_for_day=window.planned_for_day,
            mask_truncated_values=should_mask_model_previews(self._bridge),
            linked_subject_ids=window.linked_subject_ids,
            owner_context=window.owner_context,
        )
        self._log_input_detail(
            query=window.query,
            events=window.events,
            rels=window.rels,
            sliced_events=window.sliced_events,
            sliced_rels=window.sliced_rels,
            prompt_payload=prompt_payload,
        )
        return prompt_payload

    def _write_skip_trace(
        self,
        payload: RetrievalPayload,
        *,
        query: str,
        reason: str,
        input_count: int,
    ) -> None:
        skip_trace = {
            "applied": False,
            "skipped_reason": reason,
            "input_count": input_count,
        }
        payload.trace["grounding_filter"] = skip_trace
        logger.debug(
            "Grounding filter skipped | query=%r reason=%s input_count=%d",
            _diagnostic_text(query),
            reason,
            input_count,
        )

    def _log_input_detail(
        self,
        *,
        query: str,
        events: list[dict[str, Any]],
        rels: list[dict[str, Any]],
        sliced_events: list[dict[str, Any]],
        sliced_rels: list[dict[str, Any]],
        prompt_payload: str,
    ) -> None:
        log_detail(
            logger,
            "GROUNDING FILTER INPUT DETAIL",
            {
                "query": query,
                "input_events_total": len(events),
                "input_relationships_total": len(rels),
                "sliced_events_count": len(sliced_events),
                "sliced_relationships_count": len(sliced_rels),
                "events": event_records(sliced_events, limit=LISTWISE_LIMIT_PER_TYPE),
                "relationships": relationship_records(sliced_rels, limit=LISTWISE_LIMIT_PER_TYPE),
                "prompt_payload": prompt_payload,
            },
        )

    async def _call_grounding_llm(
        self,
        *,
        payload: RetrievalPayload,
        prompt_payload: str,
        total: int,
        system_prompt: str,
        temperature: float,
        max_tokens: int,
    ) -> tuple[Any | None, float]:
        assert self._bridge is not None  # apply() already checked the enabled state.
        t0 = time.monotonic()
        try:
            raw = await asyncio.wait_for(
                self._bridge.chat(
                    system_prompt=system_prompt,
                    messages=[{"role": "user", "content": prompt_payload}],
                    max_tokens=max_tokens,
                    temperature=temperature,
                    thinking_depth=ThinkingDepth.NONE,
                    json_mode=True,
                    timeout_seconds=self._timeout,
                    event_context={
                        "request_kind": "memory:grounding_filter",
                        "agent_id": "memory:hybrid_retrieval",
                    },
                ),
                timeout=self._timeout + 0.5,
            )
            elapsed_ms = (time.monotonic() - t0) * 1000
            if raw is None:
                self._write_degraded_trace(
                    payload, total=total, reason="bad_response_shape", elapsed_ms=elapsed_ms,
                )
            return raw, elapsed_ms
        except asyncio.TimeoutError:
            elapsed_ms = (time.monotonic() - t0) * 1000
            self._write_degraded_trace(
                payload, total=total, reason="llm_timeout", elapsed_ms=elapsed_ms
            )
            logger.info("Grounding filter timed out.")
            return None, elapsed_ms
        except Exception as exc:  # noqa: BLE001
            elapsed_ms = (time.monotonic() - t0) * 1000
            self._write_degraded_trace(
                payload,
                total=total,
                reason=f"llm_exception:{type(exc).__name__}",
                elapsed_ms=elapsed_ms,
            )
            logger.warning("Grounding filter failed (error_type=%s)", type(exc).__name__)
            return None, elapsed_ms

    @staticmethod
    def _write_degraded_trace(
        payload: RetrievalPayload,
        *,
        total: int,
        reason: str,
        elapsed_ms: float,
    ) -> None:
        payload.trace["grounding_filter"] = {
            "applied": False,
            "degraded_reason": reason,
            "input_count": total,
            "elapsed_ms": round(elapsed_ms, 1),
        }

    def _apply_llm_response(
        self,
        *,
        context: _GroundingResponseContext,
        raw: Any,
    ) -> RetrievalPayload:
        parsed = self._parsed_llm_response(
            payload=context.payload,
            query=context.query,
            raw=raw,
            elapsed_ms=context.elapsed_ms,
            event_count=len(context.sliced_events),
            total=context.total,
        )
        if parsed is None:
            return context.payload

        if not parsed.has_valid_indices:
            self._apply_no_valid_keep_result(context=context, parsed=parsed)
            return context.payload

        self._apply_valid_keep_result(context=context, parsed=parsed)
        return context.payload

    def _parsed_llm_response(
        self,
        *,
        payload: RetrievalPayload,
        query: str,
        raw: Any,
        elapsed_ms: float,
        event_count: int,
        total: int,
    ) -> _ParsedGroundingResponse | None:
        kept_indices, why = self._parse_and_log_keep_response(
            query=query,
            raw=raw,
            elapsed_ms=elapsed_ms,
        )
        if kept_indices is None:
            self._write_degraded_trace(
                payload, total=total, reason="bad_response_shape", elapsed_ms=elapsed_ms
            )
            logger.info("Grounding filter response unparseable; passing raw payload through.")
            return None
        if any(index < 1 or index > total for index in kept_indices):
            self._write_degraded_trace(
                payload, total=total, reason="no_valid_indices", elapsed_ms=elapsed_ms
            )
            return None
        valid_ev_indices, valid_rel_indices = _valid_keep_indices(
            kept_indices,
            event_count=event_count,
            total=total,
        )
        return _ParsedGroundingResponse(
            kept_indices=kept_indices,
            why=why,
            valid_ev_indices=valid_ev_indices,
            valid_rel_indices=valid_rel_indices,
            event_count=event_count,
        )

    def _parse_and_log_keep_response(
        self,
        *,
        query: str,
        raw: Any,
        elapsed_ms: float,
    ) -> tuple[list[int] | None, str | None]:
        kept_indices, why = _parse_keep_response(raw)
        log_detail(
            logger,
            "GROUNDING FILTER RAW OUTPUT DETAIL",
            {
                "query": query,
                "raw": raw,
                "parsed_keep": kept_indices,
                "parsed_why": why,
                "elapsed_ms": round(elapsed_ms, 1),
            },
        )
        return kept_indices, why

    def _apply_no_valid_keep_result(
        self,
        *,
        context: _GroundingResponseContext,
        parsed: _ParsedGroundingResponse,
    ) -> None:
        if not parsed.kept_indices:
            self._apply_empty_keep_result(context=context, parsed=parsed)
            return
        self._write_degraded_trace(
            context.payload,
            total=context.total,
            reason="no_valid_indices",
            elapsed_ms=context.elapsed_ms,
        )

    def _apply_empty_keep_result(
        self,
        *,
        context: _GroundingResponseContext,
        parsed: _ParsedGroundingResponse,
    ) -> None:
        payload = context.payload
        payload.l1_events = []
        payload.l2_relationships = []
        success_trace: dict[str, Any] = {
            "applied": True,
            "input_count": context.total,
            "input_events": len(context.events),
            "input_relationships": len(context.rels),
            "kept_events": 0,
            "kept_relationships": 0,
            "kept_count": 0,
            "elapsed_ms": round(context.elapsed_ms, 1),
            "why": parsed.why or None,
            "all_dropped": True,
        }
        payload.trace["grounding_filter"] = success_trace
        self._log_empty_keep_output(context, parsed, success_trace)

    def _log_empty_keep_output(
        self,
        context: _GroundingResponseContext,
        parsed: _ParsedGroundingResponse,
        success_trace: dict[str, Any],
    ) -> None:
        log_detail(
            logger,
            "GROUNDING FILTER OUTPUT DETAIL",
            {
                "query": context.query,
                "kept_indices": [],
                "dropped_event_ids": [
                    str(item.get("event_id") or "") for item in context.sliced_events
                ],
                "dropped_relationship_ids": [
                    str(item.get("triple_id") or item.get("id") or "")
                    for item in context.sliced_rels
                ],
                "why": parsed.why or None,
                "trace": success_trace,
            },
        )
        logger.info(
            "Grounding filter applied | query=%r input_events=%d "
            "input_relationships=%d kept_events=0 kept_relationships=0 "
            "why=%r all_dropped=True",
            _diagnostic_text(context.query),
            len(context.events),
            len(context.rels),
            _diagnostic_text(parsed.why or None),
        )

    def _apply_valid_keep_result(
        self,
        *,
        context: _GroundingResponseContext,
        parsed: _ParsedGroundingResponse,
    ) -> None:
        kept_events = [context.sliced_events[i - 1] for i in parsed.valid_ev_indices]
        kept_rels = [
            context.sliced_rels[i - parsed.event_count - 1]
            for i in parsed.valid_rel_indices
        ]
        context.payload.l1_events = kept_events
        context.payload.l2_relationships = kept_rels

        success_trace = self._valid_keep_trace(
            events=context.events,
            rels=context.rels,
            kept_events=kept_events,
            kept_rels=kept_rels,
            total=context.total,
            why=parsed.why,
            elapsed_ms=context.elapsed_ms,
        )
        context.payload.trace["grounding_filter"] = success_trace
        self._log_valid_keep_output(
            query=context.query,
            kept_indices=parsed.kept_indices,
            valid_ev_indices=parsed.valid_ev_indices,
            valid_rel_indices=parsed.valid_rel_indices,
            kept_events=kept_events,
            kept_rels=kept_rels,
            sliced_events=context.sliced_events,
            sliced_rels=context.sliced_rels,
            n_ev=parsed.event_count,
            why=parsed.why,
            trace=success_trace,
        )
        self._log_valid_keep_summary(context, kept_events, kept_rels, parsed.why)

    def _log_valid_keep_summary(
        self,
        context: _GroundingResponseContext,
        kept_events: list[dict[str, Any]],
        kept_rels: list[dict[str, Any]],
        why: str | None,
    ) -> None:
        logger.info(
            "Grounding filter applied | query=%r input_events=%d input_relationships=%d "
            "kept_events=%d kept_relationships=%d why=%r",
            _diagnostic_text(context.query),
            len(context.events),
            len(context.rels),
            len(kept_events),
            len(kept_rels),
            _diagnostic_text(why or None),
        )

    def _valid_keep_trace(
        self,
        *,
        events: list[dict[str, Any]],
        rels: list[dict[str, Any]],
        kept_events: list[dict[str, Any]],
        kept_rels: list[dict[str, Any]],
        total: int,
        why: str | None,
        elapsed_ms: float,
    ) -> dict[str, Any]:
        trace: dict[str, Any] = {
            "applied": True,
            "input_count": total,
            "input_events": len(events),
            "input_relationships": len(rels),
            "kept_events": len(kept_events),
            "kept_relationships": len(kept_rels),
            "kept_count": len(kept_events) + len(kept_rels),
            "elapsed_ms": round(elapsed_ms, 1),
            "why": why or None,
        }
        return trace

    def _log_valid_keep_output(
        self,
        *,
        query: str,
        kept_indices: list[int],
        valid_ev_indices: list[int],
        valid_rel_indices: list[int],
        kept_events: list[dict[str, Any]],
        kept_rels: list[dict[str, Any]],
        sliced_events: list[dict[str, Any]],
        sliced_rels: list[dict[str, Any]],
        n_ev: int,
        why: str | None,
        trace: dict[str, Any],
    ) -> None:
        log_detail(
            logger,
            "GROUNDING FILTER OUTPUT DETAIL",
            {
                "query": query,
                "kept_indices": kept_indices,
                "valid_event_indices": valid_ev_indices,
                "valid_relationship_indices": valid_rel_indices,
                "kept_events": event_records(kept_events, limit=LISTWISE_LIMIT_PER_TYPE),
                "kept_relationships": relationship_records(kept_rels, limit=LISTWISE_LIMIT_PER_TYPE),
                "dropped_event_ids": [
                    str(item.get("event_id") or "")
                    for index, item in enumerate(sliced_events, start=1)
                    if index not in valid_ev_indices
                ],
                "dropped_relationship_ids": [
                    str(item.get("triple_id") or item.get("id") or "")
                    for index, item in enumerate(sliced_rels, start=n_ev + 1)
                    if index not in valid_rel_indices
                ],
                "why": why or None,
                "trace": trace,
            },
        )


def _valid_keep_indices(
    kept_indices: list[int],
    *,
    event_count: int,
    total: int,
) -> tuple[list[int], list[int]]:
    valid_ev_indices = [
        index for index in kept_indices if isinstance(index, int) and 1 <= index <= event_count
    ]
    valid_rel_indices = [
        index for index in kept_indices if isinstance(index, int) and event_count < index <= total
    ]
    return valid_ev_indices, valid_rel_indices


__all__ = ["GroundingFilter"]
