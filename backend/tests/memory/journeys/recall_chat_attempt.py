"""Shared outcome policy for offline scoring and opt-in replay resumption."""

from typing import Any


def incomplete_attempt(row: dict[str, Any]) -> bool:
    """Keep failed or interrupted lookups out of completed answer scores."""
    return (
        row.get("status") != "completed"
        or not (row.get("answer") or "").strip()
        or bool(row.get("error"))
        or any(
            not call.get("ok") or call.get("reason") == "local_retrieval_timeout"
            for call in row.get("calls", [])
        )
    )
