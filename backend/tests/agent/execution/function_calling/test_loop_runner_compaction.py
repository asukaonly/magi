from __future__ import annotations

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import (
    FunctionCallingStepOutcome,
    FunctionCallingStepState,
)
from magi.agent.execution.function_calling.types import ExecutionOutcome
from magi.agent.execution.model_capabilities import ModelCapabilityProfile
from magi.agent.execution.model_context_port import ModelContextRunClosedError
from magi.agent.turn_input import UserTurnInput
from magi.control.cancel import EventCancelToken
from magi.control.run_control import null_run_control
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT


@pytest.mark.asyncio
async def test_required_capability_fails_before_model_call_when_tools_are_unsupported() -> None:
    class _StepExecutor:
        async def execute_step(self, **kwargs: object) -> FunctionCallingStepOutcome:
            raise AssertionError("model call must not run")

    class _Host:
        step_executor = _StepExecutor()

        async def apply_run_inputs(self, state: object, inbox: object) -> None:
            return None

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("inspect the attachment"),
                messages=[{"role": "user", "content": "inspect the attachment"}],
                effective_system_prompt="system",
                tools=[],
            )

    runner = FunctionCallingLoopRunner(_Host())
    outcome = await runner.run(
        AgentRunRequest(
            turn=UserTurnInput(text="inspect the attachment"),
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=[],
            user_id="user-1",
            capability_resolution={"required_tools": ["photo_resolver"]},
            model_capabilities=ModelCapabilityProfile(supports_tool_calls=False),
        ),
        control=null_run_control(),
    )

    assert outcome.status == "failed"
    assert outcome.failure_reason == "tool_calls_unsupported"


@pytest.mark.asyncio
async def test_oversized_tool_schemas_fail_before_model_call() -> None:
    class _StepExecutor:
        async def execute_step(self, **kwargs: object) -> FunctionCallingStepOutcome:
            raise AssertionError("model call must not run")

    class _Host:
        step_executor = _StepExecutor()

        async def apply_run_inputs(self, state: object, inbox: object) -> None:
            return None

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("use the tool"),
                messages=[{"role": "user", "content": "use the tool"}],
                effective_system_prompt="system",
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "demo",
                            "description": "x" * 2_000,
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
                selected_tool_names=["demo"],
            )

    runner = FunctionCallingLoopRunner(_Host())
    outcome = await runner.run(
        AgentRunRequest(
            turn=UserTurnInput(text="use the tool"),
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=["demo"],
            user_id="user-1",
            model_capabilities=ModelCapabilityProfile(max_schema_tokens=20),
        ),
        control=null_run_control(),
    )

    assert outcome.status == "failed"
    assert outcome.failure_reason == "tool_schema_token_limit_exceeded"


@pytest.mark.asyncio
async def test_compacts_before_first_model_request() -> None:
    events: list[str] = []

    class _StepExecutor:
        async def execute_step(self, **kwargs: object) -> FunctionCallingStepOutcome:
            events.append("model_request")
            return FunctionCallingStepOutcome(status="completed", iteration=1, content="done")

    class _Host:
        step_executor = _StepExecutor()

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("hello"),
                messages=[{"role": "user", "content": "hello"}],
                effective_system_prompt="system",
                tools=[{"type": "function", "function": {"name": "demo"}}],
                selected_tool_names=["demo"],
            )

        async def apply_run_inputs(self, state: object, inbox: object) -> None:
            return None

        async def _prepare_context_for_model(
            self,
            state: FunctionCallingStepState,
            *,
            finalizing: bool = False,
        ) -> ExecutionOutcome | None:
            _ = (state, finalizing)
            events.append("compact")
            return None

    host = _Host()
    runner = FunctionCallingLoopRunner(host)
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="hello"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=["demo"],
        user_id="user-1",
    )

    outcome = await runner.run(run_input, control=null_run_control())

    assert outcome.status == "completed"
    assert events == ["compact", "model_request"]


@pytest.mark.asyncio
async def test_context_failure_stops_before_model_request() -> None:
    events: list[str] = []

    class _StepExecutor:
        async def execute_step(self, **kwargs: object) -> FunctionCallingStepOutcome:
            events.append("model_request")
            return FunctionCallingStepOutcome(status="completed", iteration=1, content="done")

    class _Host:
        step_executor = _StepExecutor()

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("hello"),
                messages=[{"role": "user", "content": "hello"}],
                effective_system_prompt="system",
                tools=[],
            )

        async def apply_run_inputs(self, state: object, inbox: object) -> None:
            return None

        async def _prepare_context_for_model(
            self,
            state: FunctionCallingStepState,
            *,
            finalizing: bool = False,
        ) -> ExecutionOutcome | None:
            _ = finalizing
            events.append("prepare")
            return ExecutionOutcome(
                status="failed",
                content="",
                failure_reason="context_window_exceeded",
                iterations=state.iteration,
            )

    runner = FunctionCallingLoopRunner(_Host())
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="hello"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
    )

    outcome = await runner.run(run_input, control=null_run_control())

    assert outcome.status == "failed"
    assert outcome.failure_reason == "context_window_exceeded"
    assert events == ["prepare"]


