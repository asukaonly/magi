"""Shared outcome labels and step counts for journal and span projections."""

from __future__ import annotations

from .models import ExecutionTraceNode

_STEP_KINDS = frozenset({"attempt", "skill", "tool", "worker", "validation", "repair"})
_OUTCOMES = {
    "completed": "Run completed",
    "partial": "Partially completed",
    "uncertain": "Outcome unconfirmed",
    "failed": "Run failed",
    "cancelled": "Run cancelled",
    "suspended": "Run suspended",
    "blocked": "Run blocked",
    "interrupted": "Run interrupted",
    "merged": "Input merged",
    "pending": "Pending",
}


def status_headline(status: str, *, activity: str) -> str:
    """Use activity only for an explicitly running turn."""
    return activity if status == "running" else _OUTCOMES.get(status, "Status unknown")


def count_steps(root: ExecutionTraceNode) -> tuple[int, int, int]:
    """Fold by host node identity. A provider can reuse a call ID in a later step."""
    steps: dict[tuple[str, str], set[str]] = {}
    pending = [root]
    while pending:
        node = pending.pop()
        pending.extend(node.children)
        if node.kind in _STEP_KINDS:
            steps.setdefault((node.kind, node.id), set()).add(node.status)

    active = completed = failed = 0
    for statuses in steps.values():
        if "failed" in statuses:
            failed += 1
        elif statuses == {"completed"}:
            completed += 1
        elif statuses <= {"pending", "running"}:
            active += 1
    return active, completed, failed
