"""Reduce observed, host-bound receipts to the current state of each target."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

from .action_binding import ActionReceipt
from .evidence import AUTHORITY_DENIED, ToolExecutionEvidence


_BoundReceipt = tuple[ActionReceipt, ToolExecutionEvidence]


def _read_coverage(pages: list[_BoundReceipt]) -> _BoundReceipt:
    """Merge overlapping pages, stopping at the first hole in the cited revision."""
    pages.sort(key=lambda row: row[0].offset)
    first, entry = pages[0]
    end = first.range_end
    complete = first.complete
    for page, _ in pages[1:]:
        if page.offset > end:
            break
        end = max(end, page.range_end)
        complete |= page.complete
    return replace(first, range_end=end, complete=complete), entry


def current_receipts(
    evidence: Sequence[ToolExecutionEvidence], refs: tuple[str, ...] | None,
) -> list[_BoundReceipt]:
    latest: dict[tuple[str, str], _BoundReceipt] = {}
    reads: dict[tuple[str, str], list[_BoundReceipt]] = {}
    deliveries: list[_BoundReceipt] = []
    observed: set[str] = set()
    parents: dict[str, str | None] = {}
    for item in evidence:
        cited = refs is None or item.evidence_id in refs
        for receipt in item.action_receipts:
            settled = receipt.confirmed and item.success and not item.uncertain
            if receipt.kind == "send":
                # Independent deliveries do not supersede one another. A replay
                # cannot prove a second delivery even under a new tool call id.
                if (settled and item.effect_class != "read_only" and receipt.delivery_key and receipt.remote_key):
                    if cited and receipt.remote_key not in observed and receipt.delivery_key not in observed:
                        deliveries.append((receipt, item))
                    observed.update((receipt.delivery_key, receipt.remote_key))
                continue
            if receipt.kind == "file":
                key = (receipt.operation, receipt.target)
                pages = reads.setdefault(key, [])
                if not settled or not receipt.version or (pages and pages[-1][0].version != receipt.version):
                    pages.clear()
                if settled and cited:
                    pages.append((receipt, item))
                continue
            if not item.success and not item.uncertain and not item.failed_after_commit:
                continue
            if receipt.kind == "task" and settled:
                parents[receipt.target] = receipt.parent_project
                if receipt.suspends_child_reminders:
                    for child, project in parents.items():
                        if project == receipt.target:
                            latest.pop(("reminder", child), None)
            if receipt.kind == "save":
                reads.pop(("file_read", receipt.target), None)
            key = (receipt.kind, receipt.target)
            if settled and item.effect_class != "read_only" and cited:
                latest[key] = (receipt, item)
            else:
                latest.pop(key, None)
    return [*latest.values(), *deliveries, *(_read_coverage(pages) for pages in reads.values() if pages)]


def observed_file_reads(evidence: Sequence[ToolExecutionEvidence]) -> tuple[ActionReceipt, ...]:
    """Collect only current, fully displayed file revisions observed by this executor."""
    return tuple(
        receipt for receipt, source in current_receipts(evidence, None)
        if source.tool_name == "file_read" and receipt.operation == "file_read"
        and receipt.version and receipt.offset == 0 and receipt.complete
    )


def incomplete_operation(evidence: Sequence[ToolExecutionEvidence]) -> str | None:
    """Track outstanding commands without interpreting user or assistant text."""
    failed: dict[str, str] = {}
    pending: set[str] = set()
    for item in evidence:
        if item.operation_ref:
            if not item.success:
                failed[item.operation_ref] = "action_denied" if item.error_code in AUTHORITY_DENIED else "action_failed"
            elif not any(row.confirmed for row in item.action_receipts):
                return "unverified_effect"
            else:
                failed.pop(item.operation_ref, None)
        if item.success:
            for receipt in item.action_receipts:
                if receipt.kind == "task" and receipt.confirmed:
                    pending.discard(receipt.target)
                if receipt.kind == "reminder":
                    if receipt.pending:
                        pending.add(receipt.target)
                    else:
                        pending.discard(receipt.target)
    if pending:
        return "reminder_pending"
    return next(iter(failed.values()), None)
