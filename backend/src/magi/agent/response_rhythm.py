"""Conversation rhythm segmentation for assistant responses."""

from __future__ import annotations

import random
import re
from typing import Any

from magi.config import get_user_preference
from magi.agent.task_agents.common import AssistantResponsePlan, AssistantResponseSegment

_MAX_SEGMENTS = 6
_CJK_MS = 50
_LATIN_MS = 10
_FLOOR_MS = 1000
_CEIL_MS = 4000
_JITTER = 0.20
_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
SEGMENT_SENTINEL = "‖"
_LIST_ITEM_RE = re.compile(r"(?m)^\s*(?:[-*+]\s+|\d+[.)、]\s+|[一二三四五六七八九十]+[、.]\s*)")
_TABLE_ROW_RE = re.compile(r"(?m)^\s*\|[^\n|]+(?:\|[^\n|]+)+\|\s*$")
_CONFIG_LINE_RE = re.compile(r"(?m)^\s{0,4}[A-Za-z_][\w.-]*:\s+\S+")
_COMMAND_LINE_RE = re.compile(
    r"(?m)^\s*(?:\$\s+|(?:npm|pnpm|yarn|pip|pytest|python|uvicorn|cargo|git|docker|tauri)\b\s+)"
)
_STACK_TRACE_RE = re.compile(
    r"(?m)^\s*(?:Traceback \(most recent call last\)|File \".+\", line \d+|[A-Za-z0-9_.]+(?:Error|Exception):)"
)


def _compute_delay_ms(
    segment_text: str,
    *,
    rng: Any = None,
) -> int:
    """Estimate a human-like inter-bubble delay from the segment's own length.

    Models the time the sender spends "typing" this bubble: CJK chars are full
    units, latin chars are lighter. Result is jittered then clamped to a
    believable window so a long follow-up pauses longer and a short one snaps in.
    """
    base = sum(_CJK_MS if _CJK_RE.match(ch) else _LATIN_MS for ch in segment_text if not ch.isspace())
    source = rng if rng is not None else random
    jitter = source.uniform(1.0 - _JITTER, 1.0 + _JITTER)
    value = base * jitter
    return int(max(_FLOOR_MS, min(value, _CEIL_MS)))


def split_on_sentinel(text: str) -> list[str]:
    """Split a core-LLM reply on the internal bubble boundary marker."""
    return [part for raw in text.split(SEGMENT_SENTINEL) if (part := raw.strip())]


def strip_segmentation_sentinel(text: str) -> str:
    """Remove residual bubble markers before text reaches history or channels."""
    if SEGMENT_SENTINEL not in text:
        return text
    parts = split_on_sentinel(text)
    lines = "\n".join(parts)
    return lines if _has_protected_structure(lines) else " ".join(parts)


def is_conversation_rhythm_enabled() -> bool:
    return bool(get_user_preference("conversation_rhythm_enabled", True))


def _has_protected_structure(text: str) -> bool:
    return (
        "```" in text
        or bool(_COMMAND_LINE_RE.search(text) or _STACK_TRACE_RE.search(text))
        or len(_TABLE_ROW_RE.findall(text)) >= 2
        or len(_CONFIG_LINE_RE.findall(text)) >= 2
        or len(_LIST_ITEM_RE.findall(text)) >= 3
    )


class ResponseRhythmPlanner:
    """Build an internal multi-message presentation plan from final text."""

    async def plan(
        self,
        *,
        response_text: str,
        streamed: bool = False,
        ux_plan: dict[str, Any] | None = None,
    ) -> AssistantResponsePlan | None:
        if streamed or not is_conversation_rhythm_enabled():
            return None
        if str((ux_plan or {}).get("assistant_surface_mode") or "final_only").strip() in {"none", "reaction_only"}:
            return None
        parts = split_on_sentinel(response_text)
        if len(parts) < 2 or len(parts) > _MAX_SEGMENTS:
            return None
        aggregate = "\n".join(parts)
        if _has_protected_structure(aggregate):
            return None

        segments: list[AssistantResponseSegment] = []
        for index, content in enumerate(parts):
            delay_ms = 0 if index == 0 else _compute_delay_ms(content)
            segments.append(
                AssistantResponseSegment(
                    content=content,
                    intent="answer",
                    delay_ms=delay_ms,
                    segment_index=index,
                    source_unit_ids=[f"s{index + 1}"],
                )
            )
        return AssistantResponsePlan(
            mode="multi_message",
            aggregate_text=aggregate,
            segments=segments,
        )


__all__ = [
    "ResponseRhythmPlanner",
    "is_conversation_rhythm_enabled",
    "split_on_sentinel",
    "strip_segmentation_sentinel",
]
