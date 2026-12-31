"""Bind authorized calls to domain readbacks at the single dispatch boundary."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from magi_plugin_sdk.delivery import DeliveryReceipt

from magi.control.actions.goals import Action
from magi.tools.effect_ledger import ToolEffectState
from magi.core.tool_scope import EXTERNAL_SEND_NAMES, has_delivery_identity
from magi_plugin_sdk.workspace_paths import resolve_path_from_workspace

from .tool_metadata import ToolCapabilityMetadata

_FILE_TOOLS = frozenset({"file_read", "file_edit", "file_write", "read_chat_attachment"})
RECEIPT_TOOLS = _FILE_TOOLS | EXTERNAL_SEND_NAMES | {"personal_task_update", "schedule"}


@dataclass(frozen=True, slots=True)
class ActionReceipt:
    """Private checkpoint data. A negative instance supersedes the named target only."""

    kind: Action
    target: str
    operation: str
    confirmed: bool
    label: str = ""
    status: str = ""
    instant: float | None = None
    zone: str = ""
    offset: int = 0
    complete: bool = False
    version: str = ""
    range_end: int = 0
    content_digest: str = ""
    workspace: str | None = None
    delivery_key: str = ""
    remote_key: str = ""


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


def registered_time(value: Any) -> datetime:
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
            "file", target, name, bool(valid), _text(metadata.get("original_name")),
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
        and re.fullmatch(r"[0-9a-f]{64}", digest) is not None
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
    content = args.get("content") if name == "file_write" else args.get("new_string")
    text_digest = hashlib.sha256(content.encode()).hexdigest() if isinstance(content, str) else ""
    return ActionReceipt(
        "save", target, name, valid, version=digest if valid else "", content_digest=text_digest, workspace=workspace,
    )


def _task(
    args: Mapping[str, Any], data: Mapping[str, Any], success: bool, owner: str | None,
) -> tuple[ActionReceipt, ...]:
    item = _object(data.get("item"))
    fields = _object(args.get("fields"))
    op = _text(args.get("action"))
    target = _text(item.get("id") if op == "create" else args.get("item_id"))
    valid = bool(success and target and owner and _text(args.get("request_id")))
    if op == "delete":
        deleted = data.get("deleted_ids")
        valid = valid and isinstance(deleted, list) and target in deleted and _positive(args.get("expected_version"))
        return ActionReceipt("task", target, op, valid), ActionReceipt("reminder", target, op, False)
    version = args.get("expected_version", 0)
    valid = (
        valid and item.get("user_id") == owner and target == item.get("id")
        and type(version) is int and item.get("version") == version + 1
        and ((op == "create" and version == 0 and fields.get("title"))
             or (op in {"update", "progress"} and version > 0))
        and bool(_text(item.get("title"))) and bool(_text(item.get("status")))
    )
    for key, value in fields.items():
        actual = item.get(key)
        if key in {"due", "defer_until", "remind_at"} and isinstance(value, str) and len(value) > 10:
            valid = valid and registered_time(actual) == registered_time(value)
        elif key != "references":
            valid = valid and actual == (value.strip() if key == "title" and isinstance(value, str) else value)
    title, status = _text(item.get("title")), _text(item.get("status"))
    task = ActionReceipt("task", target, op, bool(valid), title, status)
    if "remind_at" not in fields and valid and status in {"active", "waiting"} and item.get("remind_at"):
        # An unrelated patch may keep an earlier registration, never create a new one.
        return (task,)
    synced = (
        valid and status in {"active", "waiting"} and bool(fields.get("remind_at"))
        and data.get("reminders_pending") is False and _positive(item.get("reminder_revision"))
        and item["reminder_revision"] == item.get("reminder_synced_revision")
    )
    zone = _text(item.get("timezone"))
    date = registered_time(item["remind_at"]) if synced else None
    if date is not None:
        ZoneInfo(zone)  # The stored instant may be serialized in UTC.
    return task, ActionReceipt(
        "reminder", target, op, bool(synced), title, status, date.timestamp() if date else None, zone,
    )


def _schedule(
    args: Mapping[str, Any], data: Mapping[str, Any], success: bool, owner: str | None, session: str | None,
) -> tuple[ActionReceipt, ...]:
    op = _text(args.get("action"))
    if op not in {"add", "update", "remove"}:
        return ()
    spec = _object(args.get("schedule" if op == "add" else "patch"))
    record = _object(data.get("schedule"))
    target = _text(record.get("schedule_id") if op == "add" else args.get("schedule_id"))
    rejected = (ActionReceipt("reminder", target, op, False),)
    if not success or not target or op == "remove" or record.get("enabled") is not True:
        return rejected
    trigger, actual = _object(spec.get("trigger")), _object(record.get("trigger"))
    at = _object(trigger.get("config")).get("run_at")
    payload, requested = _object(record.get("target_payload")), _object(spec.get("target"))
    # A trigger-only update retains the existing background prompt.
    prompt = _text(payload.get("prompt"))
    if not prompt or ((op == "add" or "prompt" in requested) and prompt != _text(requested.get("prompt"))):
        return rejected
    title = _text(payload.get("title"))
    origin = _object(record.get("metadata"))
    requested_id = _text(args.get("schedule_id"))
    if op == "add" and requested_id and not requested_id.startswith("agent-task:"):
        requested_id = f"agent-task:{requested_id}"
    if at is None or not (
        trigger.get("trigger_type") == "once" and (not requested_id or requested_id == target) and
        owner and session and origin.get("user_id") == owner and origin.get("session_id") == session
        and origin.get("owner_kind") == "agent_created"
        and payload.get("kind") == "agent_task" and record.get("schedule_id") == target
        and actual.get("trigger_type") == "once"
    ):
        return rejected
    date = registered_time(at)
    valid = _object(actual.get("config")).get("run_at") == date.timestamp()
    return (ActionReceipt(
        "reminder", target, op, valid, title, instant=date.timestamp(), zone=date.strftime("%z"),
    ),)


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
    body = args.get("text")
    digest = hashlib.sha256(body.encode()).hexdigest() if isinstance(body, str) else ""

    def identity(*parts: str | None) -> str:
        return hashlib.sha256(json.dumps(parts).encode()).hexdigest()

    return ActionReceipt(
        "send", recipient, name, valid, channel, content_digest=digest,
        delivery_key=identity(channel, session, key) if valid else "",
        remote_key=identity(channel, recipient, payload["external_message_id"]) if valid else "",
    )


def bind_actions(
    name: str, arguments: Mapping[str, Any], *, success: bool, result: Any,
    user_id: str | None, session_id: str | None, workspace: str | None,
) -> tuple[ActionReceipt, ...]:
    """Check structured readbacks only. Do not treat tool prose or hints as evidence."""
    data = _object(result)
    try:
        if name == "read_chat_attachment" and arguments.get("action") == "list":
            return ()
        if name in _FILE_TOOLS:
            return (_file(name, arguments, data, success, workspace),)
        if name == "personal_task_update":
            return _task(arguments, data, success, user_id)
        if name == "schedule":
            return _schedule(arguments, data, success, user_id, session_id)
        if name in EXTERNAL_SEND_NAMES:
            return (_send(name, arguments, data, success, session_id),)
    except (ValueError, TypeError, LookupError, OverflowError, OSError):
        # Malformed or incomplete readback cannot prove delivery.
        return ()
    return ()
