from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from agent.agent_run_helpers import StubToolNames

from magi.agent.budget_root import TaskBudgetRoot
from magi.agent.execution.failures import execution_failure_code
from magi.agent.execution.function_calling.llm import _prepare_llm_call
from magi.agent.execution.function_calling.orchestrator import (
    FunctionCallingOrchestrator,
)
from magi.agent.execution.function_calling.responses import build_final_response_messages
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.types import ExecutionOutcome
from magi.agent.execution.task_budget import (
    DEFAULT_TASK_MAX_LLM_CALLS,
    TaskBudgetExceeded,
    consume_task_llm_calls,
    current_task_budget,
    prepay_task_llm_calls,
    release_prepaid_task_llm_calls,
    reserve_task_llm_calls,
    task_execution_budget_scope,
)
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.llm.provider_bridge import ProviderResponse
from magi.llm.provider_bridge import ProviderUsage
from magi.llm.output_limit import OutputLimitReached


@pytest.mark.asyncio
async def test_parallel_reservations_do_not_oversell_llm_budget() -> None:
    async with task_execution_budget_scope(max_llm_calls=3) as budget:

        async def reserve_once() -> bool:
            try:
                await reserve_task_llm_calls()
            except TaskBudgetExceeded:
                return False
            return True

        outcomes = await asyncio.gather(*(reserve_once() for _ in range(5)))

    assert outcomes.count(True) == 3
    assert outcomes.count(False) == 2
    assert budget.llm_calls == 3


@pytest.mark.asyncio
async def test_nested_scope_reuses_parent_budget() -> None:
    async with task_execution_budget_scope(max_llm_calls=2) as parent:
        async with task_execution_budget_scope(max_llm_calls=99) as nested:
            assert nested is parent
            await reserve_task_llm_calls()

    assert parent.max_llm_calls == 2
    assert parent.llm_calls == 1
    assert current_task_budget() is None


@pytest.mark.asyncio
async def test_nested_scope_releases_only_its_own_prepaid_calls() -> None:
    async with task_execution_budget_scope(max_llm_calls=2) as budget:
        await prepay_task_llm_calls()

        async with task_execution_budget_scope():
            await prepay_task_llm_calls()
            assert budget.llm_calls == 2
            assert await release_prepaid_task_llm_calls() == 1

        assert budget.llm_calls == 1
        await consume_task_llm_calls()

    assert budget.llm_calls == 1


@pytest.mark.parametrize("requested", [0, -1, False, 3.2, "4"])
def test_explicit_step_limits_are_strictly_positive(requested):
    with pytest.raises(ValueError, match="iteration"):
        AgentRunRequest(
            turn=UserTurnInput(text="probe"), user_id="user", system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=[], max_iterations=requested,
        )


def test_the_run_request_has_no_independent_default_step_quota():
    request = AgentRunRequest(
        turn=UserTurnInput(text="probe"), user_id="user", system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
    )
    assert request.max_iterations is None
    assert DEFAULT_TASK_MAX_LLM_CALLS == 60


@pytest.mark.asyncio
@pytest.mark.parametrize("max_iterations", [1, 50])
async def test_orchestrator_root_budget_is_independent_from_local_iteration_limit(
    max_iterations: int,
) -> None:
    class _LoopRunner:
        async def run(self, request, *, control):  # type: ignore[no-untyped-def]
            _ = (request, control)
            budget = current_task_budget()
            assert budget is not None
            await reserve_task_llm_calls(2)
            return ExecutionOutcome(
                status="completed",
                delivery_status="completed",
                content=str(budget.max_llm_calls),
            )

    orchestrator = FunctionCallingOrchestrator(
        tool_registry=SimpleNamespace(),  # type: ignore[arg-type]
        llm_adapter=SimpleNamespace(model_name="fake"),  # type: ignore[arg-type]
    )
    orchestrator._loop_runner = _LoopRunner()  # type: ignore[assignment]
    outcome = await orchestrator.run(
        AgentRunRequest(
            turn=UserTurnInput(text="probe"),
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=[],
            user_id="u-budget",
            max_iterations=max_iterations,
        )
    )

    assert outcome.content == str(DEFAULT_TASK_MAX_LLM_CALLS)


