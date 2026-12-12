"""Pack complete, already visible findings without charging internal event metadata."""

from __future__ import annotations

from typing import Any

from magi.llm.window_budget import estimate_context_tokens

from .fusion_window import mark_anchor_overflow
from .models import RetrievalPayload


def fit_finding_page(
    page: list[dict[str, Any]], payload: RetrievalPayload, question: str,
) -> list[dict[str, Any]]:
    """Keep a contiguous prefix so next_offset never skips an oversized finding."""
    capacity = payload.trace.get("finding_input_capacity")
    if not page or not isinstance(capacity, int):
        return page
    used = estimate_context_tokens({"question": question, "findings": []})
    kept: list[dict[str, Any]] = []
    for item in page:
        cost = estimate_context_tokens(item) + 1
        if used + cost > capacity:
            break
        kept.append(item)
        used += cost
    if not kept:
        mark_anchor_overflow(payload)
    payload.trace["finding_window"] = {
        "requested": len(page), "kept": len(kept), "estimated_tokens": used,
    }
    return kept
