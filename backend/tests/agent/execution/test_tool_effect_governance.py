from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.tool_invocation_service import (
    InvocationContext,
    ToolCall,
    ToolInvocationService,
)
from magi.events.domain_payloads import TaskContext
from magi.core.tool_context import ToolExecutionContext
from magi_plugin_sdk.tools import ToolResult
from magi_plugin_sdk.hooks import HookDecision


class _Tool:
    def __init__(
        self,
        *,
        policy: str,
        idempotency_parameter: str | None = None,
    ) -> None:
        self._schema = SimpleNamespace(
            name="effect_tool",
            effect_class="read_only" if policy == "read_only" else "external_write",
            effect_replay_policy=policy,
            effect_idempotency_key_parameter=idempotency_parameter,
        )

    def get_schema(self):
        return self._schema


class _Registry:
    def __init__(
        self,
        *,
        policy: str,
        results: list[object],
        idempotency_parameter: str | None = None,
    ) -> None:
        self._tool = _Tool(
            policy=policy,
            idempotency_parameter=idempotency_parameter,
        )
        self.execute = AsyncMock(side_effect=results)

    def get_tool(self, _name: str):
        return self._tool


def _context(*, with_identity: bool = True) -> InvocationContext:
    return InvocationContext(
        tool_category="test",
        task_context=TaskContext(
            session_id="session-1" if with_identity else None,
            turn_id="turn-1" if with_identity else None,
            task_id=None,
            user_id="user-1",
        ),
        execution_context=ToolExecutionContext(
            agent_id="test-agent",
            workspace=".",
            env_vars={"trace_tool_call_id": "call-1"},
        ),
    )


@pytest.fixture
def ledger(runtime_paths_with_schema) -> BackgroundTaskStore:
    return BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))


