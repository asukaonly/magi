"""Exercise reminder registration through the chat loop and the real scheduler."""

import json
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from _shared.chat_inputs import delivery_envelope
from agent.agent_run_helpers import run_agent
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall
from magi.agent.turn_input import UserTurnInput
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.bootstrap.personal_tasks import PersonalTaskRemindersModule
from magi.bootstrap.tool_capabilities import build_tool_capabilities
from magi.chat.storage.sqlite_store import SqliteChatRepository
from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
from magi.notifications.store import NotificationStore, get_notification_store
from magi.personal_tasks.service import PersonalTaskService
from magi.personal_tasks.store import PersonalTaskStore
from magi.personal_tasks.tools import PersonalTaskUpdateTool
from magi.runtime_trace.store import RuntimeTraceStore
from magi.scheduler import ScheduledTargetType, TriggerType
from magi.scheduler.management import ScheduleActorContext, ScheduleManagementService
from magi.scheduler.service import SchedulerService
from magi.tools.builtin.current_time_tool import CurrentTimeTool
from magi.tools.builtin.schedule_tool import ScheduleTool
from magi.tools.registry import ToolRegistry

REQUEST = "过5分钟提醒我喝水"
CONFIRMATION = "设好了，5分钟后提醒你喝水。"
ZONE = "Asia/Shanghai"


@pytest.fixture
async def reminder_runtime(runtime_paths_with_schema, monkeypatch):
    paths = runtime_paths_with_schema
    chat = SqliteChatRepository(db_path=str(paths.chat_db_path))
    await chat.create_user_turn_once(
        user_id="local_user", session_id="session", turn_id="turn", message_text=REQUEST,
        created_at_ms=int(time.time() * 1000), request_fingerprint="water-turn",
        runtime_envelope={
            **delivery_envelope("local_user", "session", "turn", REQUEST),
            "client_environment": {"os": "macos", "timezone": ZONE},
        },
    )
    monkeypatch.setattr("magi.chat.provider.get_chat_store", lambda: chat)
    tasks = PersonalTaskService(PersonalTaskStore(str(paths.personal_tasks_db_path)))
    scheduler = SchedulerService(db_path=paths.scheduler_db_path, runtime_dir=paths.runtime_dir)
    monkeypatch.setattr("magi.personal_tasks.service._service", tasks)
    monkeypatch.setattr("magi.notifications.store._STORE", NotificationStore(paths.runtime_trace_db_path))
    monkeypatch.setattr("magi.tools.schedule_context.require_scheduler_service", lambda: scheduler)
    monkeypatch.setattr("magi.tools.capabilities._provider", build_tool_capabilities)
    context = RuntimeBootstrapContext()
    context.scheduler.scheduler_service = scheduler
    reminders = PersonalTaskRemindersModule(context)
    await scheduler.start(paused=True)
    try:
        await reminders.init()
        yield tasks, scheduler
    finally:
        await reminders.shutdown()
        await scheduler.stop()
        await chat.shutdown()


def _reminder_call(tool, due, schedule_id=None):
    if tool == "personal_task_update":
        args = {
            "action": "create", "request_id": "water-1", "expected_version": 0,
            "fields": {
                "title": "喝水", "kind": "action", "status": "active", "timezone": ZONE,
                "remind_at": due.isoformat(),
            },
        }
    elif schedule_id is not None:
        args = {"action": "update", "schedule_id": schedule_id, "patch": {
            "trigger": {"trigger_type": "once", "config": {"run_at": due.isoformat()}},
        }}
    else:
        args = {"action": "add", "schedule": {
            "title": "喝水提醒", "trigger": {"trigger_type": "once", "config": {"run_at": due.isoformat()}},
            "target": {"prompt": "提醒用户：该喝水啦。"},
        }}
    return ToolCall(id="water", name=tool, arguments=args)


