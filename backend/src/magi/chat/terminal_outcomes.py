"""Canonical model-context outcomes for terminal chat turns."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat_terminal import (
    PRE_SUCCESS_TERMINAL_CHAT_STATUSES,
    TERMINAL_CHAT_STATUSES,
    model_context_terminal_outcome,
)


__all__ = [
    "PRE_SUCCESS_TERMINAL_CHAT_STATUSES",
    "TERMINAL_CHAT_STATUSES",
    "model_context_terminal_outcome",
    "assistant_delivery_state",
]


def assistant_delivery_state(status: str, delivery: object, reason: object) -> str:
    """Project the host receipt for chat storage and trace readers."""
    if status in {"cancelled", "retracted", "detached", "suspended"}:
        return status
    if delivery == "uncertain" or reason in ("uncertain_effect", "unverified_effect", "shell_job_pending"):
        return "uncertain"
    if status != "completed":
        return status
    if delivery == "completed":
        return "completed"
    if delivery == "partial":
        return "partial"
    return "blocked"
