"""Context limits for model-facing memory evidence."""

from __future__ import annotations

from magi.llm.window_budget import ContextWindowBudget, build_context_window_budget
from magi.llm.model_context import ModelContextProfile, unknown_model_context

# Unknown local and custom endpoints often expose a much smaller window than hosted models.
MEMORY_FALLBACK_WINDOW = 4096
ANCHOR_EXCEEDS_WINDOW = "answer_anchor_exceeds_window"


class MemoryPromptTooLarge(ValueError):
    """An indivisible required part of the answer prompt exceeds the model window."""


def memory_window_budget(profile: ModelContextProfile | None) -> ContextWindowBudget:
    return build_context_window_budget(
        profile or unknown_model_context(None),
        fallback_window=MEMORY_FALLBACK_WINDOW,
    )


def newest_timeline_first(question: str) -> bool:
    """Prefer recent entries while selecting a chronological timeline under pressure."""
    return any(
        cue in question.casefold()
        for cue in ("most recent", "latest", "last time", "最近一次", "最新")
    )