async def _run_reminder(paths, tool, *, minutes=5, schedule_id=None):
    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(paths.background_tasks_db_path)))
    registry.register(CurrentTimeTool)
    registry.register(PersonalTaskUpdateTool if tool == "personal_task_update" else ScheduleTool)
    observations = []
    host = FunctionCallingOrchestrator(
        tool_registry=registry, llm_adapter=SimpleNamespace(model_name="offline", provider_name="test"),
        tool_observer=observations.append,
    )

    async def respond(**kwargs):
        if not observations:
            call = ToolCall(id="time", name="current_time", arguments={})
        elif len(observations) == 1:
            now = datetime.fromisoformat(observations[0].data["local_datetime"])
            call = _reminder_call(tool, now + timedelta(minutes=minutes), schedule_id)
        else:
            return {"content": CONFIRMATION}
        return {"tool_calls": [call], "assistant_message": {
            "role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function",
                "function": {"name": call.name, "arguments": json.dumps(call.arguments)},
            }],
        }}

    host._call_llm_with_tools = respond
    use = UseContext.capture(owner_id="local_user", sender_ref="local_user", persona_id=None,
                             visibility_scope=OWNER_PRIVATE, purpose="chat")
    with bind_use(use):
        result = await run_agent(
            host, turn=UserTurnInput(text=REQUEST), user_id="local_user", session_id="session",
            turn_id="turn", system_prompt="Set the requested reminder.", selected_tools=["current_time", tool],
            execution_workspace=str(paths.base_dir), max_iterations=3,
        )
    assert [row.tool_name for row in observations] == ["current_time", tool]
    assert observations[0].data["basis"] == "interaction_client"
    return result, datetime.fromisoformat(observations[0].data["local_datetime"])


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["personal_task_update", "schedule"])
async def test_relative_reminder_dispatch_and_confirmation(tool, reminder_runtime, runtime_paths_with_schema):
    tasks, scheduler = reminder_runtime
    result, now = await _run_reminder(runtime_paths_with_schema, tool)
    assert not result.tool_failures
    assert result.succeeded and result.content == CONFIRMATION
    assert result.effects.applied == 1
    schedules = await scheduler.repository.list_schedules(enabled_only=True)
    (scheduled,) = [row for row in schedules if row.trigger.trigger_type is TriggerType.ONCE]
    assert scheduled.trigger.config["run_at"] == now.timestamp() + 300
    if tool == "personal_task_update":
        assert scheduled.target_type is ScheduledTargetType.PERSONAL_TASK_REMINDER
        item = (await tasks.store.get("local_user", scheduled.target_key)).item
        assert item.title == "喝水" and item.reminder_synced_revision == item.reminder_revision == 1
    else:
        assert scheduled.target_type is ScheduledTargetType.USER_AGENT_TASK
        assert scheduled.target_payload["prompt"] == "提醒用户：该喝水啦。"


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["personal_task_update", "schedule"])
async def test_wrong_relative_time_cannot_write_or_claim_success(tool, reminder_runtime, runtime_paths_with_schema):
    tasks, scheduler = reminder_runtime
    result, _ = await _run_reminder(runtime_paths_with_schema, tool, minutes=15)
    assert [failure["error_code"] for failure in result.tool_failures] == ["ACTION_REQUEST_MISMATCH"]
    assert not result.succeeded and CONFIRMATION not in result.content
    assert result.delivery_status == "none"
    assert result.effects.applied == 0
    assert (await tasks.store.query("local_user", view="all")).total == 0
    assert all(row.trigger.trigger_type is not TriggerType.ONCE for row in await scheduler.repository.list_schedules())


@pytest.mark.asyncio
async def test_retime_existing_schedule_does_not_require_resending_prompt(reminder_runtime, runtime_paths_with_schema):
    _, scheduler = reminder_runtime
    actor = ScheduleActorContext(
        agent_id="chat_agent", user_id="local_user", session_id="session",
        workspace_path=str(runtime_paths_with_schema.base_dir.resolve()),
    )
    existing = await ScheduleManagementService(scheduler, actor).create_user_agent_task_schedule({
        "title": "喝水提醒", "trigger": {"trigger_type": "once", "config": {"run_at": int(time.time()) + 3600}},
        "target": {"prompt": "提醒用户：该喝水啦。"},
    })
    schedule_id = existing["schedule_id"]
    result, now = await _run_reminder(runtime_paths_with_schema, "schedule", schedule_id=schedule_id)
    saved = await scheduler.get_schedule(schedule_id)
    assert saved.trigger.config["run_at"] == now.timestamp() + 300
    assert saved.target_payload == existing["target_payload"]
    assert not result.tool_failures and result.effects.applied == 1
    assert result.succeeded and result.content == CONFIRMATION


@pytest.mark.asyncio
async def test_registered_personal_reminder_reaches_the_notification_feed(
    reminder_runtime, runtime_paths_with_schema, monkeypatch,
):
    tasks, scheduler = reminder_runtime
    trace = RuntimeTraceStore(db_path=str(runtime_paths_with_schema.runtime_trace_db_path))
    await trace.initialize()
    try:
        monkeypatch.setattr("magi.runtime_trace.provider.resolve_runtime_trace_store", lambda: trace)
        result, now = await _run_reminder(runtime_paths_with_schema, "personal_task_update")
        assert result.succeeded
        schedules = await scheduler.repository.list_schedules(enabled_only=True)
        (registration,) = [row for row in schedules if row.target_type is ScheduledTargetType.PERSONAL_TASK_REMINDER]
        notifications = get_notification_store()
        assert notifications.unread_count("local_user") == 0
        last = await trace.get_latest_notification_id()
        # Advance only the reminder handler's clock. The scheduler is paused in this test.
        monkeypatch.setattr("magi.bootstrap.personal_tasks.time", SimpleNamespace(time=lambda: now.timestamp() + 300))
        outcome = await scheduler.execute_schedule(registration.schedule_id)
        assert outcome.success and outcome.message == "personal_reminder_delivered"
        row, = notifications.list_by_kind(user_id="local_user", kind="personal_task_reminder")
        assert row.title == "喝水" and notifications.unread_count("local_user") == 1
        item = (await tasks.store.get("local_user", registration.target_key)).item
        assert item.reminder_delivered_revision == item.reminder_revision == 1
        feed = await trace.read_notification_feed(after_id=last)
        assert [event.user_id for event in feed.events if event.channel == "user_notification_added"] == ["local_user"]
    finally:
        await trace.shutdown()
