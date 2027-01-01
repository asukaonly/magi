import pytest
import os
import json
import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
from magi.api.routers.notifications_routes import build_default_notifications_router
from magi.i18n import language_context
from magi.notifications.actions import materialize_event, notification_target
from magi.notifications.service import NotificationService
from magi.notifications.store import NotificationRow, NotificationStore


def test_inbox_destinations_and_lifecycle(tmp_path):
    store = NotificationStore(tmp_path / "notifications.db")
    store.ensure_schema()
    event = dict(user_id="local_user", session_id="session", payload={"request_id": "question"})
    for _ in range(2):
        assert materialize_event(store, channel="control.ask.requested", **event)
    rows = store.list_for_user("local_user")
    assert len(rows) == 1
    assert notification_target(rows[0]).model_dump() == {"kind": "chat", "id": "session"}
    assert store.push_feed("local_user", None) == {"next_id": rows[0].id, "items": []}
    assert store.push_feed("local_user", 0)["items"][0]["id"] == rows[0].id
    assert materialize_event(store, channel="control.ask.answered", **event)
    assert store.push_feed("local_user", 0)["items"] == []
    assert not materialize_event(store, channel="agent_response_chunk", **event)
    payload = {"task_id": "task", "status": "succeeded", "attempt_index": 1, "spec": {"title": "Research"}}
    assert materialize_event(store, channel="background_task_state_changed", **dict(event, payload=payload))
    assert len(store.push_feed("local_user", 0)["items"]) == 1


@pytest.mark.parametrize(("language", "titles"), [
    ("en", ["Task needs attention", "Task partially completed", "Task completed"]),
    ("zh-CN", ["任务需要处理", "任务部分完成", "任务已完成"]),
])
def test_inbox_distinguishes_partial_work_and_deduplicates_each_attempt(tmp_path, language, titles):
    store = NotificationStore(tmp_path / "inbox.db")
    store.ensure_schema()
    with language_context(language):
        for task, attempt, status in (("a", 0, "failed"), ("a", 1, "partial"), ("b", 0, "succeeded")):
            event = dict(
                channel="background_task_state_changed", user_id="local_user", session_id="s",
                payload={"task_id": task, "status": status, "attempt_index": attempt,
                         "spec": {"title": "Research"}, "summary": "private findings"},
            )
            for _ in range(2):
                assert materialize_event(store, **event)
        for status in ("pending", "cancelled", "running", "suspended_waiting_user"):
            assert not materialize_event(
                store, channel="background_task_state_changed", user_id="local_user", session_id="s",
                payload={"task_id": "ignored", "status": status},
            )
    rows = store.list_for_user("local_user")
    assert [item.title for item in reversed(rows)] == titles
    assert all(item.body == "Research" and json.loads(item.payload_json) == {"session_id": "s"} for item in rows)


def test_feed_expiry_and_public_notification_read(tmp_path):
    store = NotificationStore(tmp_path / "notifications.db")
    store.ensure_schema()
    now = int(time.time() * 1000)
    old = store.insert(NotificationRow(user_id="local_user", kind="personal_task_reminder", dedupe_key="old", title="Private title", body="Private body", created_at_ms=now - 301000))
    live = store.insert(NotificationRow(user_id="local_user", kind="personal_task_reminder", dedupe_key="live", title="Title", body="Body", payload_json=json.dumps({"personal_item_id": "todo"})))
    other = store.insert(NotificationRow(user_id="other", kind="personal_task_reminder", dedupe_key="other", title="Other", body="Other"))
    feed = store.push_feed("local_user", 0)
    assert [item["id"] for item in feed["items"]] == [live]
    assert "Private" not in json.dumps(feed)
    assert feed["next_id"] == live
    service = NotificationService(store=store)
    app = FastAPI()
    router = build_default_notifications_router(service_dep=lambda: service)
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["notifications"]))
    client = TestClient(app, headers={"x-magi-data-epoch": os.environ["MAGI_DATA_EPOCH"]})
    assert client.get(f"/notifications/{live}", headers={"x-magi-data-epoch": "old"}).status_code == 409
    assert client.get(f"/notifications/{live}").json()["target"] == {"kind": "task", "id": "todo"}
    assert client.get(f"/notifications/{other}").status_code == 404
    store.mark_dismissed(old, "explicit")
    assert client.get(f"/notifications/{old}").status_code == 404


def test_chat_deletion_removes_only_its_inbox_records(tmp_path):
    from magi.runtime_trace.persistence.chat_cleanup import SqliteTraceContentRepository
    path = tmp_path / "notifications.db"
    store = NotificationStore(path)
    store.ensure_schema()
    for session in ["one", "two"]:
        materialize_event(store, channel="control.ask.requested", user_id="local_user", session_id=session, payload={"request_id": "q"})
    SqliteTraceContentRepository(path).delete_session(user_id="local_user", session_id="one")
    rows = store.list_for_user("local_user")
    assert len(rows) == 1 and notification_target(rows[0]).id == "two"


