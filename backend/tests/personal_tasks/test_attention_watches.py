"""Explicit watch lifecycle, governed results, replay and in-flight cancellation."""

from _shared.capability_tools import dispatch_registered
from datetime import datetime
import json
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from magi.core.sqlite import sqlite_connection_async
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.memory.reflection_evidence import evidence_digest
from magi.personal_tasks.models import ItemPatch, TaskConflictError, TaskMutation, TaskNotFoundError
from magi.personal_tasks.watch_models import WatchFields, WatchMutation
from magi.personal_tasks.watch_service import AttentionWatchService, bind_attention_watch_service


@asynccontextmanager
async def guard():
    yield


@pytest.fixture
def watches(personal_service):
    events = [
        {
            "event_id": "e1",
            "content": "Version 2 is now released.",
            "source": "release-notes",
            "user_id": "local_user",
            "author_type": "user",
            "timestamp": time.time(),
        }
    ]
    evidence = SimpleNamespace(
        digest=evidence_digest,
        memory=SimpleNamespace(memory_operation_guard=guard, memory_operation_epoch=lambda: 1),
        watch_sources=AsyncMock(return_value={"release-notes": ""}),
        governance_revision=AsyncMock(return_value="r1"),
        watch_position=AsyncMock(return_value=0),
        watch_pending=AsyncMock(return_value=False),
        watch_changes=AsyncMock(return_value=([(1, events[0])], 1, False)),
        current=AsyncMock(
            side_effect=lambda user, ids: [
                e for e in events if e["event_id"] in ids and e["user_id"] == user
            ]
        ),
    )
    matched = {
        "matched": True,
        "summary": "Version 2 is available.",
        "next_step": "Read the release notes.",
        "citations": [{"event_id": "e1", "quote": "Version 2 is now released."}],
    }
    generate = AsyncMock(
        side_effect=lambda _prompt, review, _check: json.dumps({"condition_met": True, "supported": True} if review else matched)
    )
    service = AttentionWatchService(personal_service, evidence, generate, lambda prompt: True)
    bind_attention_watch_service(service)
    yield SimpleNamespace(
        service=service,
        tasks=personal_service,
        evidence=evidence,
        events=events,
        generate=generate,
        matched=matched,
    )
    bind_attention_watch_service(None)


def command(key="create", **fields):
    return WatchMutation(
        request_id=key,
        action="create",
        fields=WatchFields(
            title="Release",
            condition="Tell me when version 2 ships",
            sources=["release-notes"],
            **fields,
        ),
    )


async def create(watches, key="create", **fields):
    return (await watches.service.mutate("local_user", command(key, **fields))).watch


async def test_match_is_durable_once_and_has_recheckable_evidence(watches):
    h = watches
    watch = await create(h)
    await h.service.tick("local_user")
    result = await h.service.get("local_user", watch.id)
    assert result.status == "matched" and result.result.summary == h.matched["summary"]
    await h.service.tick("local_user")
    assert h.generate.await_count == 2
    with pytest.raises(TaskNotFoundError):
        await h.service.get("other-user", watch.id)
    h.events.clear()
    result = await h.service.get("local_user", watch.id)
    assert result.result is None and result.check_status == "invalidated"


async def test_mutations_replay_do_not_resurrect_after_delete_or_full_clear(watches):
    h = watches
    watch = await create(h)
    replay = await h.service.mutate("local_user", command())
    assert replay.replayed and replay.watch.id == watch.id
    with pytest.raises(TaskConflictError):
        await h.service.mutate("local_user", command(expires_at=time.time() + 3600))
    await h.service.mutate(
        "local_user",
        WatchMutation(
            request_id="delete", action="delete", watch_id=watch.id, expected_version=watch.version
        ),
    )
    assert (await h.service.mutate("local_user", command())).watch is None
    await create(h, "second")
    async with h.tasks.user_content_clear_boundary():
        assert await h.tasks.store.clear_user_content() == 1
    assert (await h.service.mutate("local_user", command("second"))).watch is None
    assert not (await h.service.page("local_user")).items