@pytest.mark.asyncio
async def test_exhausting_one_concurrent_root_does_not_consume_another_roots_budget():
    second_ready, first_exhausted, second_finished = (
        asyncio.Event(),
        asyncio.Event(),
        asyncio.Event(),
    )

    async def first_root():
        async with task_execution_budget_scope(max_llm_calls=1) as budget:
            await second_ready.wait()
            await reserve_task_llm_calls()
            with pytest.raises(TaskBudgetExceeded):
                await reserve_task_llm_calls()
            first_exhausted.set()
            await second_finished.wait()
            assert budget.llm_calls == 1
            return budget

    async def second_root():
        async with task_execution_budget_scope(max_llm_calls=1) as budget:
            second_ready.set()
            await first_exhausted.wait()
            assert budget.llm_calls == 0
            await reserve_task_llm_calls()
            assert budget.llm_calls == 1
            second_finished.set()
            return budget

    tasks = [asyncio.create_task(first_root()), asyncio.create_task(second_root())]
    try:
        first, second = await asyncio.wait_for(asyncio.gather(*tasks), timeout=2)
        assert first is not second
        assert current_task_budget() is None
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


@pytest.mark.asyncio
@pytest.mark.parametrize(("parent", "code"), [("", "INVALID_PARAMETERS"), ("parent", "EXECUTION_ERROR")])
async def test_unconfigured_launch_does_not_consume_worker_budget(parent: str, code: str) -> None:
    from magi.agent.runtime_tools import AgentTool
    from magi.agent.execution.child_context import ChildLaunchContext

    tool = AgentTool()
    context = ChildLaunchContext(
        agent_id="chat:u-chat",
        workspace="/tmp",
        env_vars={"user_id": "u-chat", "session_id": "s-chat", "run_id": parent},
        permissions=["authenticated"],
    )

    async with task_execution_budget_scope(max_worker_launches=1) as budget:
        result = await tool.execute(
            parameters={
                "action": "launch",
                "preset": "read_only",
                "description": "inspect startup",
                "prompt": "This worker cannot start before configuration.",
                "run_in_background": True,
            },
            context=context,
        )
        await budget.reserve_worker_launches()

    assert result.success is False
    assert result.error_code == code
    assert budget.worker_launches == 1


@pytest.mark.asyncio
async def test_background_child_keeps_shared_budget_after_parent_scope_exits() -> None:
    continue_child = asyncio.Event()

    async def child() -> object | None:
        await continue_child.wait()
        budget = current_task_budget()
        await reserve_task_llm_calls()
        return budget

    async with task_execution_budget_scope(max_llm_calls=2) as parent:
        task = asyncio.create_task(child())

    continue_child.set()
    child_budget = await task

    assert child_budget is parent
    assert parent.llm_calls == 1
    assert current_task_budget() is None


@pytest.mark.asyncio
async def test_background_child_cannot_duplicate_parent_prepaid_call() -> None:
    async with task_execution_budget_scope(max_llm_calls=2) as budget:
        await prepay_task_llm_calls()

        child = asyncio.create_task(consume_task_llm_calls())
        await child
        await consume_task_llm_calls()

    assert budget.llm_calls == 2


@pytest.mark.asyncio
async def test_repeated_prepayment_reuses_the_same_parent_continuation() -> None:
    async with task_execution_budget_scope(max_llm_calls=2) as budget:
        await prepay_task_llm_calls()
        await prepay_task_llm_calls()
        await consume_task_llm_calls()

    assert budget.llm_calls == 1


@pytest.mark.asyncio
async def test_completed_branches_release_unused_final_call_headroom() -> None:
    async def finish_after_one_call() -> None:
        await prepay_task_llm_calls(2)
        await consume_task_llm_calls()
        assert await release_prepaid_task_llm_calls() == 1

    async with task_execution_budget_scope(max_llm_calls=30) as budget:
        await asyncio.gather(*(finish_after_one_call() for _ in range(8)))
        assert budget.llm_calls == 8
        for _ in range(22):
            await consume_task_llm_calls()

    assert budget.llm_calls == 30