@pytest.mark.asyncio
async def test_control_publisher_uses_the_canonical_owner_when_request_omits_it(tmp_path, monkeypatch):
    from magi.control.common import events
    from magi.notifications import actions
    from magi.runtime_trace import provider
    store = NotificationStore(tmp_path / "notifications.db")
    store.ensure_schema()

    class Trace:
        async def append_notification(self, record):
            return 1

    monkeypatch.setattr(events, "resolve_runtime_trace_store", Trace)
    monkeypatch.setattr(provider, "resolve_runtime_trace_store", Trace)
    monkeypatch.setattr(actions, "get_notification_store", lambda: store)
    for requested, resolved in [("control.ask.requested", "control.ask.answered"), ("control.permission.requested", "control.permission.resolved")]:
        payload = {"request_id": requested}
        await events.publish_control_event(requested, payload, session_id="session")
        assert len(store.push_feed("local_user", 0)["items"]) == 1
        await events.publish_control_event(resolved, payload, session_id="session")
        assert not store.push_feed("local_user", 0)["items"]


@pytest.mark.parametrize(
    ("suffix", "body", "result"),
    [
        ("mark-read", {"all": True}, "read"),
        ("dismiss-all", None, "dismissed"),
        ("{notification_id}/dismiss", None, "dismissed"),
    ],
)
def test_inbox_write_rejects_old_epoch(tmp_path, suffix, body, result):
    store = NotificationStore(tmp_path / "notifications.db")
    store.ensure_schema()
    item = store.insert(NotificationRow(
        user_id="local_user", kind="personal_task_reminder", dedupe_key="new", title="Task", body="Reminder",
    ))
    service = NotificationService(store=store)
    router = build_default_notifications_router(service_dep=lambda: service)
    app = FastAPI()
    app.include_router(_build_public_router(router, _PUBLIC_ROUTE_METHODS["notifications"]))
    client = TestClient(app)
    path = "/notifications/" + suffix.format(notification_id=item)
    assert client.post(path, json=body, headers={"x-magi-data-epoch": "old"}).status_code == 409
    assert store.get(item).status == "unread"
    headers = {"x-magi-data-epoch": os.environ["MAGI_DATA_EPOCH"]}
    assert client.post(path, json=body, headers=headers).status_code == 200
    assert store.get(item).status == result


@pytest.mark.parametrize(
    ("language", "expected_title", "expected_reason"),
    [
        ("en", "Scheduled task could not run", "The bound workspace folder is no longer available."),
        ("zh-CN", "定时任务未能执行", "绑定的工作目录已变更或不可用。"),
    ],
)
def test_scheduled_dispatch_failure_materializes_safe_inbox_alert(
    tmp_path, language, expected_title, expected_reason
):
    from magi.notifications.actions import materialize_scheduled_dispatch_failure

    store = NotificationStore(tmp_path / "inbox.db")
    store.ensure_schema()
    with language_context(language):
        for _ in range(2):
            assert materialize_scheduled_dispatch_failure(
                store,
                user_id="local_user",
                schedule_id="agent-task:review",
                display_title="Project review",
                triggered_at=1700000000.5,
                reason_code="workspace_unavailable",
                session_id="session-1",
            )
        assert materialize_scheduled_dispatch_failure(
            store,
            user_id="local_user",
            schedule_id="agent-task:desktop",
            display_title=None,
            triggered_at=1700000001.0,
            reason_code="unexpected_raw_code",
            session_id=None,
        )

    rows = store.list_for_user("local_user")
    assert len(rows) == 2
    by_key = {row.dedupe_key: row for row in rows}
    chat_row = by_key["scheduled-dispatch-failed:agent-task:review:1700000000"]
    assert chat_row.kind == "background_task_finished"
    assert chat_row.title == expected_title
    assert chat_row.body == f"Project review: {expected_reason}"
    assert json.loads(chat_row.payload_json) == {
        "schedule_id": "agent-task:review",
        "reason_code": "workspace_unavailable",
        "session_id": "session-1",
    }
    assert notification_target(chat_row).model_dump() == {"kind": "chat", "id": "session-1"}

    desktop_row = by_key["scheduled-dispatch-failed:agent-task:desktop:1700000001"]
    assert json.loads(desktop_row.payload_json) == {
        "schedule_id": "agent-task:desktop",
        "reason_code": "execution_blocked",
    }
    assert notification_target(desktop_row).model_dump() == {"kind": "task", "id": "agent-task:desktop"}
    assert len(store.push_feed("local_user", 0)["items"]) == 2
