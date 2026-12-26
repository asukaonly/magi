"""Content-free issue codes for callers consuming a completed retrieval."""

from __future__ import annotations

from typing import Any, Literal

RecallIssue = Literal[
    "expansion_incomplete", "relevance_unverified", "vector_unavailable", "retrieval_incomplete",
]


def recall_issues(trace: dict[str, Any]) -> list[RecallIssue]:
    """Distinguish missing coverage from valid empty or deliberately omitted work."""
    issues: list[RecallIssue] = []
    if trace.get("query_expansion_status") in {"invalid_output", "error", "output_limit", "timeout"}:
        issues.append("expansion_incomplete")
    if any(trace.get(stage, {}).get("degraded_reason") for stage in ("grounding_filter", "fact_verification")):
        issues.append("relevance_unverified")
    # Provider-level failures can already be accounted for by the two stages above.
    other_failure = (
        trace.get("intent_degraded_reason")
        or trace.get("l1_lexical_coverage", {}).get("status") == "partial"
        or any(plan.get("status") == "error" for plan in trace.get("plan_executions", []))
        or (not issues and trace.get("model_budget", {}).get("degraded"))
    )
    if trace.get("l1_vector_coverage", {}).get("status") == "partial":
        issues.append("vector_unavailable")
    if other_failure:
        issues.append("retrieval_incomplete")
    return issues