@pytest.mark.asyncio
async def test_ambiguous_durable_refund_is_not_retried() -> None:
    class _AmbiguousReleaseStore:
        def __init__(self) -> None:
            self.llm_calls = 0
            self.release_calls = 0

        async def ensure_task_execution_budget(self, **_kwargs):  # type: ignore[no-untyped-def]
            return (2, self.llm_calls, 8, 0)

        async def reserve_task_execution_budget(self, **kwargs):  # type: ignore[no-untyped-def]
            self.llm_calls += int(kwargs["count"])
            return (True, 2, self.llm_calls, 8, 0)

        async def release_task_execution_budget(self, **kwargs):  # type: ignore[no-untyped-def]
            self.release_calls += 1
            self.llm_calls -= int(kwargs["count"])
            raise RuntimeError("connection closed after commit")

    store = _AmbiguousReleaseStore()
    async with task_execution_budget_scope(
        root=TaskBudgetRoot("chat", "turn-root"),
        store=store,
        max_llm_calls=2,
    ):
        await prepay_task_llm_calls()
        with pytest.raises(RuntimeError, match="after commit"):
            await release_prepaid_task_llm_calls()

    assert store.release_calls == 1
    assert store.llm_calls == 0


@pytest.mark.asyncio
async def test_common_llm_prepare_boundary_reserves_calls() -> None:
    class _FakeLlm:
        model_name = "fake-model"

    class _Owner:
        @staticmethod
        def _resolve_llm() -> _FakeLlm:
            return _FakeLlm()

    async with task_execution_budget_scope(max_llm_calls=1):
        await _prepare_llm_call(_Owner(), None)
        with pytest.raises(TaskBudgetExceeded, match="llm_calls") as error:
            await _prepare_llm_call(_Owner(), None)

    assert (
        execution_failure_code(error.value)
        == "TASK_BUDGET_EXCEEDED"
    )


@pytest.mark.asyncio
async def test_llm_resolution_failure_does_not_consume_budget() -> None:
    class _Owner:
        @staticmethod
        def _resolve_llm() -> None:
            raise ValueError("provider is not configured")

    async with task_execution_budget_scope(max_llm_calls=1) as budget:
        with pytest.raises(ValueError, match="provider is not configured"):
            await _prepare_llm_call(_Owner(), None)

    assert budget.llm_calls == 0


@pytest.mark.asyncio
async def test_last_budget_slot_forces_a_tool_turn_to_finalize() -> None:
    class _ToolRegistry(StubToolNames):
        @staticmethod
        def is_skill(name: str) -> bool:
            _ = name
            return False

        @staticmethod
        def get_tool_info(name: str) -> dict[str, object]:
            return {
                "name": name,
                "description": "Demo tool",
                "input_schema": {"type": "object", "properties": {}, "required": []},
            }

    adapter = SimpleNamespace(model_name="fake-model", provider_name="fake-provider")
    orchestrator = FunctionCallingOrchestrator(
        llm_adapter=adapter,  # type: ignore[arg-type]
        tool_registry=_ToolRegistry(),  # type: ignore[arg-type]
    )
    provider_calls: list[str] = []
    final_request: dict[str, object] = {}

    async def _with_tools(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        provider_calls.append("tools")
        return ProviderResponse(content="should not run")

    async def _without_tools(**kwargs):  # type: ignore[no-untyped-def]
        final_request.update(kwargs)
        provider_calls.append("final")
        return ProviderResponse(content='{"result_status":"success"}')

    orchestrator.provider_bridge.chat_with_tools = _with_tools  # type: ignore[method-assign]
    orchestrator.provider_bridge.chat_response = _without_tools  # type: ignore[method-assign]

    async with task_execution_budget_scope(max_llm_calls=1) as budget:
        result = await orchestrator.run(
            AgentRunRequest(
                turn=UserTurnInput(text="Use a tool if needed."),
                system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
                selected_tools=["demo"],
                user_id="budget-user",
                final_response_json_mode=True,
            )
        )

    assert result.content == '{"result_status":"success"}'
    assert provider_calls == ["final"]
    assert final_request["json_mode"] is True
    messages = final_request["messages"]
    assert isinstance(messages, list)
    assert "tools" not in final_request
    assert messages[-1:] == build_final_response_messages([])
    assert any(m.get("content") == "Use a tool if needed." for m in messages[:-1])
    assert budget.llm_calls == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retry_error", [
    OutputLimitReached(ProviderUsage(completion_tokens=4_096)),
    httpx.ReadError("stream disconnected"),
    RuntimeError("429 Too Many Requests"),
])
@pytest.mark.parametrize("max_calls", [2, 3])
async def test_generation_retry_preserves_finalization_budget(monkeypatch, retry_error, max_calls) -> None:
    from magi.agent.execution.function_calling import llm
    from magi.agent.execution.function_calling.step_models import FunctionCallingStepOutcome

    registry = SimpleNamespace(
        is_skill=lambda name: False,
        exported_tool_name=StubToolNames.exported_tool_name,
        get_tool_info=lambda name: {
            "name": name, "description": "Demo tool",
            "input_schema": {"type": "object", "properties": {}, "required": []},
        },
    )
    orchestrator = FunctionCallingOrchestrator(
        llm_adapter=SimpleNamespace(model_name="fake", provider_name="fake"),
        tool_registry=registry,
    )
    monkeypatch.setattr(llm.asyncio, "sleep", AsyncMock())
    resets = AsyncMock()
    monkeypatch.setattr(llm, "emit_stream_event", resets)
    monkeypatch.setattr("magi.agent.execution.function_calling.loop_runner.emit_stream_event", resets)
    with_tools = AsyncMock(side_effect=[
        retry_error,
        ProviderResponse(content="", tool_calls=[SimpleNamespace(id="call", name="demo", arguments={})]),
    ])
    without_tools = AsyncMock(return_value=ProviderResponse(content='{"result_status":"success"}'))
    orchestrator.provider_bridge.chat_with_tools = with_tools
    orchestrator.provider_bridge.chat_response = without_tools
    tool_batch = AsyncMock(return_value=FunctionCallingStepOutcome(status="continue", iteration=1))
    orchestrator.step_executor._tool_batch_executor.handle_tool_call_response = tool_batch

    async with task_execution_budget_scope(max_llm_calls=max_calls) as budget:
        outcome = await orchestrator.run(AgentRunRequest(
            turn=UserTurnInput(text="Use a tool if needed."),
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=["demo"], user_id="budget-user", final_response_json_mode=True,
        ))

    assert outcome.status == "completed"
    assert outcome.content == '{"result_status":"success"}'
    assert with_tools.await_count == max_calls - 1
    assert tool_batch.await_count == max_calls - 2
    without_tools.assert_awaited_once()
    assert budget.llm_calls == max_calls
    assert any(call.args[0].kind == "text_reset" for call in resets.await_args_list)


