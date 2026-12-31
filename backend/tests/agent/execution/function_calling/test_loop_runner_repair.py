from __future__ import annotations

from types import SimpleNamespace

import pytest

from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.completion_policy import CompletionPolicy
from magi.runtime_trace.run_events import AgentRunEventType
from magi.agent.execution.evidence import ToolExecutionEvidence
from magi.agent.execution.function_calling.loop_runner import FunctionCallingLoopRunner
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.execution.function_calling.step_models import (
    FunctionCallingStepOutcome,
    FunctionCallingStepState,
)
from magi.agent.execution.journal import AgentRunJournal
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT


def _verify_evidence(status: str) -> ToolExecutionEvidence:
    summary = {"pass": 0, "fail": 0, "skipped": 0, "timeout": 0}
    summary[status] = 1
    return ToolExecutionEvidence(
        tool_name="verify",
        success=True,
        effect_class="read_only",
        replay_policy="read_only",
        result={
            "summary": summary,
            "results": [
                {
                    "status": status,
                    "path": "src/a.py",
                    "verifier": "python",
                    "content_sha256": "a" * 64,
                }
            ],
        },
    )


@pytest.mark.asyncio
async def test_failed_validation_uses_auto_escalation_step() -> None:
    policy = ReasoningPolicy()
    state = FunctionCallingStepState(
        instructions=RunInstructions("finish the change"),
        messages=[],
        effective_system_prompt="system",
        tools=[],
        iteration=1,
        tool_evidence=[ToolExecutionEvidence(tool_name="file_write", success=True, effect_class="local_write", replay_policy="reconcilable"), _verify_evidence("fail")],
        reasoning_policy=policy,
        reasoning_state=ReasoningState.start(policy),
    )
    state.journal = AgentRunJournal(
        run_id="run-1",
        turn_id="turn-1",
        session_id="session-1",
        user_id="user-1",
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="finish the change"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
        reasoning_policy=policy,
    )

    bridge = SimpleNamespace(resolve_effective_reasoning_depth=lambda depth: depth)
    runner = FunctionCallingLoopRunner(SimpleNamespace(provider_bridge=bridge))
    outcome = await runner._evaluate_proposed_final(
        state=state,
        step_outcome=FunctionCallingStepOutcome(
            status="completed",
            iteration=1,
            content="done",
        ),
        run_input=run_input,
    )

    assert outcome is None
    assert state.reasoning_state.requested_depth.value == "high"
    assert AgentRunEventType.REASONING_DEPTH_CHANGED in {
        event.event_type for event in state.journal.events
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("validation_status", ["timeout", "pass"])
async def test_validation_timeout_alone_requires_repair_without_escalation(
    validation_status,
) -> None:
    policy = ReasoningPolicy()
    state = FunctionCallingStepState(
        instructions=RunInstructions("finish the change"),
        messages=[],
        effective_system_prompt="system",
        tools=[],
        iteration=1,
        tool_evidence=[ToolExecutionEvidence(
            tool_name="file_write", success=True, effect_class="local_write", replay_policy="reconcilable",
            result={"validation_targets": [{"path": "src/a.py", "content_sha256": "a" * 64}]},
        ), _verify_evidence(validation_status)],
        reasoning_policy=policy,
        reasoning_state=ReasoningState.start(policy),
    )
    state.journal = AgentRunJournal(
        run_id="run-1",
        turn_id="turn-1",
        session_id="session-1",
        user_id="user-1",
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="finish the change"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
        reasoning_policy=policy,
    )

    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state,
        step_outcome=FunctionCallingStepOutcome(
            status="completed",
            iteration=1,
            content="done",
        ),
        run_input=run_input,
    )

    if validation_status == "timeout":
        assert outcome is None
        assert state.repair_iterations == 1
    else:
        assert outcome is not None and outcome.status == "completed"
        assert state.repair_iterations == 0
    assert state.reasoning_state.requested_depth.value == "low"
    assert AgentRunEventType.REASONING_DEPTH_CHANGED not in {
        event.event_type for event in state.journal.events
    }


