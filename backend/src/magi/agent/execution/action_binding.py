"""Bind authorized calls to domain readbacks at the single dispatch boundary."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

from magi_plugin_sdk.delivery import DeliveryReceipt

from magi.personal_tasks.models import MutationResult, TaskMutation, TaskReference
from magi.tools.effect_ledger import ToolEffectState
from magi.core.tool_scope import EXTERNAL_SEND_NAMES, has_delivery_identity
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from .tool_metadata import ToolCapabilityMetadata

_FILE_TOOLS = frozenset({"file_read", "file_edit", "file_write", "read_chat_attachment"})
RECEIPT_TOOLS = _FILE_TOOLS | EXTERNAL_SEND_NAMES | {"personal_task_update", "schedule"}


@dataclass(frozen=True, slots=True)
class ActionReceipt:
    """Private checkpoint data. A negative instance supersedes the named target only."""

    kind: Literal["file", "save", "task", "reminder", "schedule", "send"]
    target: str
    operation: str
    confirmed: bool
    pending: bool = False
    offset: int = 0
    complete: bool = False
    version: str = ""
    range_end: int = 0
    workspace: str | None = None
    delivery_key: str = ""
    remote_key: str = ""
    parent_project: str | None = None
    suspends_child_reminders: bool = False


@dataclass(slots=True)
class ToolEffectReceipt:
    """One host-owned dispatch. Denied and read-only calls have no effect state."""

    state: ToolEffectState | None = None
    actions: tuple[ActionReceipt, ...] = ()
    metadata: ToolCapabilityMetadata | None = None
    dispatched_arguments: dict[str, Any] | None = field(default=None, repr=False)


def _object(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _positive(value: Any) -> bool:
    return type(value) is int and value > 0


def _registered_time(value: Any) -> datetime:
    if type(value) in (float, int):
        return datetime.fromtimestamp(value, timezone.utc)
    date = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    if date.tzinfo is None:
        raise ValueError("Expected a timestamp with offset")
    return date


def _file(
    name: str, args: Mapping[str, Any], data: Mapping[str, Any], success: bool, workspace: str | None,
) -> ActionReceipt:
    offset = args.get("offset", 0)
    if type(offset) is not int or offset < 0:
        raise ValueError("Invalid read offset")
    if name == "read_chat_attachment":
        target = _text(args.get("attachment_id"))
        metadata = _object(data.get("attachment"))
        valid = (
            success and target and metadata.get("attachment_id") == target
            and data.get("content_kind") == "text" and isinstance(data.get("text"), str)
            and data.get("offset") == offset
        )
        end = offset + len(data["text"]) if valid else offset
        return ActionReceipt(
            "file", target, name, bool(valid),
            offset=offset, range_end=end, version=_text(data.get("version")),
            complete=(data.get("is_complete") is True and not data.get("source_truncated")
                      and end == data.get("total_chars")),
        )
    target = resolve_path_from_workspace(_text(args.get("path")), workspace=workspace)
    valid = success and bool(args.get("path")) and data.get("path") == target
    if name == "file_read":
        valid = valid and isinstance(data.get("content"), str) and data.get("offset", 0) == offset
        end = offset + int(data.get("size") or 0)
        return ActionReceipt(
            "file", target, name, valid, offset=offset, range_end=end, version=_text(data.get("version")),
            complete=data.get("is_complete") is True and end == data.get("total_size"), workspace=workspace,
        )
    targets = data.get("validation_targets")
    row = _object(targets[0]) if isinstance(targets, list) and len(targets) == 1 else {}
    digest = _text(row.get("content_sha256"))
    valid = (
        valid and data.get("readback_verified") is True and row.get("path") == os.path.realpath(target)
        and len(digest) == 64 and bytes.fromhex(digest).hex() == digest
    )
    if name == "file_write":
        mode = args.get("mode", "overwrite")
        valid = valid and data.get("mode") == mode and isinstance(args.get("content"), str)
        if valid and mode == "overwrite":
            valid = hashlib.sha256(args["content"].encode(args.get("encoding", "utf-8"))).hexdigest() == digest
        elif valid:
            valid = mode == "append" and _positive(data.get("bytes_written"))
    else:
        count = data.get("replacements")
        valid = valid and _positive(count) and (count == 1 or args.get("replace_all") is True)
    return ActionReceipt("save", target, name, valid, version=digest if valid else "", workspace=workspace)


def _task(
    args: Mapping[str, Any], data: Mapping[str, Any], success: bool, owner: str | None,
    session: str | None, turn: str | None,
) -> tuple[ActionReceipt, ...]:
    if not owner or not session or not turn:
        return ()
    command = TaskMutation.model_validate(args)
    result = MutationResult.model_validate(data, strict=True)
    op = command.action
    if op == "delete":
        target = command.item_id or ""
        deleted = result.deleted_ids
        valid = success and result.item is None and deleted[:1] == [target] and (command.cascade or len(deleted) == 1)
        if not valid:
            return (ActionReceipt("task", target, op, False),)
        # A cascade withdraws the children's proofs. It proves only the requested delete.
        return tuple(
            receipt for key in deleted for receipt in (
                ActionReceipt("task", key, op, key == target), ActionReceipt("reminder", key, op, False),
            )
        )
    item = result.item
    if not item or not item.id:
        return ()
    target = command.item_id or item.id
    origin = TaskReference(kind="chat", id=turn, session_id=session)
    valid = success and command.matches_item(item, user_id=owner, origin=origin)
    task = ActionReceipt(
        "task", target, op, valid, parent_project=item.parent_id,
        suspends_child_reminders=item.kind == "project" and not item.permits_child_reminders,
    )
    if "remind_at" not in command.fields.model_fields_set and valid and item.remind_at:
        # A later patch may invalidate an earlier registration, never prove a new one.
        if result.reminders_pending:
            return task, ActionReceipt("reminder", target, op, False, pending=True)
        return (task,)
    if not command.fields.remind_at or not valid:
        return task, ActionReceipt("reminder", target, op, False)
    if item.status not in {"active", "waiting"}:
        return ()
    synced = (
        "reminders_pending" in result.model_fields_set and not result.reminders_pending
        and item.reminder_revision > 0 and item.reminder_revision == item.reminder_synced_revision
    )
    return task, ActionReceipt("reminder", target, op, synced, pending=not synced)


def _schedule(
    args: Mapping[str, Any], data: Mapping[str, Any], success: bool,
) -> tuple[ActionReceipt, ...]:
    """The scheduler compares the saved definition before hiding private fields."""
    op = _text(args.get("action"))
    requested = _text(args.get("schedule_id"))
    if op in {"run", "remove"}:
        ok = data.get("removed") if op == "remove" else _object(data.get("result")).get("success")
        valid = bool(success and requested and data.get("schedule_id") == requested and ok is True)
        change = ActionReceipt("schedule", requested, op, valid)
        return (change, ActionReceipt("reminder", requested, op, False)) if op == "remove" else (change,)
    if op not in {"add", "update"}:
        return ()
    record = _object(data.get("schedule"))
    target = _text(record.get("schedule_id"))
    if op == "add" and requested and not requested.startswith("agent-task:"):
        requested = f"agent-task:{requested}"
    spec = _object(args.get("schedule" if op == "add" else "patch"))
    enabled = record.get("enabled")
    valid = bool(
        success and target and data.get("readback_verified") is True
        and (requested == target or (op == "add" and not requested))
        and type(enabled) is bool and enabled is spec.get("enabled", True if op == "add" else enabled)
    )
    change = ActionReceipt("schedule", target, op, valid)
    trigger = _object(spec.get("trigger"))
    if enabled and not trigger:
        return (change,)
    if not (valid and enabled and trigger.get("trigger_type") == "once"):
        return change, ActionReceipt("reminder", target, op, False)
    _registered_time(_object(trigger.get("config")).get("run_at"))
    return change, ActionReceipt("reminder", target, op, True)


def _send(
    name: str, args: Mapping[str, Any], data: Mapping[str, Any], success: bool, session: str | None,
) -> ActionReceipt:
    recipient = _text(args.get("recipient"))
    channel, key = _text(args.get("channel_id")), _text(args.get("delivery_id"))
    payload = _object(data.get("receipt"))
    valid = False
    if success and session and has_delivery_identity(args, session) and data.get("recipient") == recipient and payload:
        receipt = DeliveryReceipt.from_dict(dict(payload))
        valid = (
            receipt.confirms(channel_id=channel, delivery_id=key, session_id=session)
            and _positive(payload.get("delivered_at_ms"))
            and bool(_text(receipt.external_message_id))
        )
    def identity(*parts: str | None) -> str:
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    return ActionReceipt(
        "send", recipient, name, valid,
        delivery_key=identity(channel, session, key) if valid else "",
        remote_key=identity(channel, recipient, payload["external_message_id"]) if valid else "",
    )


def bind_actions(
    name: str, arguments: Mapping[str, Any], *, success: bool, result: Any,
    user_id: str | None, session_id: str | None, workspace: str | None, turn_id: str | None,
) -> tuple[ActionReceipt, ...]:
    """Check structured readbacks only. Do not treat tool prose or hints as evidence."""
    data = _object(result)
    try:
        if name == "read_chat_attachment" and arguments.get("action") == "list":
            return ()
        if name in _FILE_TOOLS:
            return (_file(name, arguments, data, success, workspace),)
        if name == "personal_task_update":
            return _task(arguments, data, success, user_id, session_id, turn_id)
        if name == "schedule":
            return _schedule(arguments, data, success)
        if name in EXTERNAL_SEND_NAMES:
            return (_send(name, arguments, data, success, session_id),)
    except (ValueError, TypeError, LookupError, OverflowError, OSError):
        # Malformed or incomplete readback cannot prove delivery.
        return ()
    return ()
