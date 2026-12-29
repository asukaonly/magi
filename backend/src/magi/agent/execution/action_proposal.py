"""Check proposed literal changes before asking for approval or reserving an effect."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from magi.control.actions.goals import Action, ActionGoal
from magi.control.actions.requirements import action_requirements
from magi.core.tool_scope import EXTERNAL_SEND_NAMES
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from .action_binding import registered_time
from .action_receipts import interaction_clock
from .evidence import ToolExecutionEvidence


@dataclass(frozen=True, slots=True)
class _Change:
    kind: Action
    target: str = ""
    content: str | None = None
    title: str = ""
    instant: float | None = None
    zone: str = ""
    operation: str = ""
    status: str = ""


def _reminder(title: str, at: Any, zone: str = "") -> _Change:
    stamp = registered_time(at)
    return _Change("reminder", title=title, instant=stamp.timestamp(), zone=zone or stamp.strftime("%z"))


def _changes(name: str, args: Mapping[str, Any]) -> tuple[_Change, ...]:
    if name in EXTERNAL_SEND_NAMES:
        return (_Change("send", args.get("recipient", ""), args.get("text")),)
    if name in {"file_edit", "file_write"}:
        body = args.get("content" if name == "file_write" else "new_string")
        return (_Change("save", args.get("path", ""), body),)
    op = args.get("action")
    if name == "personal_task_update":
        fields = args.get("fields") or {}
        title = fields.get("title", "")
        task = _Change("task", args.get("item_id", ""), title=title, operation=op or "", status=fields.get("status", ""))
        if fields.get("remind_at") is not None:
            return task, _reminder(title, fields["remind_at"], fields.get("timezone", ""))
        return (task,)
    if name == "schedule" and op in {"add", "update"}:
        spec = args.get("schedule" if op == "add" else "patch") or {}
        trigger = spec.get("trigger") or {}
        if trigger.get("trigger_type") == "once":
            prompt = (spec.get("target") or {}).get("prompt", "")
            return (_reminder(prompt, trigger["config"]["run_at"]),)
    return ()


def _same_target(goal: ActionGoal, change: _Change, workspace: str | None) -> bool:
    if not goal.target:
        return True
    if goal.kind == "save":
        return resolve_path_from_workspace(goal.target, workspace=workspace) == resolve_path_from_workspace(
            change.target, workspace=workspace,
        )
    return goal.target == change.target


def _consistent(
    goal: ActionGoal, change: _Change, workspace: str | None, clock: tuple[float, str],
) -> bool:
    if not _same_target(goal, change, workspace):
        return False
    if goal.content_digest and (
        not isinstance(change.content, str) or hashlib.sha256(change.content.encode()).hexdigest() != goal.content_digest
    ):
        return False
    if goal.operation and goal.operation != change.operation:
        return False
    if goal.status and goal.status != change.status:
        return False
    if not goal.matches_label(change.title):
        return False
    return not goal.calendar or goal.calendar.matches(
        change.instant, change.zone, reference=clock[0], client_zone=clock[1],
    )


def consistent_with_request(
    name: str, args: Mapping[str, Any], *, user_input: str, evidence: Sequence[ToolExecutionEvidence],
    workspace: str | None,
) -> bool:
    """Reject provable conflicts. An absence of conflict never grants authorization."""
    if not user_input or name not in EXTERNAL_SEND_NAMES | {
        "file_edit", "file_write", "personal_task_update", "schedule",
    }:
        return True
    constraints = action_requirements(user_input)
    required, forbidden = constraints.required, constraints.forbidden
    if not required and not forbidden:
        return True
    try:
        for change in _changes(name, args):
            candidates = [goal for goal in required if goal.kind == change.kind]
            if any(
                goal.kind == change.kind and _same_target(goal, change, workspace)
                and not any(
                    later.instruction_index > goal.instruction_index
                    and (not goal.target or later.target)
                    and _same_target(later, change, workspace)
                    for later in candidates
                )
                for goal in forbidden
            ):
                return False
            clock = interaction_clock(evidence, time.time())
            if candidates and not any(_consistent(g, change, workspace, clock) for g in candidates):
                return False
    except (KeyError, AttributeError, ValueError, TypeError, OverflowError, OSError):
        return False
    return True