@pytest.mark.asyncio
async def test_repair_exhaustion_is_recorded_before_blocking() -> None:
    state = FunctionCallingStepState(
        instructions=RunInstructions("finish the change"),
        messages=[],
        effective_system_prompt="system",
        tools=[],
        iteration=2,
        repair_iterations=1,
        tool_evidence=[
            ToolExecutionEvidence(
                tool_name="file_write",
                success=True,
                effect_class="local_write",
                replay_policy="reconcilable",
            )
        ],
        reasoning_state=ReasoningState.start(ReasoningPolicy()),
    )
    state.journal = AgentRunJournal(
        run_id="run-1",
        turn_id="turn-1",
        session_id="session-1",
        user_id="user-1",
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="finish the change"),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[],
        user_id="user-1",
        completion_policy=CompletionPolicy(max_repair_iterations=1),
    )

    outcome = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state,
        step_outcome=FunctionCallingStepOutcome(
            status="completed",
            iteration=2,
            content="done",
        ),
        run_input=run_input,
    )

    assert outcome is not None
    assert outcome.status == "blocked"
    assert outcome.failure_reason == "validation_required"
    assert "done" not in outcome.content
    assert "required checks" in outcome.content
    assert [event.event_type for event in state.journal.events] == [
        AgentRunEventType.COMPLETION_REQUESTED,
        AgentRunEventType.COMPLETION_REJECTED,
        AgentRunEventType.REPAIR_EXHAUSTED,
    ]


@pytest.mark.asyncio
async def test_budget_finalization_reports_the_validation_gap_without_the_rejected_proposal() -> None:
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    state = FunctionCallingStepState(
        instructions=RunInstructions("finish the change"),
        messages=[], effective_system_prompt="system", tools=[],
        tool_evidence=[ToolExecutionEvidence(
            tool_name="file_write", success=True, effect_class="local_write", replay_policy="reconcilable"
        )],
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="finish the change"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[], user_id="user-1",
    )
    result = await FunctionCallingLoopRunner(object())._gate_fallback_outcome(
        state, run_input,
        ExecutionOutcome(status="completed", content="Saved the draft, but the checker is unavailable.", iterations=2),
    )
    assert result.status == "failed"
    assert result.failure_reason == "validation_required"
    assert "Saved" not in result.content
    assert "checker is unavailable" not in result.content
    assert "required checks" in result.content


@pytest.mark.asyncio
async def test_text_only_plan_can_complete_through_loop_without_tool_evidence() -> None:
    from magi.control.run_plan import apply_plan_mutation

    plan = apply_plan_mutation(
        None, session_id="s1", run_id="r1", plan_id=None, expected_version=0,
        required=True, status=None, item_mutations=[
            {"content": "Use the supplied facts", "proof": "user_input", "status": "completed"},
            {"content": "Write the explanation", "proof": "final_response", "status": "completed"},
        ],
    )
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="Explain these supplied facts."),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT, selected_tools=[], user_id="u1",
        run_plan_reader=SimpleNamespace(current=lambda: plan),
    )
    result = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=FunctionCallingStepState(instructions=RunInstructions("Explain these supplied facts."), messages=[], effective_system_prompt="system", tools=[]),
        step_outcome=FunctionCallingStepOutcome(status="completed", iteration=1, content="The explanation."),
        run_input=run_input,
    )
    assert result.status == "completed"
    assert result.content == "The explanation."


@pytest.mark.parametrize(
    "effect,code,held",
    [("read_only", None, False), ("read_only", "TOOL_EFFECT_UNCERTAIN", True),
     ("external_write", None, True), ("unknown", None, True)],
)
def test_evidence_controls_streaming_even_when_action_was_not_predicted(effect, code, held):
    state = FunctionCallingStepState(
        instructions=RunInstructions("How is it going?"), messages=[], effective_system_prompt="", tools=[],
    )
    assert not state.hold_answer
    state.tool_evidence.append(ToolExecutionEvidence("probe", not code, effect, "opaque", error_code=code))
    assert state.hold_answer is held


