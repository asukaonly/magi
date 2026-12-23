"""Match direct action acknowledgements to current-run execution evidence."""

from __future__ import annotations

from .action_claims import claimed_action
from .evidence import ToolExecutionEvidence


def missing_receipt(user_input: str, response: str, evidence: list[ToolExecutionEvidence]) -> bool:
    """A lookup, unrelated write, or unsynchronized task cannot prove delivery."""
    action = claimed_action(user_input, response)
    if not action:
        return False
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
