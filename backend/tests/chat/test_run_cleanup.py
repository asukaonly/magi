"""Cancelling a chat must affect only the owners that admitted the work."""
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from agent.test_chat_postprocess_service import (
    _create_admitted_user_turn,
    _plain_non_streamed_context_and_result,
    chat_store as chat_store,
)
from magi.agent.child_owner import ChildOwner
from magi.agent.lifecycle import AgentRuntimeModule
from magi.agent.runtime_tools import AgentTool
from magi.bootstrap.context import RuntimeBootstrapContext
from magi.chat.task_agent.factory import create_chat_agent_factory
from magi.config.models import AppConfig
from magi.control.run_plan import PlanStatus
from magi.control.session_store import ControlSessionStore
from magi.tools.registry import tool_registry


@pytest.mark.asyncio
@pytest.mark.parametrize("owner", ["plans", "children"])
async def test_foreground_stop_cannot_switch_owners_at_cancellation(
    chat_store, bound_chat_reader, monkeypatch, owner,
):
    plans, unrelated_plans = ControlSessionStore(), ControlSessionStore()
    children, unrelated_children = AgentTool(), AgentTool()
    module = AgentRuntimeModule(
        RuntimeBootstrapContext(), create_chat_agent_factory=create_chat_agent_factory,
        chat_read_service_factory=lambda: bound_chat_reader, build_timeline_handler=lambda *args, **kw: None,
        global_clear_pending=AsyncMock(return_value=False), verify_exchange=AsyncMock(return_value=True),
    )
    deps = SimpleNamespace(
        config=AppConfig(), llm_adapter=None, llm_pool=None, memory=None, unified_memory=None,
        hybrid_retrieval_service=None, skill_runner=None, runtime_trace_store=None, chat_store=chat_store,
        message_bus=None, agent_tool=children, run_plan_store=plans,
    )
    agent = module._build_chat_agent_factory(deps, SimpleNamespace(manager=SimpleNamespace(enabled=False)), None)("session-1")
    await _create_admitted_user_turn(chat_store, turn_id="turn-1")
    source, _ = _plain_non_streamed_context_and_result()
    context = await agent.build_context(await agent.merge_facts([source.latest_fact]))
    run_id = context.active_run.run_id
    assert run_id
    for store in plans, unrelated_plans:
        await store.mutate_run_plan(
            "session-1", run_id=run_id, plan_id=None, expected_version=0,
            required=True, item_mutations=[{"content": "Review", "proof": "final_response", "status": "in_progress"}],
        )
    monkeypatch.setattr(tool_registry, "get_tool", lambda _name: unrelated_children)
    monkeypatch.setattr("magi.control.provider.resolve_control_session_store", lambda: unrelated_plans)
    result = await agent.request_session_cancel(
        session_id="session-1", user_id="local_user", requested_by="user", anchor_turn_id="turn-1",
    )
    assert result and result["status"] == "cancelled"
    if owner == "plans":
        assert plans.current_run_plan("session-1", run_id=run_id).status is PlanStatus.CANCELLED
        assert unrelated_plans.current_run_plan("session-1", run_id=run_id).status is PlanStatus.ACTIVE
    else:
        key = ChildOwner("local_user", "session-1", run_id, context.active_run.revision)
        assert key in children.coordinator._cancelled_run_keys
        assert key not in unrelated_children.coordinator._cancelled_run_keys
