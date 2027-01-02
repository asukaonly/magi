"""Reminders converge with current commitments and never resurrect dismissed alerts."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from magi.bootstrap.personal_tasks import PersonalTaskRemindersModule
from magi.core.tool_context import ToolExecutionContext
from magi.notifications.store import NotificationStore
from magi.personal_tasks.models import ItemPatch, TaskMutation
from magi.personal_tasks.tools import PersonalTaskQueryTool, PersonalTaskUpdateTool


@pytest.fixture
def reminders(personal_service, tmp_path, monkeypatch):
    clock = {"now": 1900000000.0}
    monkeypatch.setattr("magi.personal_tasks.store.time.time", lambda: clock["now"])
    monkeypatch.setattr(
        "magi.bootstrap.personal_tasks._emit_notification_added_signal", AsyncMock()
    )
    module = PersonalTaskRemindersModule(SimpleNamespace())
    module._service = personal_service
    module._notifications = NotificationStore(str(tmp_path / "notifications.db"))
    module._notifications.ensure_schema()
    scheduled = {}

    async def schedule_once(**kwargs):
        scheduled[kwargs["schedule_id"]] = SimpleNamespace(**kwargs)

    async def unschedule(schedule_id):
        scheduled.pop(schedule_id, None)

    module._scheduler = SimpleNamespace(
        schedule_interval=AsyncMock(),
        schedule_once=AsyncMock(side_effect=schedule_once),
        unschedule=AsyncMock(side_effect=unschedule),
        repository=SimpleNamespace(
            list_schedules=AsyncMock(side_effect=lambda **_: list(scheduled.values()))
        ),
    )
    personal_service.on_changed = module.reconcile
    return module, clock, scheduled


async def create_reminder(service, clock):
    return (
        await service.mutate(
            "local_user",
            TaskMutation(
                request_id="remind",
                action="create",
                fields=ItemPatch(
                    title="Call customer",
                    remind_at=datetime.fromtimestamp(clock["now"] + 60, timezone.utc).isoformat(),
                ),
            ),
            actor="user",
        )
    ).item


@pytest.mark.asyncio
async def test_agent_corrects_invalid_reminder_before_any_write_and_schedules_exactly_once(reminders, private_tools):
    _, clock, scheduled = reminders
    context = ToolExecutionContext(
        capabilities=private_tools,
        agent_id="chat",
        env_vars={"user_id": "local_user", "session_id": "session", "turn_id": "turn"},
    )
    tool = PersonalTaskUpdateTool()
    query = PersonalTaskQueryTool()
    instant = int(clock["now"]) + 600
    fields = {"title": "Call customer", "timezone": "UTC"}
    command = {"request_id": "reminder-1", "action": "create", "fields": fields}
    for invalid in (instant, str(instant), "2032-03-01T09:00:00", "2032-03-01"):
        fields["remind_at"] = invalid
        failure = await tool.execute(command, context)
        assert not failure.success and failure.error_code == "PERSONAL_TASK_UPDATE_FAILED"
        assert "fields.remind_at" in failure.error and "ISO 8601" in failure.error
        assert str(invalid) not in failure.error
    before = await query.execute({"view": "next"}, context)
    assert before.data["total"] == 0 and not scheduled
    assert before.data["coverage"] == {
        "scope": "matching_personal_tasks",
        "view": "next",
        "excludes": ["calendar_events", "conversation_history"],
    }
    fields["remind_at"] = datetime.fromtimestamp(instant, timezone.utc).isoformat()
    result = await tool.execute(command, context)
    assert result.success and not result.data["reminders_pending"]
    item = result.data["item"]
    assert item["reminder_revision"] == item["reminder_synced_revision"] == 1
    from magi.agent.execution.action_binding import bind_actions

    confirmed = bind_actions("personal_task_update", command, success=True, result=result.data,
                             user_id="local_user", session_id="session", workspace=None, turn_id="turn")
    assert [receipt.kind for receipt in confirmed if receipt.confirmed] == ["task", "reminder"]
    assert confirmed[1].target == item["id"] and datetime.fromisoformat(item["remind_at"]).timestamp() == instant
    replay = await tool.execute(command, context)
    assert replay.success and replay.data["replayed"]
    assert len(scheduled) == 1
    assert next(iter(scheduled.values())).run_at == instant
    assert (await query.execute({}, context)).data["total"] == 1


@pytest.mark.asyncio
async def test_delivery_is_once_and_delete_removes_dismissed_notification(
    personal_service, reminders
):
    module, clock, scheduled = reminders
    item = await create_reminder(personal_service, clock)
    assert item.reminder_revision == item.reminder_synced_revision
    context = SimpleNamespace(schedule=next(iter(scheduled.values())))
    clock["now"] += 61
    await module._fire(context)
    rows = module._notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder")
    assert len(rows) == 1
    module._notifications.mark_dismissed(rows[0].id, "explicit")
    await module._fire(context)
    assert module._notifications.list_for_user("local_user") == []
    assert (
        len(module._notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder"))
        == 1
    )
    await personal_service.mutate(
        "local_user",
        TaskMutation(
            request_id="delete", action="delete", item_id=item.id, expected_version=item.version
        ),
        actor="user",
    )
    assert not scheduled
    assert (
        module._notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder")
        == []
    )
    assert (await module._fire(context)).message == "personal_item_deleted"


@pytest.mark.asyncio
async def test_edit_after_delivery_does_not_request_another_registration(personal_service, reminders):
    module, clock, scheduled = reminders
    item = await create_reminder(personal_service, clock)
    clock["now"] += 61
    await module._fire(SimpleNamespace(schedule=next(iter(scheduled.values()))))
    change = await personal_service.mutate("local_user", TaskMutation(
        request_id="edit", action="update", item_id=item.id, expected_version=item.version,
        fields=ItemPatch(title="Called"),
    ), actor="user")
    assert not change.reminders_pending
    module._scheduler.schedule_once.assert_awaited_once()


@pytest.mark.asyncio
async def test_retime_completion_and_missed_deadline_do_not_send_old_alerts(
    personal_service, reminders
):
    module, clock, scheduled = reminders
    item = await create_reminder(personal_service, clock)
    old = SimpleNamespace(schedule=next(iter(scheduled.values())))
    changed = (
        await personal_service.mutate(
            "local_user",
            TaskMutation(
                request_id="retime",
                action="update",
                item_id=item.id,
                expected_version=1,
                fields=ItemPatch(
                    remind_at=datetime.fromtimestamp(clock["now"] + 120, timezone.utc).isoformat()
                ),
            ),
            actor="user",
        )
    ).item
    assert len(scheduled) == 1
    assert (await module._fire(old)).message == "personal_reminder_obsolete"
    current = SimpleNamespace(schedule=next(iter(scheduled.values())))
    clock["now"] += 500
    assert (await module._fire(current)).message == "personal_reminder_missed_while_offline"
    assert module._notifications.unread_count("local_user") == 0
    completed = (
        await personal_service.mutate(
            "local_user",
            TaskMutation(
                request_id="complete",
                action="update",
                item_id=item.id,
                expected_version=changed.version,
                fields=ItemPatch(status="completed"),
            ),
            actor="user",
        )
    ).item
    assert completed.remind_at is None and not scheduled


@pytest.mark.asyncio
@pytest.mark.parametrize("delay,expected", [(61, True), (360, True), (361, False)])
async def test_scheduler_outage_retries_and_respects_delivery_grace(
    personal_service, reminders, monkeypatch, delay, expected
):
    module, clock, scheduled = reminders
    await module.reconcile()
    assert module._scheduler.schedule_interval.call_args.kwargs["seconds"] == 3600
    monkeypatch.setattr("magi.bootstrap.personal_tasks._RETRY_INTERVAL", 0.01)
    list_schedules = module._scheduler.repository.list_schedules
    list_working = list_schedules.side_effect
    list_schedules.side_effect = RuntimeError("Reminder schedules unavailable")
    module._scheduler.schedule_interval.side_effect = RuntimeError("Interval registration unavailable")

    item = await create_reminder(personal_service, clock)
    retry = module._retry_task
    assert retry is not None
    assert item.reminder_synced_revision != item.reminder_revision
    with pytest.raises(RuntimeError, match="Reminder schedules unavailable"):
        await module.reconcile()
    assert module._retry_task is retry

    clock["now"] += delay
    list_schedules.side_effect = list_working
    await asyncio.wait_for(asyncio.shield(retry), 2)
    repaired = (await personal_service.store.get("local_user", item.id)).item
    assert repaired.reminder_synced_revision == repaired.reminder_revision
    assert module._retry_task is None
    assert len(scheduled) == int(expected)
    if expected:
        context = SimpleNamespace(schedule=next(iter(scheduled.values())))
        assert (await module._fire(context)).message == "personal_reminder_delivered"
        assert (await module._fire(context)).message == "personal_reminder_already_delivered"
    assert module._notifications.unread_count("local_user") == int(expected)


@pytest.mark.asyncio
async def test_external_repair_cancels_sleeping_retry(personal_service, reminders):
    module, clock, scheduled = reminders
    register = module._scheduler.schedule_once.side_effect
    async def persist_without_binding(**kwargs):
        await register(**kwargs)
        raise RuntimeError("Job store unavailable after definition write")

    module._scheduler.schedule_once.side_effect = persist_without_binding
    item = await create_reminder(personal_service, clock)
    retry = module._retry_task
    assert retry is not None
    assert item.reminder_synced_revision != item.reminder_revision
    module._scheduler.schedule_once.side_effect = register
    await module.reconcile()
    assert retry.cancelled() and module._retry_task is None
    assert module._scheduler.schedule_once.await_count == 2
    repaired = (await personal_service.store.get("local_user", item.id)).item
    assert repaired.reminder_synced_revision == repaired.reminder_revision and len(scheduled) == 1


@pytest.mark.asyncio
async def test_startup_failure_retries_and_shutdown_cancels_before_restart(
    personal_service, reminders, monkeypatch
):
    module, clock, scheduled = reminders
    scheduler = module._scheduler
    scheduler.register_handler = Mock()
    module._context = SimpleNamespace(
        scheduler=SimpleNamespace(scheduler_service=scheduler),
        runtime_commands=SimpleNamespace(full_clear_recovery_pending=False),
    )
    monkeypatch.setattr("magi.bootstrap.personal_tasks.get_notification_store", lambda: module._notifications)
    personal_service.on_changed = None
    item = await create_reminder(personal_service, clock)
    list_schedules = scheduler.repository.list_schedules
    list_working = list_schedules.side_effect
    list_schedules.side_effect = RuntimeError("Scheduler unavailable")
    await module.init()
    retry = module._retry_task
    assert retry is not None and personal_service.on_changed == module.reconcile
    await module.shutdown()
    assert retry.cancelled() and personal_service.on_changed is None

    list_schedules.side_effect = list_working
    await module.init()
    assert len(scheduled) == 1
    repaired = (await personal_service.store.get("local_user", item.id)).item
    assert repaired.reminder_synced_revision == repaired.reminder_revision
    await module.shutdown()
    scheduler.schedule_interval.reset_mock()
    await module.init()
    scheduler.schedule_interval.assert_awaited_once()
    await module.shutdown()


@pytest.mark.asyncio
async def test_hourly_registration_recovers_on_independent_timer(reminders, monkeypatch):
    module, _, _ = reminders
    monkeypatch.setattr("magi.bootstrap.personal_tasks._RETRY_INTERVAL", 0.01)
    register = module._scheduler.schedule_interval
    register.side_effect = RuntimeError("Interval registration unavailable")
    with pytest.raises(RuntimeError, match="Interval registration unavailable"):
        await module.reconcile()
    retry = module._retry_task
    assert retry is not None
    register.side_effect = None
    await asyncio.wait_for(asyncio.shield(retry), 2)
    assert register.await_count == 2
    assert register.call_args.kwargs["seconds"] == 3600
    assert module._retry_task is None


@pytest.mark.asyncio
async def test_repair_skips_synced_reminder_writes(personal_service, reminders, monkeypatch):
    module, clock, _ = reminders
    await create_reminder(personal_service, clock)
    mark = AsyncMock(wraps=personal_service.store.mark_reminder)
    monkeypatch.setattr(personal_service.store, "mark_reminder", mark)
    await module.reconcile()
    mark.assert_not_awaited()
    module._scheduler.schedule_interval.assert_awaited_once()


@pytest.mark.asyncio
async def test_chat_tool_defaults_reminder_delivery_to_chat_and_respects_explicit_notify(
    reminders, private_tools
):
    _, clock, _ = reminders
    context = ToolExecutionContext(
        capabilities=private_tools,
        agent_id="chat",
        env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "turn-1"},
    )
    tool = PersonalTaskUpdateTool()
    due_one = datetime.fromtimestamp(clock["now"] + 300, timezone.utc).isoformat()
    due_two = datetime.fromtimestamp(clock["now"] + 600, timezone.utc).isoformat()

    created_default = await tool.execute(
        {
            "request_id": "chat-default",
            "action": "create",
            "fields": {"title": "Drink water", "remind_at": due_one, "timezone": "UTC"},
        },
        context,
    )
    assert created_default.success
    assert created_default.data["item"]["reminder_delivery"] == "chat"

    created_notify = await tool.execute(
        {
            "request_id": "chat-notify",
            "action": "create",
            "fields": {
                "title": "Silent reminder",
                "remind_at": due_one,
                "reminder_delivery": "notify",
                "timezone": "UTC",
            },
        },
        context,
    )
    assert created_notify.success
    assert created_notify.data["item"]["reminder_delivery"] == "notify"

    # Retiming an existing notify-only reminder preserves reminder_delivery='notify'.
    retimed = await tool.execute(
        {
            "request_id": "chat-notify-retime",
            "action": "update",
            "item_id": created_notify.data["item"]["id"],
            "expected_version": created_notify.data["item"]["version"],
            "fields": {"remind_at": due_two},
        },
        context,
    )
    assert retimed.success
    assert retimed.data["item"]["reminder_delivery"] == "notify"


@pytest.mark.asyncio
async def test_fire_delivers_chat_outreach_only_when_reminder_delivery_is_chat(
    personal_service, reminders, monkeypatch
):
    from magi.outreach.contracts import OutreachKind
    from magi.personal_tasks.models import TaskReference

    module, clock, scheduled = reminders
    outreach_submit = AsyncMock()
    module._context = SimpleNamespace(
        outreach=SimpleNamespace(service=SimpleNamespace(submit=outreach_submit)),
    )
    read_service = SimpleNamespace(
        aget_session_summary=AsyncMock(
            side_effect=lambda user_id, sid: SimpleNamespace(session_id=sid) if sid == "session-live" else None
        ),
        alist_sessions=AsyncMock(return_value=[SimpleNamespace(session_id="session-fallback")]),
    )
    monkeypatch.setattr("magi.bootstrap.personal_tasks.get_chat_read_service", lambda: read_service)

    due = datetime.fromtimestamp(clock["now"] + 60, timezone.utc).isoformat()
    notify_item = (
        await personal_service.mutate(
            "local_user",
            TaskMutation(
                request_id="notify-item",
                action="create",
                fields=ItemPatch(title="Quiet task", remind_at=due, reminder_delivery="notify"),
            ),
            actor="user",
            references=[TaskReference(kind="chat", id="t1", session_id="session-live")],
        )
    ).item
    chat_item = (
        await personal_service.mutate(
            "local_user",
            TaskMutation(
                request_id="chat-item",
                action="create",
                fields=ItemPatch(title="Drink water", remind_at=due, reminder_delivery="chat"),
            ),
            actor="user",
            references=[TaskReference(kind="chat", id="t2", session_id="session-live")],
        )
    ).item
    fallback_item = (
        await personal_service.mutate(
            "local_user",
            TaskMutation(
                request_id="ui-chat-item",
                action="create",
                fields=ItemPatch(title="Stretch", remind_at=due, reminder_delivery="chat"),
            ),
            actor="user",
        )
    ).item

    clock["now"] += 61
    for item in (notify_item, chat_item, fallback_item):
        schedule_id = f"personal-task:{item.id}:{item.reminder_revision}"
        result = await module._fire(SimpleNamespace(schedule=scheduled[schedule_id]))
        assert result.message == "personal_reminder_delivered"

    assert len(module._notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder")) == 3
    assert outreach_submit.await_count == 2
    first_intent = outreach_submit.await_args_list[0].args[0]
    second_intent = outreach_submit.await_args_list[1].args[0]
    assert first_intent.kind is OutreachKind.PERSONAL_TASK_REMINDER
    assert first_intent.origin_session_id == "session-live"
    assert first_intent.title == "Drink water"
    assert first_intent.payload == {"personal_item_id": chat_item.id, "reminder_revision": 1}
    assert second_intent.kind is OutreachKind.PERSONAL_TASK_REMINDER
    assert second_intent.origin_session_id == "session-fallback"
    assert second_intent.title == "Stretch"
