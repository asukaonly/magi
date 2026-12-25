"""Match direct action acknowledgements to current-run execution evidence."""

from __future__ import annotations

from .action_claims import claimed_action, unsupported_read_claim
from .evidence import ToolExecutionEvidence


def receipt_gap(user_input: str, response: str, evidence: list[ToolExecutionEvidence]) -> str | None:
    """Select an evidence-bounded reply before committing a proposed final."""
    action = claimed_action(user_input, response)
    if action and _missing_action_receipt(action, evidence):
        return "file" if action == "file" else "unconfirmed"
    return unsupported_read_claim(user_input, response, tasks_only=_only_empty_tasks(evidence))


def _only_empty_tasks(evidence: list[ToolExecutionEvidence]) -> bool:
    """An exact empty to-do view cannot establish an empty calendar or history."""
    empty = False
    for entry in evidence:
        if not entry.success or entry.tool_name in {"find-relevant-tools", "current_time", "environment_query"}:
            continue
        if entry.tool_name == "memory_query" and isinstance(entry.result, dict):
            recall = entry.result.get("recall")
            if isinstance(recall, dict) and recall.get("findings") == [] and not recall.get("structured_results"):
                coverage = recall.get("coverage")
                if not isinstance(coverage, dict) or coverage.get("can_claim_total") is not True:
                    continue
        if entry.tool_name != "personal_task_query" or not isinstance(entry.result, dict):
            return False
        if entry.result.get("items") != [] or entry.result.get("total") != 0:
            return False
        empty = True
    return empty


def _missing_action_receipt(action: str, evidence: list[ToolExecutionEvidence]) -> bool:
    """A lookup, unrelated write, or unsynchronized task cannot prove delivery."""
    for entry in reversed(evidence):
        name = entry.tool_name
        if action == "file" and name in {"file_read", "read_chat_attachment"}:
            return not entry.success
        if action == "send" and entry.effect_class == "external_write" and "send" in name:
            return not entry.success
        if action != "reminder" or name not in {"personal_task_update", "schedule"}:
            continue
        if entry.effect_class == "read_only":
            continue
        if not entry.success or not isinstance(entry.result, dict):
            return True
        if name == "schedule":
            schedule = entry.result.get("schedule")
            return not (
                isinstance(schedule, dict) and schedule.get("schedule_id") and schedule.get("enabled") is True
            )
        item = entry.result.get("item")
        return not (
            isinstance(item, dict)
            and item.get("id")
            and item.get("remind_at")
            and item.get("status") in {"active", "waiting"}
            and not entry.result.get("reminders_pending")
            and item.get("reminder_revision")
            and item.get("reminder_revision") == item.get("reminder_synced_revision")
        )
    return True
