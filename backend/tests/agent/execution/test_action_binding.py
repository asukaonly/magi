"""Only authorized dispatches with matching, observable results prove actions."""

from __future__ import annotations

import hashlib
import json

import pytest

from magi.agent.execution.action_binding import bind_actions
from magi.agent.execution.evidence import ToolExecutionEvidence

STAMP = "2031-01-01T10:00:00+08:00"
FIELDS = {"title": "打电话", "remind_at": STAMP, "timezone": "Asia/Shanghai"}
ARGS = {"action": "create", "request_id": "request", "fields": FIELDS}
ORIGIN = dict(kind="chat", id="turn", session_id="s")
ITEM = dict(id="one", user_id="owner", version=1, status="active", **FIELDS,
            origin="user", created_at=0, updated_at=1, references=[ORIGIN],
            reminder_revision=3, reminder_synced_revision=3)


def bind(name, args, **data):
    return bind_actions(name, args, success=True, result=data, user_id="owner", session_id="s",
                        workspace="/work", turn_id="turn")


def test_one_write_proves_task_and_synchronized_reminder_and_keeps_private_details_out_of_refs():
    receipts = bind("personal_task_update", ARGS, item=ITEM, reminders_pending=False)
    assert [r.kind for r in receipts if r.confirmed] == ["task", "reminder"]
    record = ToolExecutionEvidence("personal_task_update", True, "external_write", "reconcilable",
                                   action_receipts=receipts)
    assert ToolExecutionEvidence.from_dict(json.loads(json.dumps(record.to_dict()))) == record
    assert FIELDS["title"] not in str(record.to_ref())
    assert "Asia/Shanghai" not in str(record.to_ref())


@pytest.mark.parametrize("changes", [
    {"user_id": "other"}, {"version": 2}, {"title": "打游戏"}, {"reminder_synced_revision": 2},
    {"remind_at": "2031-01-01T15:00:00+08:00"}, {"status": "completed"},
    {"timezone": "UTC"}, {"remind_at": "2031-01-01T10:00:00Z"}, {"remind_at": "bad"},
    {"references": []}, {"references": [{**ORIGIN, "session_id": "other"}]},
])
def test_mismatched_registration_is_never_positive(changes):
    rows = bind("personal_task_update", ARGS, item={**ITEM, **changes}, reminders_pending=False)
    assert not any(r.confirmed for r in rows if r.kind == "reminder")


def test_progress_cannot_claim_an_existing_reminder_or_a_different_task():
    progress = dict(action="progress", request_id="step", note="ok", item_id="one", expected_version=1,
                    fields={"status": "waiting"})
    item = {**ITEM, "version": 2, "status": "waiting"}
    rows = bind("personal_task_update", progress, item=item)
    assert [(r.kind, r.confirmed) for r in rows] == [("task", True)]
    for changes in ({"status": "active"}, {"id": "other"}, {"version": 3}):
        assert not any(r.confirmed for r in bind("personal_task_update", progress, item={**item, **changes}))
    delete = dict(action="delete", item_id="one", request_id="trash", expected_version=2)
    rows = bind("personal_task_update", delete, deleted_ids=["one"])
    assert rows[0].confirmed and not rows[1].confirmed
    assert not bind("personal_task_update", delete, deleted_ids=["two"])[0].confirmed


def test_schedule_requires_a_verified_mutation_even_when_the_definition_is_private():
    trigger = {"trigger_type": "once", "config": {"run_at": STAMP}}
    spec = {"trigger": trigger, "target": {"prompt": "Call"}}
    command = {"action": "add", "schedule_id": "one", "schedule": spec}
    record = {"schedule_id": "agent-task:one", "enabled": True}
    data = {"schedule": record, "readback_verified": True}
    change, reminder = bind("schedule", command, **data)
    assert change.confirmed and change.kind == "schedule"
    assert reminder.confirmed and reminder.target == record["schedule_id"]
    assert not bind("schedule", {"action": "get"}, **data)
    assert not bind("schedule", command, schedule=record)[0].confirmed
    assert not bind("schedule", {**command, "schedule_id": "two"}, **data)[0].confirmed
    retime = {"action": "update", "schedule_id": record["schedule_id"], "patch": {"trigger": trigger}}
    assert bind("schedule", retime, **data)[1].confirmed
    assert not bind("schedule", command, readback_verified=True, schedule={**record, "enabled": False})[0].confirmed


@pytest.mark.parametrize("op", ["add", "update", "remove", "run"])
def test_schedule_changes_are_not_automatically_reminders(op):
    identity = "agent-task:one"
    command = {"action": op, "schedule_id": identity}
    if op in {"add", "update"}:
        command["schedule" if op == "add" else "patch"] = {"enabled": False}
        data = {"schedule": {"schedule_id": identity, "enabled": False}, "readback_verified": True}
    elif op == "remove":
        data = {"schedule_id": identity, "removed": True}
    else:
        data = {"schedule_id": identity, "result": {"success": True}}
    assert [row.kind for row in bind("schedule", command, **data) if row.confirmed] == ["schedule"]
    assert not any(row.confirmed for row in bind("schedule", {**command, "schedule_id": "wrong"}, **data))


def test_reads_bind_managed_identity_or_canonical_authorized_path(tmp_path):
    name = str(tmp_path / "note.md")
    assert bind("file_read", {"path": name}, path=name, content="")[0].confirmed
    assert not bind("file_read", {"path": name}, path=name + "2", content="")[0].confirmed
    assert not bind("file_read", {"path": name}, path=name)[0].confirmed
    data = dict(attachment={"attachment_id": "a", "original_name": "note.md"}, text="", content_kind="text", offset=0)
    assert bind("read_chat_attachment", {"attachment_id": "a"}, **data)[0].confirmed
    assert not bind("read_chat_attachment", {"attachment_id": "b"}, **data)[0].confirmed


def test_mutation_must_match_authorized_bytes_and_readback_version(tmp_path):
    path = str(tmp_path.resolve() / "output.txt")
    args = dict(path=path, content="snow☃")
    digest = hashlib.sha256(args["content"].encode()).hexdigest()
    data = dict(path=path, readback_verified=True, mode="overwrite",
                validation_targets=[dict(path=path, content_sha256=digest)])
    assert bind("file_write", args, **data)[0].confirmed
    assert not bind("file_write", {**args, "content": "different"}, **data)[0].confirmed
    assert not bind("file_write", args, **{**data, "readback_verified": False})[0].confirmed
    assert not bind("file_edit", args, **data, replacements=2)[0].confirmed


def test_unregistered_fuzzy_send_name_cannot_prove_delivery():
    assert not bind("vendor_send_message", {"recipient": "A"}, recipient="A")


def test_utc_serialization_of_the_same_instant_preserves_the_declared_timezone():
    item = {**ITEM, "remind_at": "2031-01-01T02:00:00Z"}
    task, reminder = bind("personal_task_update", ARGS, item=item, reminders_pending=False)
    assert task.confirmed and reminder.confirmed
    assert task.target == reminder.target == ITEM["id"]