@pytest.mark.asyncio
async def test_task_agent_direct_and_planning_calls_share_budget(monkeypatch) -> None:
    from magi.agent.task_agents.common.llm_service import TaskAgentLLMService

    direct_service = TaskAgentLLMService(llm_adapter=None, logger_name="direct-test")
    planning_service = TaskAgentLLMService(llm_adapter=None, logger_name="planner-test")
    direct_service._llm = SimpleNamespace(model_name="fake-direct")
    planning_service._llm = SimpleNamespace(model_name="fake-planner")
    provider_calls: list[str] = []

    async def _direct_response(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        provider_calls.append("direct")
        return SimpleNamespace(content="direct response", metadata={})

    async def _planning_response(**kwargs):  # type: ignore[no-untyped-def]
        _ = kwargs
        provider_calls.append("planning")
        return SimpleNamespace(content="planning response", metadata={})

    monkeypatch.setattr(direct_service, "_call_provider_response", _direct_response)
    monkeypatch.setattr(planning_service, "_call_provider_response", _planning_response)

    async with task_execution_budget_scope(max_llm_calls=1):
        response = await direct_service.call(system_prompt="", messages=[])
        with pytest.raises(TaskBudgetExceeded, match="llm_calls"):
            await planning_service.call(system_prompt="", messages=[])

    assert response == "direct response"
    assert provider_calls == ["direct"]


@pytest.mark.asyncio
async def test_task_agent_stream_reserves_before_opening_provider(monkeypatch) -> None:
    from magi.agent.task_agents.common.llm_service import TaskAgentLLMService
    from magi.llm.streaming_events import LLMStreamEvent

    service = TaskAgentLLMService(llm_adapter=None, logger_name="stream-test")
    service._llm = SimpleNamespace(model_name="fake-stream")
    opened_streams = 0

    def _open_stream(**kwargs):  # type: ignore[no-untyped-def]
        nonlocal opened_streams
        _ = kwargs
        opened_streams += 1

        async def _events():
            yield LLMStreamEvent(kind="text_delta", text="ok")

        return _events()

    monkeypatch.setattr(service, "_open_provider_stream", _open_stream)

    async with task_execution_budget_scope(max_llm_calls=1):
        first = [event async for event in service.call_stream(system_prompt="", messages=[])]
        with pytest.raises(TaskBudgetExceeded, match="llm_calls"):
            async for _ in service.call_stream(system_prompt="", messages=[]):
                pass

    assert [event.text for event in first] == ["ok"]
    assert opened_streams == 1


@pytest.mark.asyncio
async def test_fork_skill_agent_run_reuses_outer_reservation() -> None:
    from magi.skills.schema import SkillContent, SkillFrontmatter
    from magi.skills.runner import SkillRunner

    class _Orchestrator:
        async def run(self, request):  # type: ignore[no-untyped-def]
            _ = request
            await consume_task_llm_calls()
            return SimpleNamespace(
                succeeded=True,
                content="translated",
                failure_reason=None,
            )
    skill = SkillContent(
        name="translate",
        frontmatter=SkillFrontmatter(
            name="translate",
            description="Translate text",
            context="fork",
        ),
        prompt_template="Translate the input.",
    )
    loader = type("Loader", (), {"load_skill": lambda _self, _name: skill})()
    runner = SkillRunner(
        loader=loader,  # type: ignore[arg-type]
        llm_adapter=object(),  # type: ignore[arg-type]
        orchestrator_factory=lambda **kwargs: _Orchestrator(),
        agent_run_request_factory=lambda **kwargs: SimpleNamespace(**kwargs),
    )

    async with task_execution_budget_scope(max_llm_calls=2) as budget:
        await prepay_task_llm_calls()
        result = await runner.execute("translate")
        assert budget.llm_calls == 1
        await consume_task_llm_calls()

    assert result.success is True
    assert result.content == "translated"
    assert budget.llm_calls == 2


@pytest.mark.asyncio
async def test_context_compactor_reserves_each_summary_chunk(monkeypatch) -> None:
    from magi.agent.execution import context_compactor as compactor_module
    from magi.agent.execution.context_compactor import ContextCompactor
    from magi.llm.model_context import ModelContextProfile

    class _Bridge:
        def __init__(self, adapter, before_dispatch=None) -> None:  # type: ignore[no-untyped-def]
            _ = adapter

        async def chat_response(self, **kwargs):  # type: ignore[no-untyped-def]
            _ = kwargs
            return ProviderResponse(content="summary")

    async def _two_chunk_summary(**kwargs):  # type: ignore[no-untyped-def]
        call_chunk = kwargs["call_chunk"]
        await call_chunk(SimpleNamespace(prompt="first", index=0, is_final=False))
        return await call_chunk(SimpleNamespace(prompt="second", index=1, is_final=True))

    monkeypatch.setattr(compactor_module, "LLMProviderBridge", _Bridge)
    monkeypatch.setattr(
        compactor_module,
        "generate_cumulative_summary",
        _two_chunk_summary,
    )
    compactor = ContextCompactor(context_window=4096)
    monkeypatch.setattr(
        compactor,
        "_resolve_summary_model",
        lambda: SimpleNamespace(
            adapter=object(),
            context=ModelContextProfile(
                provider_id="fake",
                model_id="fake",
                context_window=4096,
                max_output_tokens=512,
            ),
        ),
    )

    async with task_execution_budget_scope(max_llm_calls=1):
        with pytest.raises(TaskBudgetExceeded, match="llm_calls"):
            await compactor._call_summariser("summarize this")


@pytest.mark.asyncio
async def test_context_compactor_preserves_main_call_headroom(monkeypatch) -> None:
    from magi.agent.execution import context_compactor as compactor_module
    from magi.agent.execution.context_compactor import ContextCompactor
    from magi.llm.model_context import ModelContextProfile

    bridge_calls = 0

    class _Bridge:
        def __init__(self, adapter, before_dispatch=None) -> None:  # type: ignore[no-untyped-def]
            _ = adapter

        async def chat_response(self, **kwargs):  # type: ignore[no-untyped-def]
            nonlocal bridge_calls
            _ = kwargs
            bridge_calls += 1
            return ProviderResponse(content="summary")

    async def _one_chunk_summary(**kwargs):  # type: ignore[no-untyped-def]
        return await kwargs["call_chunk"](
            SimpleNamespace(prompt="summary chunk", index=0, is_final=True)
        )

    monkeypatch.setattr(compactor_module, "LLMProviderBridge", _Bridge)
    monkeypatch.setattr(
        compactor_module,
        "generate_cumulative_summary",
        _one_chunk_summary,
    )
    compactor = ContextCompactor(
        scenario_llm_pool=object(),
        context_window=4096,
    )
    monkeypatch.setattr(
        compactor,
        "_resolve_summary_model",
        lambda: SimpleNamespace(
            adapter=object(),
            context=ModelContextProfile(
                provider_id="fake",
                model_id="fake",
                context_window=4096,
                max_output_tokens=512,
            ),
        ),
    )
    messages = [
        {"role": "user", "content": "older question"},
        {"role": "assistant", "content": "older answer " * 600},
        {"role": "user", "content": "latest question"},
    ]

    class _MainCallOwner:
        @staticmethod
        def _resolve_llm() -> SimpleNamespace:
            return SimpleNamespace(model_name="fake-main")

    async with task_execution_budget_scope(max_llm_calls=1) as budget:
        result = await compactor.compact(messages, preserve_user_turns=True)
        assert bridge_calls == 0
        assert budget.llm_calls == 1
        await _prepare_llm_call(_MainCallOwner(), None)

    assert result.messages
    assert budget.llm_calls == 1


@pytest.mark.asyncio
async def test_registry_worker_launch_reuses_parent_continuation_reservation(
    monkeypatch,
    tmp_path,
) -> None:
    from magi.agent.runtime_tools import AgentTool
    from magi.agent.workers import worker_execution as worker_execution_module
    from magi.tools.registry import ToolRegistry
    from magi.agent.execution.child_context import ChildLaunchContext

    class _BudgetConsumingWorker:
        def __init__(self, **kwargs):  # type: ignore[no-untyped-def]
            _ = kwargs

        async def run(self, run_input):  # type: ignore[no-untyped-def]
            _ = run_input
            await reserve_task_llm_calls()
            return ExecutionOutcome(
                status="completed",
                delivery_status="completed",
                content=json.dumps(
                    {
                        "result_status": "success",
                        "summary": "worker completed",
                        "findings": [],
                        "evidence": [],
                        "records": [],
                        "gaps": [],
                        "next_steps": [],
                        "failure_reason": None,
                    }
                ),
                iterations=1,
            )

    class _WorkerToolRegistry:
        @staticmethod
        def list_tools() -> list[str]:
            return []

    monkeypatch.setattr(
        worker_execution_module,
        "FunctionCallingOrchestrator",
        _BudgetConsumingWorker,
    )
    execution_registry = ToolRegistry()
    execution_registry.register(AgentTool)
    tool = execution_registry.get_tool("agent")
    assert isinstance(tool, AgentTool)
    tool.configure(
        llm_adapter=SimpleNamespace(model_name="fake-worker"),
        tool_registry_instance=_WorkerToolRegistry(),  # type: ignore[arg-type]
    )
    context = ChildLaunchContext(
        agent_id="chat:u-budget",
        workspace=str(tmp_path),
        env_vars={"user_id": "u-budget", "session_id": "s-budget"},
        permissions=["authenticated"],
    )

    async with task_execution_budget_scope(
        max_llm_calls=3,
        max_worker_launches=1,
    ) as budget:
        await prepay_task_llm_calls(2)
        await consume_task_llm_calls()
        result = await asyncio.create_task(
            execution_registry.execute(
                "agent",
                {
                    "action": "launch",
                    "preset": "read_only",
                    "description": "consume worker budget",
                    "prompt": "Return a structured result.",
                    "run_in_background": False,
                },
                context,
            )
        )
        await consume_task_llm_calls()

    assert result.success is True
    assert budget.llm_calls == 3

@pytest.mark.asyncio
async def test_matching_trace_text_does_not_allow_switching_budget_owner():
    store = AsyncMock()
    store.ensure_task_execution_budget.return_value = (2, 0, 1, 0)
    async with task_execution_budget_scope(root=TaskBudgetRoot("chat", "same"), store=store):
        with pytest.raises(RuntimeError, match="two budget roots"):
            async with task_execution_budget_scope(root=TaskBudgetRoot("background", "same"), store=store):
                pytest.fail("Nested ownership changed")
    store.ensure_task_execution_budget.assert_awaited_once()