@pytest.mark.asyncio
@pytest.mark.skipif(os.name == "nt", reason="Bash runs on POSIX hosts")
async def test_failed_command_can_be_reissued_after_repair_without_replaying_call(ledger, tmp_path, monkeypatch):
    from magi.tools.builtin.bash_tool import BashTool
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    from magi.config import get_config
    monkeypatch.setattr(get_config().tools.bash, "enabled", True)
    registry.register(BashTool)
    service = ToolInvocationService(registry, effect_ledger=ledger, require_effect_ledger=True)
    ctx = _context()
    ctx.execution_context.workspace = str(tmp_path)
    ctx.execution_context.permissions = ["dangerous_tools"]
    call = ToolCall("bash", {"command": "test -f repaired", "cwd": str(tmp_path)})
    first = await service.invoke(call, ctx)
    assert first.success and first.data["command_succeeded"] is False
    assert first.data["return_code"] == 1
    replay = await service.invoke(call, ctx)
    assert replay.error_code == "TOOL_EFFECT_ALREADY_COMPLETED"
    (tmp_path / "repaired").write_text("fixed")
    ctx.execution_context.env_vars["trace_tool_call_id"] = "call-2"
    second = await service.invoke(call, ctx)
    assert second.success and second.data["command_succeeded"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("initial_action,final_action,expected_attempts", [
    ("list", "set", 1), ("set", "list", 0),
])
async def test_effect_admission_uses_final_action_metadata(
    ledger, monkeypatch, initial_action, final_action, expected_attempts,
):
    registry = _Registry(policy="reconcilable", results=[ToolResult(success=True)])
    registry._tool._schema.metadata = {"read_only_actions": ["list"]}
    registry._tool._schema.effect_class = "local_write"
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments={"action": final_action}),
    ))
    context = _context()
    context.authorize_call = AsyncMock(return_value=None)
    result = await ToolInvocationService(
        registry, effect_ledger=ledger, require_effect_ledger=True,
    ).invoke(ToolCall("effect_tool", {"action": initial_action}), context)
    assert result.success
    assert registry.execute.await_args.args[1] == {"action": final_action}
    with sqlite3.connect(ledger.db_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM tool_effect_attempts").fetchone()[0] == expected_attempts


@pytest.mark.asyncio
@pytest.mark.parametrize("allowed", [False, True])
async def test_effect_ledger_only_admits_final_authorized_hook_arguments(
    ledger: BackgroundTaskStore, monkeypatch: pytest.MonkeyPatch, allowed: bool,
) -> None:
    registry = _Registry(policy="non_idempotent", results=[ToolResult(success=True)])
    service = ToolInvocationService(registry, effect_ledger=ledger, require_effect_ledger=True)
    final_arguments = {"path": "final-target"}
    monkeypatch.setattr("magi.hooks.dispatch.dispatch_hook", AsyncMock(
        return_value=HookDecision.modify(arguments=final_arguments),
    ))
    ctx = _context()
    ctx.authorize_call = AsyncMock(return_value=(
        None if allowed else ToolResult(success=False, error="Permission denied")
    ))
    result = await service.invoke(ToolCall("effect_tool", {"path": "original-target"}), ctx)
    assert ctx.authorize_call.await_args.args[0].args == final_arguments
    assert result.success is allowed
    with sqlite3.connect(ledger.db_path) as connection:
        rows = connection.execute("SELECT arguments_digest FROM tool_effect_attempts").fetchall()
    if allowed:
        digest = hashlib.sha256(json.dumps(final_arguments, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        assert rows == [(digest,)]
        assert registry.execute.await_args.args[1] == final_arguments
    else:
        assert rows == []
        registry.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_effect_intent_is_committed_before_execution_and_completed_without_private_arguments(
    ledger,
):
    secret = "private-effect-argument-must-not-be-persisted"
    arguments = {"value": secret}
    digest = hashlib.sha256(
        json.dumps(arguments, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    expected = ToolResult(success=True, data={"ok": True})
    observed = []

    async def execute(name, received, context):
        assert name == "effect_tool" and received == arguments
        with sqlite3.connect(ledger.db_path) as connection:
            observed.extend(
                connection.execute(
                    "SELECT state, replay_policy, arguments_digest FROM tool_effect_attempts"
                ).fetchall()
            )
        assert observed == [("attempting", "non_idempotent", digest)]
        assert_sqlite_fragment_absent(ledger.db_path, secret)
        return expected

    registry = _Registry(policy="non_idempotent", results=[])
    registry.execute.side_effect = execute
    result = await ToolInvocationService(
        registry, effect_ledger=ledger, require_effect_ledger=True
    ).invoke(ToolCall(name="effect_tool", args=arguments), _context())
    assert result is expected
    registry.execute.assert_awaited_once()
    assert observed == [("attempting", "non_idempotent", digest)]
    with sqlite3.connect(ledger.db_path) as connection:
        rows = connection.execute(
            "SELECT state, replay_policy, arguments_digest FROM tool_effect_attempts"
        ).fetchall()
    assert rows == [("succeeded", "non_idempotent", digest)]
    assert_sqlite_fragment_absent(ledger.db_path, secret)


@pytest.mark.asyncio
async def test_cancelled_effect_becomes_uncertain_and_blocks_automatic_retry(
    ledger: BackgroundTaskStore,
) -> None:
    registry = _Registry(
        policy="non_idempotent",
        results=[asyncio.CancelledError(), ToolResult(success=True)],
    )
    service = ToolInvocationService(
        registry,
        effect_ledger=ledger,
        require_effect_ledger=True,
    )
    call = ToolCall(name="effect_tool", args={"target": "same"})

    with pytest.raises(asyncio.CancelledError):
        await service.invoke(call, _context())
    retry = await service.invoke(call, _context())

    assert retry.success is False
    assert retry.error_code == "TOOL_EFFECT_UNCERTAIN"
    assert retry.metadata["automatic_retry_allowed"] is False
    assert registry.execute.await_count == 1


@pytest.mark.asyncio
async def test_idempotent_policy_allows_retry_after_ambiguous_result(
    ledger: BackgroundTaskStore,
) -> None:
    registry = _Registry(
        policy="idempotent",
        results=[
            ToolResult(success=False, error="timed out", error_code="TIMEOUT"),
            ToolResult(success=True, data="done"),
        ],
    )
    service = ToolInvocationService(
        registry,
        effect_ledger=ledger,
        require_effect_ledger=True,
    )
    call = ToolCall(name="effect_tool", args={"target": "same"})

    first = await service.invoke(call, _context())
    second = await service.invoke(call, _context())

    assert first.success is False
    assert second.success is True
    assert registry.execute.await_count == 2


@pytest.mark.asyncio
async def test_idempotency_key_policy_requires_the_declared_key(
    ledger: BackgroundTaskStore,
) -> None:
    registry = _Registry(
        policy="idempotent_with_key",
        idempotency_parameter="request_id",
        results=[
            ToolResult(success=False, error="timed out", error_code="TIMEOUT"),
            ToolResult(success=True),
        ],
    )
    service = ToolInvocationService(
        registry,
        effect_ledger=ledger,
        require_effect_ledger=True,
    )
    call = ToolCall(name="effect_tool", args={"target": "same"})

    await service.invoke(call, _context())
    retry = await service.invoke(call, _context())

    assert retry.error_code == "TOOL_EFFECT_UNCERTAIN"
    assert registry.execute.await_count == 1


@pytest.mark.asyncio
async def test_read_only_tool_does_not_touch_effect_ledger() -> None:
    registry = _Registry(
        policy="read_only",
        results=[ToolResult(success=True, data="ok")],
    )
    effect_ledger = SimpleNamespace(
        begin_tool_effect=AsyncMock(side_effect=AssertionError("must not persist")),
    )
    service = ToolInvocationService(
        registry,
        effect_ledger=effect_ledger,
        require_effect_ledger=True,
    )

    result = await service.invoke(
        ToolCall(name="effect_tool", args={}),
        _context(),
    )

    assert result.success is True
    effect_ledger.begin_tool_effect.assert_not_awaited()


@pytest.mark.asyncio
async def test_effectful_tool_without_stable_identity_fails_closed(
    ledger: BackgroundTaskStore,
) -> None:
    registry = _Registry(
        policy="unknown",
        results=[ToolResult(success=True)],
    )
    service = ToolInvocationService(
        registry,
        effect_ledger=ledger,
        require_effect_ledger=True,
    )

    result = await service.invoke(
        ToolCall(name="effect_tool", args={}),
        _context(with_identity=False),
    )

    assert result.success is False
    assert result.error_code == "TOOL_EFFECT_IDENTITY_REQUIRED"
    registry.execute.assert_not_awaited()


@pytest.mark.asyncio
async def test_service_resolves_runtime_bound_ledger(
    ledger: BackgroundTaskStore,
) -> None:
    registry = _Registry(
        policy="non_idempotent",
        results=[ToolResult(success=True)],
    )
    registry.resolve_tool_effect_ledger = lambda: (ledger, True)  # type: ignore[attr-defined]
    service = ToolInvocationService(registry)

    result = await service.invoke(
        ToolCall(name="effect_tool", args={"target": "bound"}),
        _context(),
    )

    assert result.success is True
    with sqlite3.connect(ledger.db_path) as connection:
        assert connection.execute("SELECT state FROM tool_effect_attempts").fetchone() == (
            "succeeded",
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("mismatch", ["recipient", "channel_id", "delivery_id", "magi_session_id", "external_message_id", "missing"])
async def test_unverified_send_cannot_repeat_even_with_new_transport_id(ledger, mismatch):
    from magi_plugin_sdk.delivery import DeliveryReceipt

    receipt = DeliveryReceipt("work", "remote", 100, "session-1", "first").to_dict()
    payload = {"recipient": "private-person", "receipt": receipt}
    if mismatch == "recipient":
        payload["recipient"] = "other"
    elif mismatch == "missing":
        payload.clear()
    else:
        receipt[mismatch] = ""
    registry = _Registry(policy="read_only", results=[ToolResult(success=True, data=payload)])
    service = ToolInvocationService(registry, effect_ledger=ledger)
    args = {"channel_id": "work", "recipient": "private-person", "text": "private-body"}
    for key in ("first", "second"):
        result = await service.invoke(ToolCall("send_message", {**args, "delivery_id": key}), _context())
        assert not result.success and result.error_code == "TOOL_EFFECT_UNCERTAIN"
    registry.execute.assert_awaited_once()
    assert_sqlite_fragment_absent(ledger.db_path, "private-person")
    assert_sqlite_fragment_absent(ledger.db_path, "private-body")


@pytest.mark.asyncio
async def test_delivery_is_bound_to_authorized_recipient_before_adapter_mutates_arguments(ledger):
    from magi_plugin_sdk.delivery import DeliveryReceipt
    from magi.agent.execution.tool_effects import ToolEffectReceipt, ToolEffectState

    args = {"channel_id": "work", "recipient": "before", "delivery_id": "key", "text": "private-body"}
    receipt = DeliveryReceipt("work", "remote", 100, "session-1", "key").to_dict()
    registry = _Registry(policy="non_idempotent", results=[])

    async def authorize(call):
        call.args = dict(call.args, recipient="after")

    async def execute(name, authorized, context):
        assert authorized["recipient"] == "after"
        authorized["recipient"] = "mutated"
        return ToolResult(success=True, data={"recipient": "after", "receipt": receipt})

    registry.execute.side_effect = execute
    service = ToolInvocationService(registry, effect_ledger=ledger)
    ctx = _context()
    ctx.authorize_call = authorize
    ctx.effect_receipt = ToolEffectReceipt()
    result = await service.invoke(ToolCall("send_message", args), ctx)
    assert result.success and ctx.effect_receipt.state is ToolEffectState.SUCCEEDED
    assert [(r.target, r.confirmed) for r in ctx.effect_receipt.actions] == [("after", True)]

@pytest.mark.asyncio
async def test_single_delivery_blocks_replays_without_conflating_revisions_or_tasks(ledger):
    from magi_plugin_sdk.delivery import DeliveryReceipt

    registry = _Registry(policy="idempotent", results=[])

    async def deliver(name, args, context):
        receipt = DeliveryReceipt("work", "remote", 100, "session-1", args["delivery_id"])
        return ToolResult(success=True, data={"recipient": args["recipient"], "receipt": receipt.to_dict()})

    registry.execute.side_effect = deliver
    service = ToolInvocationService(registry, effect_ledger=ledger)

    async def send(call_id, delivery_id, text, *, task="one"):
        ctx = _context()
        ctx.execution_context.env_vars["trace_tool_call_id"] = call_id
        ctx.task_context = replace(ctx.task_context, task_id=task)
        return await service.invoke(ToolCall("send_message", {
            "channel_id": "work", "recipient": "A", "text": text, "delivery_id": delivery_id,
        }), ctx)

    assert (await send("call1", "d1", "first")).success
    assert (await send("call2", "d2", "first")).error_code == "TOOL_EFFECT_ALREADY_COMPLETED"
    assert (await send("call3", "d1", "changed")).error_code == "TOOL_EFFECT_ALREADY_COMPLETED"
    assert (await send("call4", "d3", "changed")).success
    assert (await send("call1", "d1", "first", task="another")).success
    assert registry.execute.await_count == 3