@pytest.mark.parametrize(
    "action", ["pause", "stop", "delete", "edit", "expire", "clear", "source_deleted", "correction"]
)
async def test_inflight_check_cannot_publish_after_its_scope_changes(watches, action):
    h = watches
    watch = await create(h)

    async def generate(_prompt, review, _check):
        if review:
            return '{"condition_met":true,"supported":true}'
        if action in {"pause", "stop", "delete"}:
            await h.service.mutate(
                "local_user",
                WatchMutation(
                    request_id="change",
                    action=action,
                    watch_id=watch.id,
                    expected_version=watch.version,
                ),
            )
        elif action == "edit":
            await h.service.mutate(
                "local_user",
                WatchMutation(
                    request_id="edit",
                    action="update",
                    watch_id=watch.id,
                    expected_version=watch.version,
                    fields=WatchFields(
                        title="Release", condition="Version 3 ships", sources=["release-notes"]
                    ),
                ),
            )
        elif action == "expire":
            async with sqlite_connection_async(h.tasks.store.db_path) as db:
                await db.execute(
                    "UPDATE attention_watches SET fields_json=json_set(fields_json,'$.expires_at',1)"
                )
                await db.commit()
        elif action == "clear":
            async with h.tasks.user_content_clear_boundary():
                await h.tasks.store.clear_user_content()
            h.evidence.memory.memory_operation_epoch = lambda: 2
        elif action == "source_deleted":
            h.events.clear()
        else:
            h.evidence.governance_revision.return_value = "r2"
        return json.dumps(h.matched)

    h.service.generate = AsyncMock(side_effect=generate)
    await h.service.tick("local_user")
    h.service.generate.assert_awaited_once()
    assert all(item.result is None for item in (await h.service.page("local_user")).items)


async def test_paused_and_closed_linked_items_never_use_a_model(watches):
    h = watches
    watch = await create(h)
    await h.service.mutate(
        "local_user",
        WatchMutation(request_id="pause", action="pause", watch_id=watch.id, expected_version=1),
    )
    item = (
        await h.tasks.mutate(
            "local_user",
            TaskMutation(
                request_id="item", action="create", fields=ItemPatch(title="Release review")
            ),
            actor="user",
        )
    ).item
    linked = await create(h, "linked", item_id=item.id)
    await h.tasks.mutate(
        "local_user",
        TaskMutation(
            request_id="close",
            action="update",
            item_id=item.id,
            expected_version=1,
            fields=ItemPatch(status="completed"),
        ),
        actor="user",
    )
    await h.service.tick("local_user")
    h.generate.assert_not_awaited()
    assert (await h.service.get("local_user", linked.id)).status == "stopped"


async def test_no_material_and_durable_daily_budget_bound_model_usage(watches):
    h = watches
    watch = await create(h)
    h.evidence.watch_changes.return_value = ([], 0, False)
    await h.service.tick("local_user")
    h.generate.assert_not_awaited()
    h.evidence.watch_changes.return_value = ([(1, h.events[0])], 1, False)
    h.generate.side_effect = lambda _prompt, _review, _check: '{"matched":false}'
    for _ in range(3):
        async with sqlite_connection_async(h.tasks.store.db_path) as db:
            await db.execute(
                "UPDATE attention_watches SET last_attempt_at=0 WHERE id=?", (watch.id,)
            )
            await db.commit()
        await h.service.tick("local_user")
    assert h.generate.await_count == 2


async def test_unknown_sources_false_quotes_and_review_rejection_never_match(watches):
    h = watches
    unknown = command()
    unknown.fields.sources = ["other-user-mail"]
    with pytest.raises(ValueError, match="authorized saved material"):
        await h.service.mutate("local_user", unknown)
    watch = await create(h)
    h.matched["citations"][0]["quote"] = "fabricated quote"
    await h.service.tick("local_user")
    assert (await h.service.get("local_user", watch.id)).check_status == "failed"
    assert (await h.service.get("local_user", watch.id)).result is None
    h.matched["citations"][0]["quote"] = h.events[0]["content"]
    h.generate.side_effect = lambda _prompt, review, _check: json.dumps(
        {"condition_met": True, "supported": False} if review else h.matched
    )
    async with sqlite_connection_async(h.tasks.store.db_path) as db:
        await db.execute("UPDATE attention_watches SET last_attempt_at=0")
        await db.commit()
    await h.service.tick("local_user")
    assert (await h.service.get("local_user", watch.id)).result is None


async def test_source_forgetting_scrubs_result_content(watches):
    from _shared.sqlite_privacy import assert_sqlite_fragment_absent

    h = watches
    watch = await create(h)
    await h.service.tick("local_user")
    await h.tasks.store.forget_watch_events(["e1"])
    assert (await h.service.get("local_user", watch.id)).result is None
    assert_sqlite_fragment_absent(h.tasks.store.db_path, h.matched["summary"])


