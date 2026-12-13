"""Pack complete evidence records into an evaluated model's provider-facing messages."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from magi.llm.window_budget import ContextWindowBudget, measure_provider_prompt_usage
from magi.memory.answering.prompt_builder import AnswerPromptPayload
from magi.memory.answering.window import MemoryPromptTooLarge, newest_timeline_first
from .contracts import EvalReflection


@dataclass
class AnswerSources:
    hits: list[dict[str, Any]] = field(default_factory=list)
    bundles: list[dict[str, Any]] = field(default_factory=list)
    timeline: list[dict[str, Any]] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    relations: list[dict[str, Any]] = field(default_factory=list)
    assertions: list[dict[str, Any]] = field(default_factory=list)
    episodes: list[dict[str, Any]] = field(default_factory=list)
    reflections: list[EvalReflection] = field(default_factory=list)
    experiences: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class PackedAnswer:
    payload: AnswerPromptPayload
    prompt: str
    input_tokens: int
    kept_hits: int
    kept_bundles: int
    kept_timeline: int


def pack_answer(
    sources: AnswerSources,
    render: Callable[[AnswerSources], tuple[AnswerPromptPayload, str]],
    *,
    system: str,
    question: str,
    budget: ContextWindowBudget,
) -> PackedAnswer:
    def measure(selected: AnswerSources) -> PackedAnswer:
        payload, prompt = render(selected)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        usage = measure_provider_prompt_usage(budget, messages)
        return PackedAnswer(
            payload,
            prompt,
            usage.estimated_tokens,
            len(selected.hits),
            len(selected.bundles),
            len(selected.timeline),
        )

    # Reranking establishes the order before synthesis. A long assistant bundle may
    # contain an abbreviated copy of the anchor, which cannot replace the full hit.
    ranked = [hit for hit in sources.hits if str(hit.get("content") or "").strip()]
    anchor = str(ranked[0]["content"]).strip() if ranked else ""
    full = measure(sources)
    if full.input_tokens <= budget.input_capacity and anchor in full.prompt:
        return full

    selected = AnswerSources(hits=ranked[:1])
    extra_channels: tuple[tuple[list[Any], list[Any]], ...] = (
        (selected.relations, sources.relations),
        (selected.cards, sources.cards),
        (selected.assertions, sources.assertions),
        (selected.experiences, sources.experiences),
        (selected.episodes, sources.episodes),
        (selected.reflections, sources.reflections),
    )
    if not ranked:
        # Knowledge-only queries can be grounded in L2 or a reflection rather than a raw chat turn.
        for target, items in extra_channels:
            if items:
                target.append(items[0])
                break
    packed = measure(selected)
    if packed.input_tokens > budget.input_capacity:
        raise MemoryPromptTooLarge(
            "The instructions, question and highest-ranked evidence exceed the answer model input capacity."
        )

    def retain(target: list[Any], item: Any, *, prepend: bool = False) -> bool:
        nonlocal packed
        index = 0 if prepend else len(target)
        target.insert(index, item)
        candidate = measure(selected)
        if candidate.input_tokens <= budget.input_capacity and anchor in candidate.prompt:
            packed = candidate
            return True
        target.pop(index)
        return False

    # Sample across channels before filling the window with one long session.
    # For recency, visit the newest dates first but display them chronologically.
    recent_first = newest_timeline_first(question)
    timeline = list(reversed(sources.timeline)) if recent_first else sources.timeline
    for index in range(max(len(ranked) - 1, len(timeline), len(sources.bundles))):
        if index < len(timeline):
            retain(selected.timeline, timeline[index], prepend=recent_first)
        if index < len(sources.bundles):
            bundle = sources.bundles[index]
            if not retain(selected.bundles, bundle):
                # A large session may still contain complete neighboring turns that fit.
                slim: dict[str, Any] = {**bundle, "events": []}
                selected.bundles.append(slim)
                for event in bundle.get("events") or []:
                    retain(slim["events"], event)
                if not slim["events"]:
                    selected.bundles.pop()
        if index + 1 < len(ranked):
            retain(selected.hits, ranked[index + 1])
    for target, items in extra_channels:
        for item in items[len(target) :]:
            retain(target, item)
    return packed
