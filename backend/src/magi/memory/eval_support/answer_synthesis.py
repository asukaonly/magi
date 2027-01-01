"""LLM-backed answer synthesis for memory evaluation queries."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Any

from magi.config.models import LLMScenario, ThinkingDepth
from magi.core.logger import get_logger
from magi.llm import LLMProviderBridge
from magi.llm.model_context import ModelContextProfile
from magi.memory.answering.prompt_builder import AnswerPromptPayload
from magi.memory.answering.window import memory_window_budget
from magi.memory.answering import build_answer_prompt_payload
from magi.utils.diagnostic_logging import full_content_logging_enabled

from ..tool_context_rendering import render_memory_context
from .answer_window import AnswerSources, pack_answer
from .answer_normalization import normalize_eval_answer
from .contracts import EvalReflection

logger = get_logger(__name__)

EVAL_ANSWER_TIMEOUT = 300


def format_l2_context(
    *,
    entity_cards: list[dict[str, Any]] | None = None,
    relationships: list[dict[str, Any]] | None = None,
    assertions: list[dict[str, Any]] | None = None,
) -> str:
    """Format L2 knowledge graph data as LLM-readable context."""
    blocks: list[str] = []
    for rel in relationships or []:
        summary = str(rel.get("natural_summary") or rel.get("evidence_text") or "").strip()
        if not summary:
            subj = str(rel.get("subject_id") or "")
            pred = str(rel.get("predicate") or "")
            obj = str(rel.get("object_id") or "")
            summary = f"{subj} {pred} {obj}"
        blocks.append(f"- [relationship] {summary}")
    for card in entity_cards or []:
        entity_id = str(card.get("entity_id") or "")
        summary = str(card.get("summary") or card.get("snapshot") or "").strip()
        if summary:
            blocks.append(f"- [entity] {entity_id}: {summary}")
    for assertion in assertions or []:
        text = str(assertion.get("assertion_text") or assertion.get("value") or "").strip()
        if text:
            blocks.append(f"- [assertion] {text}")
    return "\n".join(blocks) if blocks else "(no knowledge graph context)"


async def synthesize_eval_answer(
    *,
    question: str,
    hits: list[dict[str, Any]],
    evidence_bundles: list[dict[str, Any]] | None = None,
    timeline_summary: list[dict[str, Any]] | None = None,
    latest_observation: bool = False,
    l2_entity_cards: list[dict[str, Any]] | None = None,
    l2_relationships: list[dict[str, Any]] | None = None,
    l2_assertions: list[dict[str, Any]] | None = None,
    l2_episodes: list[dict[str, Any]] | None = None,
    l2_experiences: list[dict[str, Any]] | None = None,
    l3_reflections: list[EvalReflection] | None = None,
    query_timestamp: float | None = None,
    show_prompt: bool = False,
    adapter: Any,
    log: Any | None = None,
) -> tuple[str, dict[str, Any]]:
    active_logger = log if log is not None else logger
    bridge = LLMProviderBridge(adapter)
    profile = getattr(adapter, "model_context", None)
    budget = memory_window_budget(profile if isinstance(profile, ModelContextProfile) else None)
    sources = AnswerSources(
        hits=hits, bundles=evidence_bundles or [], timeline=timeline_summary or [],
        cards=l2_entity_cards or [], relations=l2_relationships or [], assertions=l2_assertions or [],
        episodes=l2_episodes or [], reflections=l3_reflections or [],
        experiences=[
            item for item in l2_experiences or []
            if item.get("experience_id") and item.get("status") == "active"
            and item.get("source_event_ids")
        ],
    )
    system_prompt = _build_eval_answer_system_prompt()
    packed = pack_answer(
        sources, lambda evidence: _render_answer(question, query_timestamp, evidence),
        system=system_prompt, latest_observation=latest_observation, budget=budget,
    )
    prompt_payload, user_prompt = packed.payload, packed.prompt
    output_tokens = min(4096, budget.output_reserve)
    _log_answer_synthesis_started(
        active_logger,
        question=question,
        hits=hits,
        evidence_bundles=evidence_bundles,
        prompt_payload=prompt_payload,
        system_prompt=system_prompt,
        user_prompt=user_prompt,
    )
    raw_answer = await _chat_eval_answer(
        bridge, system_prompt=system_prompt, user_prompt=user_prompt, max_tokens=output_tokens
    )
    normalized_answer = normalize_eval_answer(raw_answer)
    _log_answer_synthesis_completed(
        active_logger,
        question=question,
        hits=hits,
        raw_answer=raw_answer,
        normalized_answer=normalized_answer,
    )
    trace = _build_answer_trace(
        hits=hits,
        evidence_bundles=evidence_bundles,
        timeline_summary=timeline_summary,
        l2_entity_cards=l2_entity_cards,
        l2_relationships=l2_relationships,
        l2_assertions=l2_assertions,
        l3_reflection_count=len(l3_reflections or []),
        answer_model=adapter.model_name,
        system_prompt=system_prompt,
        show_prompt=show_prompt,
        user_prompt=user_prompt,
    )
    trace["window_budget"] = {
        "context_window": budget.context_window, "estimated_input_tokens": packed.input_tokens,
        "input_capacity": budget.input_capacity, "max_tokens": output_tokens, "uses_fallback": budget.uses_fallback,
        "kept_hits": packed.kept_hits, "kept_bundles": packed.kept_bundles, "kept_timeline": packed.kept_timeline,
    }
    return normalized_answer, trace


def _render_answer(
    question: str, query_timestamp: float | None, sources: AnswerSources,
) -> tuple[AnswerPromptPayload, str]:
    prompt_payload = build_answer_prompt_payload(
        hits=sources.hits,
        evidence_bundles=sources.bundles,
        timeline_summary=sources.timeline,
        l2_episodes=sources.episodes,
    )
    l2_context_text = format_l2_context(
        entity_cards=sources.cards,
        relationships=sources.relations,
        assertions=sources.assertions,
    )
    user_prompt = _build_eval_answer_user_prompt(
        question=question,
        prompt_payload=prompt_payload,
        l2_context_text=l2_context_text,
        question_date_line=_build_question_date_line(query_timestamp),
    )
    if sources.experiences:
        user_prompt += "\n" + render_memory_context({"l2_experiences": sources.experiences}) + "\n"
    if sources.reflections:
        summaries = "\n".join(
            f"- {item.summary} [original events: {', '.join(item.source_event_ids)}]"
            for item in sources.reflections
        )
        user_prompt += f"\nTemporal Memory Summaries:\n{summaries}\n"
    return prompt_payload, user_prompt


def _build_eval_answer_system_prompt() -> str:
    return (
        "Answer the question using retrieved memory evidence only. Return a concise answer span. "
        "Use the correct subject and speaker. Assistant replies show what the assistant said. "
        "They cannot establish personal facts about the user. Distinguish questions, plans and guesses "
        "from confirmed events. Use applicable corrections, conditions and negations. "
        "A timeline entry dates a record. Resolve event dates from the original context, anchor relative "
        "times to their reference dates, and count each distinct event once. "
        "Ground recommendations in relevant user preferences. If the requested fact is unsupported, "
        "return exactly 'unknown'."
    )


def _build_question_date_line(query_timestamp: float | None) -> str:
    if query_timestamp is None:
        return ""
    qdt = datetime.fromtimestamp(query_timestamp, tz=timezone.utc)
    return (
        f"Question date: {qdt.strftime('%Y-%m-%d (%a) %H:%M')} UTC (timestamp={query_timestamp})\n"
    )


def _episode_section(prompt_payload: AnswerPromptPayload) -> str:
    if not prompt_payload.episode_text:
        return ""
    return f"\nEpisode Summaries:\n{prompt_payload.episode_text}\n"


def _build_eval_answer_user_prompt(
    *,
    question: str,
    prompt_payload: AnswerPromptPayload,
    l2_context_text: str,
    question_date_line: str,
) -> str:
    return (
        f"{question_date_line}Question:\n{question}\n\n"
        f"Timeline Summary:\n{prompt_payload.timeline_text}\n\n"
        f"Session Evidence Bundles:\n{prompt_payload.bundle_text}\n\n"
        f"Retrieved Evidence:\n{prompt_payload.evidence_text}\n\n"
        f"Knowledge Graph Context:\n{l2_context_text}\n"
        f"{_episode_section(prompt_payload)}"
    )


def _log_answer_synthesis_started(
    log: Any,
    *,
    question: str,
    hits: list[dict[str, Any]],
    evidence_bundles: list[dict[str, Any]] | None,
    prompt_payload: Any,
    system_prompt: str,
    user_prompt: str,
) -> None:
    if not full_content_logging_enabled():
        log.info(
            "Eval query answer synthesis started",
            question_chars=len(question),
            evidence_hit_count=len(hits),
            evidence_bundle_count=len(evidence_bundles or []),
            evidence_chars=len(prompt_payload.evidence_text),
            system_prompt_chars=len(system_prompt),
            user_prompt_chars=len(user_prompt),
        )
        return
    log.info(
        "Eval query answer synthesis started",
        question=question,
        evidence_hit_count=len(hits),
        evidence_bundle_count=len(evidence_bundles or []),
        evidence_preview=prompt_payload.evidence_text[:800],
        llm_messages=(
            "==== SYSTEM MESSAGE ====\n"
            f"{system_prompt}\n"
            "==== USER MESSAGE ====\n"
            f"{user_prompt}\n"
            "==== END ANSWER LLM INPUT ===="
        ),
    )


async def _chat_eval_answer(
    bridge: LLMProviderBridge,
    *,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int,
) -> str:
    raw_answer = await bridge.chat(
        system_prompt=system_prompt,
        messages=[{"role": "user", "content": user_prompt}],
        max_tokens=max_tokens,
        temperature=0.0,
        thinking_depth=ThinkingDepth.MEDIUM,
        timeout_seconds=EVAL_ANSWER_TIMEOUT,
        event_context={
            "request_kind": "eval:memory_answering",
            "agent_id": "memory_eval",
        },
    )
    return str(raw_answer or "")


def _log_answer_synthesis_completed(
    log: Any,
    *,
    question: str,
    hits: list[dict[str, Any]],
    raw_answer: str,
    normalized_answer: str,
) -> None:
    if not full_content_logging_enabled():
        log.info(
            "Eval query answer synthesis completed",
            question_chars=len(question),
            evidence_hit_count=len(hits),
            raw_answer_chars=len(raw_answer),
            answer_chars=len(normalized_answer),
        )
        return
    log.info(
        "Eval query answer synthesis completed",
        question=question,
        evidence_hit_count=len(hits),
        raw_answer=raw_answer,
        answer=normalized_answer,
    )


def _build_answer_trace(
    *,
    hits: list[dict[str, Any]],
    evidence_bundles: list[dict[str, Any]] | None,
    timeline_summary: list[dict[str, Any]] | None,
    l2_entity_cards: list[dict[str, Any]] | None,
    l2_relationships: list[dict[str, Any]] | None,
    l2_assertions: list[dict[str, Any]] | None,
    l3_reflection_count: int,
    answer_model: str,
    system_prompt: str,
    show_prompt: bool,
    user_prompt: str,
) -> dict[str, Any]:
    l2_count = len(l2_entity_cards or []) + len(l2_relationships or []) + len(l2_assertions or [])
    answer_trace = {
        "answer_source": "llm",
        "llm_scenario": LLMScenario.CORE.value,
        "model": answer_model,
        "system_prompt_sha256": hashlib.sha256(system_prompt.encode()).hexdigest(),
        "evidence_hit_count": len(hits) + l2_count,
        "evidence_bundle_count": len(evidence_bundles or []),
        "evidence_timeline_count": len(timeline_summary or []),
        "l3_reflection_count": l3_reflection_count,
    }
    if show_prompt:
        answer_trace["prompt"] = user_prompt
    return answer_trace