@pytest.mark.asyncio
async def test_cancelled_terminal_does_not_recommit_sealed_model_context(
    monkeypatch,
) -> None:
    class _ModelContextPort:
        async def commit(self, **kwargs: object) -> None:
            raise AssertionError("cancelled terminal must not recommit model context")

    class _Host:
        pass

    runner = FunctionCallingLoopRunner(_Host())
    state = FunctionCallingStepState(
        instructions=RunInstructions(""),
        messages=[{"role": "user", "content": "long task"}],
        effective_system_prompt="system",
        tools=[],
        run_id="run-1",
        model_context_port=_ModelContextPort(),  # type: ignore[arg-type]
    )
    outcome = ExecutionOutcome(
        status="cancelled",
        content="",
        failure_reason="user_cancel",
    )

    async def _record_terminal(
        _state: FunctionCallingStepState,
        terminal: ExecutionOutcome,
        *,
        released: int,
    ) -> ExecutionOutcome:
        return terminal

    monkeypatch.setattr(runner._journal, "record_terminal", _record_terminal)

    assert await runner._record_terminal_outcome(state, outcome) is outcome


@pytest.mark.asyncio
async def test_closed_model_context_becomes_cancelled_when_cancel_owner_won(
    monkeypatch,
) -> None:
    class _ClosedModelContextPort:
        async def commit(self, **kwargs: object) -> None:
            raise ModelContextRunClosedError("run already closed")

    class _Host:

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("long task"),
                messages=[{"role": "user", "content": "long task"}],
                effective_system_prompt="system",
                tools=[],
            )

    runner = FunctionCallingLoopRunner(_Host())
    control = null_run_control()
    cancel_token = EventCancelToken()
    cancel_token.cancel("user_cancel")
    control.cancel_token = cancel_token
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="long task"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
        run_id="run-1",
        model_context_port=_ClosedModelContextPort(),  # type: ignore[arg-type]
    )

    outcome = await runner.run(run_input, control=control)

    assert outcome.status == "cancelled"


@pytest.mark.asyncio
async def test_closed_model_context_still_fails_without_cancellation() -> None:
    class _ClosedModelContextPort:
        async def commit(self, **kwargs: object) -> None:
            raise ModelContextRunClosedError("run already closed")

    class _Host:

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("long task"),
                messages=[{"role": "user", "content": "long task"}],
                effective_system_prompt="system",
                tools=[],
            )

    runner = FunctionCallingLoopRunner(_Host())
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="long task"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
        run_id="run-1",
        model_context_port=_ClosedModelContextPort(),  # type: ignore[arg-type]
    )

    with pytest.raises(ModelContextRunClosedError):
        await runner.run(run_input, control=null_run_control())


@pytest.mark.asyncio
async def test_plan_reader_failure_blocks_completion() -> None:
    class _FailingPlanReader:
        def current(self):  # type: ignore[no-untyped-def]
            raise RuntimeError("plan store unavailable")

    class _StepExecutor:
        async def execute_step(self, **kwargs: object) -> FunctionCallingStepOutcome:
            return FunctionCallingStepOutcome(status="completed", iteration=1, content="done")

    class _Host:
        step_executor = _StepExecutor()

        def build_step_state(self, **kwargs: object) -> FunctionCallingStepState:
            return FunctionCallingStepState(
                instructions=RunInstructions("finish the task"),
                messages=[{"role": "user", "content": "finish the task"}],
                effective_system_prompt="system",
                tools=[],
            )

        async def apply_run_inputs(self, state: object, inbox: object) -> None:
            return None

        async def _prepare_context_for_model(
            self,
            state: FunctionCallingStepState,
            *,
            finalizing: bool = False,
        ) -> ExecutionOutcome | None:
            _ = (state, finalizing)
            return None

    outcome = await FunctionCallingLoopRunner(_Host()).run(
        AgentRunRequest(
            turn=UserTurnInput(text="finish the task"),
            system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=[],
            user_id="user-1",
            run_plan_reader=_FailingPlanReader(),
        ),
        control=null_run_control(),
    )

    assert outcome.status == "blocked"
    assert outcome.failure_reason == "plan_governance_unavailable"
    assert "task plan" in outcome.content and "done" not in outcome.content
    assert "canonical run plan" in outcome.error_text