@pytest.fixture
def watch_invocation(private_tools):
    from magi.core.tool_context import ToolExecutionContext
    from magi.personal_tasks.watch_tools import AttentionWatchQueryTool, AttentionWatchUpdateTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(AttentionWatchUpdateTool)
    registry.register(AttentionWatchQueryTool)
    context = ToolExecutionContext(
        agent_id="chat", capabilities=private_tools,
        env_vars={"user_id": "local_user", "session_id": "session", "turn_id": "turn"},
    )
    return registry, context


async def test_filtered_http_routes_and_current_user_tool_authorization(watches, watch_invocation):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from magi.api.routers.personal_tasks import personal_tasks_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    registry, context = watch_invocation
    name = "attention_watch_update"
    tool = registry.get_tool(name)
    params = command().model_dump(exclude_none=True)
    assert not (await dispatch_registered(registry, name, params, context)).success
    context.confirm_invocation(name, params, target=tool)
    assert not (await dispatch_registered(registry, name, params, context)).success
    assert (await dispatch_registered(registry, "attention_watch_query", {}, context)).success
    quoted = {**params, "authorization_quote": "watch the release notes for version 2."}
    assert not (await dispatch_registered(registry, name, quoted, context)).success
    context.confirm_invocation(name, params, target=tool)
    assert not (await dispatch_registered(registry, name, {**params, "request_id": "changed"}, context)).success
    assert not (await dispatch_registered(registry, name, params, context)).success
    assert not (await watches.service.page("local_user")).items
    context.confirm_invocation(name, params, target=tool)
    result = await dispatch_registered(registry, name, params, context)
    assert result.success, result
    assert not (await dispatch_registered(registry, name, params, context)).success
    identity = result.data["watch"]["id"]
    assert (await dispatch_registered(registry, "attention_watch_query", {"watch_id": identity}, context)).success
    app = FastAPI()
    app.include_router(
        _build_public_router(personal_tasks_router, _PUBLIC_ROUTE_METHODS["personal_tasks"]),
        prefix="/api/personal-tasks",
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        page = await client.get("/api/personal-tasks/watches")
        assert page.status_code == 200 and page.json()["items"][0]["id"] == identity
        assert (await client.get(f"/api/personal-tasks/watches/{identity}")).status_code == 200
        change = dict(request_id="pause", action="pause", watch_id=identity, expected_version=1)
        assert (await client.post("/api/personal-tasks/watch-mutations", json=change)).json()[
            "watch"
        ]["status"] == "paused"
        assert (
            await client.post(
                "/api/personal-tasks/watch-mutations", json={**change, "request_id": "conflict"}
            )
        ).status_code == 409
        assert (await client.get("/api/personal-tasks/watches/missing")).status_code == 404


@pytest.mark.parametrize("changed", ["user_id", "session_id", "turn_id"])
async def test_watch_confirmation_belongs_to_one_caller_and_turn(watches, watch_invocation, changed):
    registry, context = watch_invocation
    assert (await dispatch_registered(registry, "attention_watch_query", {}, context)).success
    name = "attention_watch_update"
    params = command().model_dump(exclude_none=True)
    context.confirm_invocation(name, params, target=registry.get_tool(name))
    context.env_vars[changed] = "different"
    assert not (await dispatch_registered(registry, name, params, context)).success
    assert not (await watches.service.page("local_user")).items


async def test_watch_change_after_connection_replacement_requires_a_fresh_list(watches, watch_invocation):
    registry, context = watch_invocation
    watches.evidence.watch_sources.return_value = {"release-notes": "source-a"}
    listed = await dispatch_registered(registry, "attention_watch_query", {}, context)
    assert listed.success and "source-a" not in str(listed.data)
    name = "attention_watch_update"
    params = command().model_dump(exclude_none=True)
    context.confirm_invocation(name, params, target=registry.get_tool(name))
    watches.evidence.watch_sources.return_value = {"release-notes": "source-b"}
    changed = await dispatch_registered(registry, name, params, context)
    assert not changed.success and "unchanged sources" in changed.error
    assert not (await dispatch_registered(registry, "attention_watch_query", {}, context)).success
    assert not (await watches.service.page("local_user")).items


@pytest.mark.parametrize("reason", ["withdrawn", "expired"])
async def test_notification_reconciliation_is_idempotent_and_retracts_invalid_results(
    watches, tmp_path, monkeypatch, reason
):
    from magi.bootstrap.attention_watches import AttentionWatchesModule
    from magi.notifications.store import NotificationStore

    monkeypatch.setattr(
        "magi.bootstrap.attention_watches._emit_notification_added_signal", AsyncMock()
    )
    module = AttentionWatchesModule(
        SimpleNamespace(agent_runtime=SimpleNamespace(task_agent_manager=None))
    )
    module._now_local = lambda: datetime(2026, 7, 1, 15)
    module._tasks = watches.tasks
    module._memory = watches.evidence.memory
    module._service = watches.service
    module._notifications = NotificationStore(tmp_path / "notifications.db")
    module._notifications.ensure_schema()
    await create(watches, expires_at=time.time() + 86400)
    await module._run(None)
    await module._run(None)
    notices = module._notifications.list_by_kind(user_id="local_user", kind="attention_watch")
    assert len(notices) == 1
    assert watches.matched["summary"] not in notices[0].body
    if reason == "withdrawn":
        watches.events.clear()
    else:
        module._now_local = lambda: datetime.fromtimestamp(time.time() + 2 * 86400)
    await module._run(None)
    assert not module._notifications.list_by_kind(user_id="local_user", kind="attention_watch")

@pytest.mark.parametrize("stage", [False, True])
@pytest.mark.parametrize("change", ["pause", "expiry", "evidence", "governance"])
async def test_queue_wait_cannot_outlive_a_watch_or_its_sources(watches, stage, change, monkeypatch):
    from magi.bootstrap import attention_watches as module

    h = watches
    watch = await create(h)
    dispatched = []

    async def chat(*, before_dispatch, **kwargs):
        review = kwargs["event_context"]["agent_id"].endswith("watch_review")
        if review == stage:
            if change == "pause":
                await h.service.mutate(
                    "local_user", WatchMutation(request_id="p", action="pause", watch_id=watch.id, expected_version=1)
                )
            elif change == "expiry":
                async with sqlite_connection_async(h.tasks.store.db_path) as db:
                    await db.execute("UPDATE attention_watches SET fields_json=json_set(fields_json,'$.expires_at',1)")
                    await db.commit()
            elif change == "governance":
                h.evidence.governance_revision.return_value = "changed"
            else:
                h.events.clear()
        await before_dispatch()
        dispatched.append(review)
        return json.dumps({"condition_met": True, "supported": True} if review else h.matched)

    model = ResolvedModel(object(), ModelContextProfile("test", "watch", 8192, 2048))
    monkeypatch.setattr(module, "get_scenario_llm_pool", lambda: SimpleNamespace(resolve=lambda _: model))
    monkeypatch.setattr(module, "LLMProviderBridge", lambda _: SimpleNamespace(chat=chat))
    h.service.generate = module.evaluate_watch_condition
    await h.service.tick("local_user")
    assert dispatched == ([False] if stage else [])
    assert all(item.result is None for item in (await h.service.page("local_user")).items)

@pytest.mark.parametrize("stage", ["before_scan", "generation", "review", "publish"])
async def test_a_lost_source_preserves_progress_and_prevents_publication(watches, stage):
    h = watches
    watch = await create(h)
    if stage == "before_scan":
        h.evidence.watch_sources.return_value = {}

    async def generate(_prompt, review, dispatch):
        if stage == ("review" if review else "generation"):
            h.evidence.watch_sources.return_value = {}
        await dispatch()
        if review and stage == "publish":
            h.evidence.watch_sources.return_value = {}
        return json.dumps({"condition_met": True, "supported": True} if review else h.matched)

    h.generate.side_effect = generate
    await h.service.tick("local_user")
    row = await h.tasks.store.watch_row("local_user", watch.id)
    assert row["check_status"] == "source_unavailable"
    assert row["last_checked_at"] is None and row["scan_after"] == 0
    assert row["result_json"] is None
    if stage == "before_scan":
        h.generate.assert_not_awaited()
        h.evidence.watch_changes.assert_not_awaited()


async def test_a_stale_check_cannot_regress_the_recovered_position(watches, monkeypatch):
    h = watches
    watch = await create(h)
    store = h.tasks.store
    original = await store.watch_row("local_user", watch.id)
    claim = await store.reserve_watch_check(original)
    assert claim
    monkeypatch.setattr("magi.personal_tasks.watch_store.time", SimpleNamespace(time=lambda: claim + 3600))
    recovered = await store.watch_row("local_user", watch.id)
    second = await store.reserve_watch_check(recovered)
    assert second and second != claim
    await store.finish_watch_check(
        dict(recovered, last_attempt_at=second), after=9, has_backlog=False,
        result=None, evidence={}, governance="now",
    )
    stale = dict(original, last_attempt_at=claim)
    await store.finish_watch_check(
        stale, after=2, has_backlog=True, result=json.dumps(h.matched), evidence={}, governance="old",
    )
    await store.interrupt_watch_check(stale, "failed")
    row = await store.watch_row("local_user", watch.id)
    assert (row["scan_after"], row["check_status"], row["result_json"]) == (9, "no_match", None)

@pytest.mark.parametrize("finish", ["deliver", "stop", "expire", "withdraw", "close"])
async def test_quiet_hours_hold_only_a_still_authorized_notice(watches, tmp_path, monkeypatch, finish):
    from magi.bootstrap.attention_watches import AttentionWatchesModule
    from magi.notifications.store import NotificationStore

    signal = AsyncMock()
    monkeypatch.setattr("magi.bootstrap.attention_watches._emit_notification_added_signal", signal)
    clock = SimpleNamespace(now=datetime(2027, 1, 1, 22))
    for module_name in ("watch_service", "watch_store"):
        monkeypatch.setattr(f"magi.personal_tasks.{module_name}.time", SimpleNamespace(time=lambda: clock.now.timestamp()))
    module = AttentionWatchesModule(SimpleNamespace(agent_runtime=SimpleNamespace(task_agent_manager=None)))
    module._now_local = lambda: clock.now
    module._tasks = watches.tasks
    module._memory = watches.evidence.memory
    module._service = watches.service
    module._notifications = NotificationStore(tmp_path / "notices.db")
    module._notifications.ensure_schema()
    notices = lambda: module._notifications.list_by_kind(user_id="local_user", kind="attention_watch")
    expires_at = clock.now.timestamp() + (120 if finish == "expire" else 86400)
    parent = (await watches.tasks.mutate(
        "local_user", TaskMutation(request_id="link", action="create", fields=ItemPatch(title="Review")), actor="user",
    )).item
    watch = await create(watches, expires_at=expires_at, item_id=parent.id)
    await module._run(None)
    assert (await watches.service.get("local_user", watch.id)).result
    assert notices() == []
    signal.assert_not_awaited()
    if finish == "stop":
        await watches.service.mutate("local_user", WatchMutation(
            request_id="stop", action="stop", watch_id=watch.id, expected_version=watch.version,
        ))
    elif finish == "close":
        await watches.tasks.mutate(
            "local_user",
            TaskMutation(request_id="done", action="update", item_id=parent.id,
                         expected_version=parent.version, fields=ItemPatch(status="completed")),
            actor="user",
        )
    elif finish == "withdraw":
        watches.events.clear()
    clock.now = datetime(2027, 1, 2, 7, 59)
    await module._run(None)
    assert notices() == []
    clock.now = datetime(2027, 1, 2, 8)
    await module._run(None)
    await module._run(None)
    assert len(notices()) == signal.await_count == int(finish == "deliver")
    assert watches.generate.await_count == 2


@pytest.mark.parametrize("preset,lookup", [("chat", False), ("child_default", True), ("scheduled", False)])
async def test_private_task_tools_share_the_authenticated_chat_grant(watches, preset, lookup):
    from magi.core.tool_context import ToolExecutionContext
    from magi.core.tool_scope import scoped_tools
    from magi.personal_tasks.tools import PersonalTaskQueryTool, PersonalTaskUpdateTool
    from magi.personal_tasks.watch_tools import AttentionWatchQueryTool, AttentionWatchUpdateTool

    context = ToolExecutionContext(
        agent_id="chat", execution_preset=preset, allow_memory_lookup=lookup,
        env_vars={"user_id": "local_user", "session_id": "session", "turn_id": "turn"},
    )
    cases = [
        (AttentionWatchQueryTool(), {}),
        (AttentionWatchUpdateTool(), command().model_dump()),
        (PersonalTaskQueryTool(), {}),
        (PersonalTaskUpdateTool(), {"action": "create", "request_id": "test", "fields": {"title": "Draft"}}),
    ]
    for tool, params in cases:
        assert not (await tool.execute(params, context)).success
    assert not scoped_tools(preset, [tool.schema.name for tool, _ in cases], memory=lookup)
    watches.evidence.watch_sources.assert_not_awaited()

@pytest.mark.parametrize("verdict", [
    {"condition_met": False, "supported": True},
    {"condition_met": True, "supported": "false"},
    {"supported": True},
])
async def test_review_must_establish_both_timing_and_support(watches, verdict):
    h = watches
    watch = await create(h)
    h.generate.side_effect = lambda _, review, check: json.dumps(verdict if review else h.matched)
    await h.service.tick("local_user")
    result = await h.service.get("local_user", watch.id)
    assert h.generate.await_count == 2
    assert result.check_status == "failed"
    assert result.result is result.last_checked_at is None


async def test_model_window_is_checked_for_both_calls_and_after_a_switch(monkeypatch):
    import magi.bootstrap.attention_watches as module

    def model(context):
        return ResolvedModel(object(), ModelContextProfile("test", "watch", context, 2048))

    selected = model(16384)
    monkeypatch.setattr(module, "get_scenario_llm_pool", lambda: SimpleNamespace(resolve=lambda _: selected))
    chat = AsyncMock()
    monkeypatch.setattr(module, "LLMProviderBridge", lambda _: SimpleNamespace(chat=chat))
    prompt = "A record of a result. " * 900
    assert module.fits_watch_input(prompt)
    selected = model(2048)
    assert not module.fits_watch_input(prompt)
    for review in (True, False):
        with pytest.raises(ValueError, match="model context window"):
            await module.evaluate_watch_condition(prompt, review, AsyncMock())
    chat.assert_not_awaited()

@pytest.mark.parametrize("page", [True, False])
async def test_watch_quotes_require_current_originals_for_the_whole_turn(watches, page):
    from magi.bootstrap.tool_capabilities import build_tool_capabilities
    from magi.core.tool_context import ToolExecutionContext
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use, requires_live_memory
    from magi.personal_tasks.watch_tools import AttentionWatchQueryTool

    h = watches
    watch = await create(h)
    await h.service.tick("local_user")
    params = {} if page else {"watch_id": watch.id}
    query = AttentionWatchQueryTool()
    context = ToolExecutionContext(
        agent_id="chat", capabilities=build_tool_capabilities(),
        env_vars={"user_id": "local_user", "session_id": "session", "turn_id": "turn"},
    )
    use = UseContext.capture(owner_id="local_user", sender_ref="local_user", persona_id=None,
                             purpose="chat", visibility_scope=OWNER_PRIVATE)
    with bind_use(use):
        assert not requires_live_memory()
        result = await query.execute(params, context)
        assert result.success and h.matched["summary"] in str(result.data)
        from magi.agent.execution.function_calling.types import ToolObservation
        from magi.chat.task_agent.tool_state_view import ChatToolStateView

        cache = ChatToolStateView()
        cache.record(ToolObservation(
            "local_user", "session", "turn", "attention_watch_query", True, 12,
            data={**result.data, "summary": h.matched["summary"]},
        ))
        assert h.matched["summary"] not in str(cache.recent_state(("local_user", "session")))
        assert requires_live_memory()
        await use.recheck()
        h.events.clear()
        with pytest.raises(RuntimeError, match="watch"):
            await use.recheck()
    assert not requires_live_memory()


@pytest.mark.parametrize("scope", ["absent", "other", "chat", "selected"])
async def test_watch_read_cannot_supply_indirect_memory_outside_this_turn(watches, scope):
    from contextlib import nullcontext

    from magi.bootstrap.tool_capabilities import build_tool_capabilities
    from magi.core.record_selection import RecordAccess, RecordSelection
    from magi.core.tool_context import ToolExecutionContext
    from magi.memory.use_context import OWNER_PRIVATE, UseContext, bind_use
    from magi.personal_tasks.watch_tools import AttentionWatchQueryTool

    h = watches
    watch = await create(h)
    await h.service.tick("local_user")
    context = ToolExecutionContext(
        agent_id="chat", capabilities=build_tool_capabilities(),
        env_vars={"user_id": "local_user", "session_id": "session", "turn_id": "turn"},
    )
    owner = "other" if scope == "other" else "local_user"
    records = RecordAccess.resolve(RecordSelection(include_chat=True), None) if scope == "selected" else None
    use = UseContext.capture(owner_id=owner, sender_ref=owner, persona_id=None, purpose="chat",
                             visibility_scope=OWNER_PRIVATE, chat_only=scope == "chat", records=records)
    with nullcontext() if scope == "absent" else bind_use(use):
        result = await AttentionWatchQueryTool().execute({"watch_id": watch.id}, context)
        assert not result.success and h.matched["summary"] not in str(result)

async def test_review_routes_and_agent_only_offer_actionable_or_confirmed_items(watches, private_tools):
    from fastapi import FastAPI
    from httpx import ASGITransport, AsyncClient
    from magi.api.routers.personal_tasks import personal_tasks_router
    from magi.api.routes import _PUBLIC_ROUTE_METHODS, _build_public_router
    from magi.core.tool_context import ToolExecutionContext
    from magi.memory.use_context import current_use
    from magi.personal_tasks.tools import PersonalTaskQueryTool

    h = watches

    async def item(name, owner="local_user", **options):
        result = await h.tasks.mutate(owner, TaskMutation(
            request_id=name, action="create", fields=ItemPatch(title=name, body_md="Private description", **options),
        ), actor="user")
        return result.item

    await item("Foreign task", owner="other")
    await item("Deferred", defer_until="2099-01-02")
    await item("Review later", status="inbox")
    await item("Waiting on draft", status="waiting")
    await item("Closed", status="completed")
    project = await item("Someday", kind="project", status="someday")
    await item("Paused child", parent_id=project.id)
    now = await item("Book a room")
    watch = await create(h, item_id=now.id)
    await h.service.tick("local_user")
    app = FastAPI()
    app.include_router(
        _build_public_router(personal_tasks_router, _PUBLIC_ROUTE_METHODS["personal_tasks"]),
        prefix="/api/personal-tasks",
    )
    context = ToolExecutionContext(agent_id="chat", capabilities=private_tools, env_vars={"user_id": "local_user"})
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/api/personal-tasks/review/summary")
        assert response.status_code == 200
        payload = response.json()
        assert [row["id"] for row in payload["my_turn"]] == [now.id]
        assert [row["title"] for row in payload["waiting"]] == ["Waiting on draft"]
        assert [row["id"] for row in payload["changes"]] == [watch.id]
        assert payload["changes"][0]["summary"] == h.matched["summary"]
        assert not payload["more"] and "Private description" not in response.text
        assert "quote" not in response.text
        tool = PersonalTaskQueryTool()
        result = await tool.execute({"view": "brief"}, context)
        assert result.success and result.data == payload
        invalid = await tool.execute({"view": "brief", "search": "Room"}, context)
        assert not invalid.success
        h.events.clear()
        assert not (await client.get("/api/personal-tasks/review/summary")).json()["changes"]
        with pytest.raises(RuntimeError, match="watch"):
            await current_use().recheck()


async def test_review_bounds_groups_and_excludes_closed_links_and_expired_notices(watches, private_tools):
    from magi.personal_tasks.tools import PersonalTaskQueryTool
    from magi.core.tool_context import ToolExecutionContext

    h = watches
    for index in range(4):
        result = await h.tasks.mutate("local_user", TaskMutation(
            request_id=str(index), action="create", fields=ItemPatch(title=f"Task {index}"),
        ), actor="user")
    task = result.item
    await create(h, key="linked", item_id=task.id)
    expired = await create(h, key="expired", expires_at=time.time() + 3600)
    await h.service.tick("local_user")
    context = ToolExecutionContext(agent_id="chat", capabilities=private_tools, env_vars={"user_id": "local_user"})
    tool = PersonalTaskQueryTool()
    before = await tool.execute({"view": "brief"}, context)
    assert before.success and len(before.data["my_turn"]) == 3 and before.data["more"] == ["next"]
    assert len(before.data["changes"]) == 2
    await h.tasks.mutate("local_user", TaskMutation(
        request_id="close", action="update", item_id=task.id, expected_version=task.version,
        fields=ItemPatch(status="completed"),
    ), actor="user")
    async with sqlite_connection_async(h.tasks.store.db_path) as db:
        await db.execute("UPDATE attention_watches SET fields_json=json_set(fields_json,'$.expires_at',1) WHERE id=?",
                         (expired.id,))
        await db.commit()
    after = await tool.execute({"view": "brief"}, context)
    assert after.success and not after.data["changes"] and not after.data["more"]