@pytest.mark.asyncio
@pytest.mark.parametrize("finalization", [False, True])
async def test_pending_job_cannot_publish_a_false_final_or_start_unfunded_repair(finalization: bool) -> None:
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    state = FunctionCallingStepState(
        instructions=RunInstructions("运行检查"),
        messages=[], effective_system_prompt="system", tools=[],
        tool_evidence=[ToolExecutionEvidence(
            tool_name="bash", success=True, effect_class="unknown", replay_policy="unknown",
            result={"job_id": "job-private", "shell_tool": "bash", "status": "running",
                    "background_requested": False, "risk_level": "mutating"},
        )],
    )
    state.journal = AgentRunJournal(run_id="r", turn_id="t", session_id="s", user_id="u")
    run_input = AgentRunRequest(
        turn=UserTurnInput(text="运行检查"), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
        selected_tools=[], user_id="u",
        completion_policy=CompletionPolicy(max_repair_iterations=1),
    )
    runner = FunctionCallingLoopRunner(object())
    claim = "检查完整通过！"
    if finalization:
        result = await runner._gate_fallback_outcome(
            state, run_input, ExecutionOutcome(status="completed", content=claim, iterations=2)
        )
        assert state.repair_iterations == 0 and not state.messages
    else:
        state.repair_iterations = 1
        result = await runner._evaluate_proposed_final(
            state=state, run_input=run_input,
            step_outcome=FunctionCallingStepOutcome(status="completed", iteration=2, content=claim),
        )
    assert result is not None and not result.succeeded
    assert result.failure_reason == "shell_job_pending"
    assert "命令" in result.content and "job-private" not in result.content and claim not in result.content
    events = [event.event_type for event in state.journal.events]
    assert AgentRunEventType.REPAIR_EXHAUSTED in events
    assert AgentRunEventType.REPAIR_STARTED not in events


def test_memory_answers_wait_for_the_final_release_check():
    state = FunctionCallingStepState(instructions=RunInstructions(""), messages=[], effective_system_prompt="", tools=[])
    state.tool_evidence.append(ToolExecutionEvidence("read_file", True, "read_only", "safe"))
    assert not state.hold_answer
    state.tool_evidence.append(ToolExecutionEvidence("memory_query", True, "read_only", "safe"))
    assert state.hold_answer

@pytest.mark.asyncio
@pytest.mark.parametrize("cap", [0, 1, 2, 3])
async def test_ungrounded_required_todo_reports_repair_exhaustion_once(cap: int) -> None:
    from magi.control.run_plan import apply_plan_mutation

    plan = apply_plan_mutation(
        None, session_id="s1", run_id="r1", plan_id=None, expected_version=0,
        required=True, status=None, item_mutations=[
            {"content": "Check the file", "proof": "file_read", "status": "completed", "evidence_refs": ["other-run"]},
        ],
    )
    request = AgentRunRequest(
        turn=UserTurnInput(text="Check the file."),
        system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT, selected_tools=[], user_id="u1",
        run_plan_reader=SimpleNamespace(current=lambda: plan),
        completion_policy=CompletionPolicy(max_repair_iterations=cap),
    )
    state = FunctionCallingStepState(
        instructions=RunInstructions("Check the file."),
        messages=[], effective_system_prompt="system", tools=[], repair_iterations=cap,
    )
    state.journal = AgentRunJournal(run_id="r1", turn_id="t1", session_id="s1", user_id="u1")
    result = await FunctionCallingLoopRunner(object())._evaluate_proposed_final(
        state=state, run_input=request,
        step_outcome=FunctionCallingStepOutcome(status="completed", iteration=cap + 1, content="DONE"),
    )
    assert result.status == "blocked" and result.failure_reason == "todo_evidence_missing"
    assert "DONE" not in result.content
    assert [e.event_type for e in state.journal.events] == [
        AgentRunEventType.COMPLETION_REQUESTED, AgentRunEventType.COMPLETION_REJECTED,
        AgentRunEventType.REPAIR_EXHAUSTED,
    ]
    rejection, exhausted = state.journal.events[1:]
    assert rejection.payload["reason_code"] == exhausted.payload["reason_code"] == "todo_evidence_missing"
    assert not rejection.payload["repairable"]
    assert exhausted.payload["repair_iterations"] == cap
