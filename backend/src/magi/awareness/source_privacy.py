"""Host-side privacy checks shared by push, pull and recovery."""

from __future__ import annotations

from magi_plugin_sdk.runtime import SourceChange, SourceChangeBatch

from ..memory.privacy_filter import PrivacyDecision, evaluate_source_privacy


def change_privacy(change: SourceChange) -> PrivacyDecision:
    if change.operation == "delete":
        return PrivacyDecision()
    return evaluate_source_privacy(metadata={
        "payload": change.payload,
        "resources": [{"path": resource.display_name} for resource in change.resources],
    })


def filter_private_changes(
    batch: SourceChangeBatch, blocked: set[tuple[str, str]] | None = None,
) -> tuple[SourceChangeBatch, list[SourceChange]]:
    """Do not journal dropped inputs, including batches consisting only of exclusions."""
    kept: list[SourceChange] = []
    dropped: list[SourceChange] = []
    for change in batch.changes:
        if (blocked and (change.object_id, change.version) in blocked) or change_privacy(change).action == "drop":
            dropped.append(change)
        else:
            kept.append(change)
    if not dropped:
        return batch, []
    # Free-form diagnostics may themselves contain excerpts of excluded records.
    stats = {k: v for k, v in batch.stats.items() if isinstance(v, (bool, int, float))}
    stats["privacy_dropped"] = len(dropped)
    coverage = batch.coverage
    if coverage:
        coverage = coverage.model_copy(update={
            "completeness": "partial", "gaps": ["governed_omissions"],
            "scope": coverage.scope.model_copy(update={"object_ids": [], "query": "", "containers": []}),
        })
    return batch.model_copy(update={"changes": kept, "stats": stats, "coverage": coverage}), dropped
