"""Focused contract tests for bounded child agent runs."""

from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import pytest

from magi.agent.child_owner import ChildOwner
from magi.agent.background.contracts import BackgroundTask, BackgroundTaskStatus
from magi.agent.execution.reasoning import (
    ReasoningPolicy,
    ReasoningPreference,
    ReasoningState,
)
from magi.agent.runtime_tools.agent_tool import AgentTool
from magi.agent.execution.child_result import validate_child_result
from magi.agent.execution.child_preset import (
    ChildRunPreset,
    parse_child_preset,
    resolve_child_reasoning_policy,
    resolve_child_tools,
)
from magi.agent.workers.worker_manager import ChildRunCoordinator
from magi.agent.workers.worker_execution import _build_agent_run_request
from magi.agent.workers.worker_prompting import WorkerPromptLayers
from magi.agent.workers.worker_state import WorkerRunState
from magi.config.models import ThinkingDepth
from magi.config.constants import SYSTEM_PROMPT_CACHE_BOUNDARY
from magi.agent.execution.child_context import ChildLaunchContext


class _Tool:
    def __init__(self, name: str, effect_class: str) -> None:
        self._schema = SimpleNamespace(
            name=name,
            effect_class=effect_class,
            effect_replay_policy=(
                "read_only" if effect_class == "read_only" else "reconcilable"
            ),
            dangerous=effect_class == "destructive",
            requires_auth=False,
            metadata={},
        )

    def get_schema(self):
        return self._schema


class _Registry:
    def __init__(self) -> None:
        self._tools = {
            "file_read": _Tool("file_read", "read_only"),
            "file_write": _Tool("file_write", "local_write"),
            "publish": _Tool("publish", "external_write"),
            "delete": _Tool("delete", "destructive"),
            "unclassified": _Tool("unclassified", "unknown"),
            "agent": _Tool("agent", "external_write"),
            "todo_write": _Tool("todo_write", "local_write"),
        }

    def list_tools(self) -> list[str]:
        return list(self._tools)

    def get_tool(self, name: str):
        return self._tools.get(name)


def _state(
    *,
    status: str = "running",
) -> WorkerRunState:
    now = time.time()
    return WorkerRunState(
        worker_id="worker-1",
        child_run_id="child-1",
        preset=ChildRunPreset.READ_ONLY,
        description="inspect runtime",
        prompt="Inspect the runtime",
        parent_task_agent_type="chat",
        parent_task_agent_id="user-1",
        target_task_agent_type="chat",
        target_task_agent_id="user-1",
        owner=ChildOwner("user-1", "session-1", "run-parent", 0),
        turn_id="turn-1",
        created_at=now,
        status=status,
        updated_at=now,
    )


def _context(*, run_id: str = "run-parent", session_id: str = "session-1", revision: str = "0"):
    return ChildLaunchContext(
        agent_id="chat:user-1",
        workspace="/workspace",
        env_vars={"user_id": "user-1", "run_id": run_id, "session_id": session_id, "run_revision": revision},
    )


def test_public_presets_are_exact_and_do_not_accept_retired_aliases() -> None:
    assert parse_child_preset("read_only") is ChildRunPreset.READ_ONLY
    assert parse_child_preset("workspace_write") is ChildRunPreset.WORKSPACE_WRITE
    assert parse_child_preset("CodeExplore") is None
    assert parse_child_preset("general-purpose") is None

    names = {parameter.name for parameter in AgentTool().schema.parameters}
    assert "preset" in names
    assert "subagent_type" not in names


def test_child_tool_scope_is_derived_from_effect_metadata() -> None:
    registry = _Registry()

    assert resolve_child_tools(registry, ChildRunPreset.READ_ONLY) == ["file_read"]
    assert resolve_child_tools(registry, ChildRunPreset.REVIEW) == ["file_read"]
    assert resolve_child_tools(registry, ChildRunPreset.WORKSPACE_WRITE) == [
        "file_read",
        "file_write",
    ]


def test_child_reasoning_is_bounded_by_parent_and_remaining_escalations() -> None:
    fast_parent = ReasoningPolicy.from_preference(ReasoningPreference.FAST)
    fast_child = resolve_child_reasoning_policy(
        preset=ChildRunPreset.REVIEW,
        parent_policy=fast_parent,
        parent_state=ReasoningState.start(fast_parent),
    )
    assert fast_child.initial_depth is ThinkingDepth.LOW
    assert fast_child.maximum_depth is ThinkingDepth.LOW

    parent = ReasoningPolicy.from_preference(ReasoningPreference.AUTO)
    state = ReasoningState.start(parent)
    assert state.escalate(parent, reason="validation_failed", resolve=lambda depth: depth)
    child = resolve_child_reasoning_policy(
        preset=ChildRunPreset.REVIEW,
        parent_policy=parent,
        parent_state=state,
    )
    assert child.initial_depth is ThinkingDepth.MEDIUM
    assert child.maximum_depth is ThinkingDepth.HIGH
    assert child.max_escalations == 1
    review = ReasoningState.start(child)
    assert not review.escalate(child, reason="validation_failed", resolve=lambda _: ThinkingDepth.NONE)
    assert review.escalation_count == 0
    assert review.escalate(child, reason="validation_failed", resolve=lambda depth: depth)
    assert review.effective_depth is ThinkingDepth.HIGH and review.escalation_count == 1


def test_child_prompt_separates_stable_rules_from_dynamic_assignment() -> None:
    coordinator = ChildRunCoordinator()

    layers = coordinator._build_worker_prompt_layers(
        worker_id="worker-1",
        preset="read_only",
        description="inspect runtime",
        selected_tools=["file_read", "current_time"],
    )

    assert "worker-1" not in layers.system_prompt
    assert "inspect runtime" not in layers.system_prompt
    assert "file_read, current_time" not in layers.system_prompt
    assert layers.system_prompt.endswith(SYSTEM_PROMPT_CACHE_BOUNDARY)
    assert "worker-1" in layers.working_context
    assert "inspect runtime" in layers.working_context
    assert "file_read, current_time" in layers.working_context


def test_foreground_child_request_materializes_all_prompt_lifecycles() -> None:
    state = _state()
    async def check():
        raise PermissionError("Withdrawn")

    state.before_dispatch = check
    state.allow_memory_lookup = False
    state.parent_context_summary = "parent snapshot"
    request = _build_agent_run_request(
        state,
        prompt_layers=WorkerPromptLayers(
            system_prompt=f"stable child rules\n{SYSTEM_PROMPT_CACHE_BOUNDARY}",
            working_context="child assignment",
        ),
        selected_tools=["file_read"],
        max_iterations=5,
        execution_workspace="/workspace",
    )

    assert request.system_prompt.endswith(SYSTEM_PROMPT_CACHE_BOUNDARY)
    assert "* Working Directory: /workspace" in request.runtime_world_state
    assert "worker-1" in request.runtime_world_state
    assert request.working_context == "child assignment"
    assert request.ephemeral_context == "parent snapshot"
    assert request.before_dispatch is check and not request.allow_memory_lookup


@pytest.mark.asyncio
async def test_targeted_cancel_requires_parent_ownership_and_lineage() -> None:
    coordinator = ChildRunCoordinator()
    running = _state()
    running.task = asyncio.create_task(asyncio.sleep(60))
    coordinator._runs[running.worker_id] = running

    request = {"action": "cancel", "worker_id": running.worker_id}
    wrong_parent = await coordinator.execute(
        request,
        _context(run_id="other-run"),
    )
    assert not wrong_parent.success
    for action in ("status", "await", "cancel"):
        for revision in ("1", "", "-1", "1.0", "０"):
            denied = await coordinator.execute(
                {**request, "action": action}, _context(revision=revision),
            )
            assert not denied.success
            assert denied.error_code == "TOOL_NOT_FOUND"
    assert running.status == "running"

    cancelled = await coordinator.execute(request, _context())
    assert cancelled.success
    assert running.status == "cancelled"
    assert cancelled.data["evidence"]["evidence_id"] == "child:child-1"

    repeated = await coordinator.execute(request, _context())
    assert repeated.success
    assert repeated.data["status"] == "cancelled"


@pytest.mark.asyncio
async def test_background_child_launch_transfers_to_durable_runtime() -> None:
    class _BackgroundManager:
        def __init__(self) -> None:
            self.spec = None

        async def enqueue_group(self, specs, *, parallel, cancel_token):
            self.spec, = specs
            task = BackgroundTask.new(self.spec)
            task.status = BackgroundTaskStatus.PENDING
            return [task]

    manager = _BackgroundManager()
    coordinator = ChildRunCoordinator()
    coordinator._background_task_manager = manager
    coordinator._tool_registry = _Registry()
    policy = ReasoningPolicy.from_preference(ReasoningPreference.AUTO)
    context = ChildLaunchContext(
        agent_id="chat:user-1",
        workspace="/workspace",
        env_vars={
            "user_id": "user-1",
            "session_id": "session-1",
            "turn_id": "turn-1",
            "run_id": "run-parent",
            "run_revision": "2",
        },
        parent_policy=policy, parent_state=ReasoningState.start(policy),
    )

    result = await coordinator.execute(
        {
            "preset": "read_only",
            "description": "inspect runtime",
            "prompt": "Inspect the runtime",
            "run_in_background": True,
        },
        context,
    )

    assert result.success
    assert result.data["ownership"] == "background"
    assert result.data["parent_run_id"] == "run-parent"
    assert manager.spec.execution_preset == "child_read_only"
    assert manager.spec.parent_run_id == "run-parent"
    assert manager.spec.selected_tools == ["file_read"]
    assert manager.spec.final_response_json_mode is True
    assert "inspect runtime" not in manager.spec.system_prompt
    assert "inspect runtime" in manager.spec.working_context
    assert manager.spec.ephemeral_context is None


@pytest.mark.parametrize(
    "case,error",
    [
        ("success", None),
        ("partial", None),
        ("no-artifacts", "require artifacts and verification"),
        ("no-verification", "require artifacts and verification"),
        ("failed-verification", "require passing verification"),
        ("mixed-verification", "require passing verification"),
        ("partial-no-gaps", "require gaps and next_steps"),
        ("partial-no-next-steps", "require gaps and next_steps"),
    ],
)
def test_workspace_write_results_require_artifacts_verified_success_and_partial_followup(
    case, error
):
    partial = case.startswith("partial")
    base = {
        "result_status": "partial" if partial else "success",
        "summary": "Updated the runtime",
        "findings": [],
        "evidence": [],
        "records": [],
        "gaps": ["Packaging remains"] if partial else [],
        "next_steps": ["Run package validation"] if partial else [],
        "artifacts": [{"path": "src/runtime.py", "operation": "modified"}],
        "verification": [
            {"command": "pytest tests/runtime", "status": "passed", "detail": "12 passed"}
        ],
    }
    if case == "no-artifacts":
        base["artifacts"] = []
    if case == "no-verification":
        base["verification"] = []
    if case == "failed-verification":
        base["verification"][0]["status"] = "failed"
    if case == "mixed-verification":
        base["verification"].append(
            {"command": "package-check", "status": "failed", "detail": "Missing file"}
        )
    if case == "partial-no-gaps":
        base["gaps"] = []
    if case == "partial-no-next-steps":
        base["next_steps"] = []
    if error:
        with pytest.raises(ValueError, match=error):
            validate_child_result(ChildRunPreset.WORKSPACE_WRITE, json.dumps(base))
    else:
        result = validate_child_result(
            ChildRunPreset.WORKSPACE_WRITE, json.dumps(base)
        )
        assert result.result_status == base["result_status"]
        assert result.artifacts[0].path == "src/runtime.py"
        assert [v.status for v in result.verification] == ["passed"]
        assert result.gaps == tuple(base["gaps"])
        assert result.next_steps == tuple(base["next_steps"])


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "expected"), [
    ("partial", "partial"), ("success", "completed"), ("failed", "failed"),
])
async def test_foreground_child_delivery(status, expected):
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    run = _state()
    coordinator = ChildRunCoordinator()
    outcome = ExecutionOutcome(
        status="completed", delivery_status="completed", content=json.dumps({
            "result_status": status, "summary": "Part one", "records": [{"id": 1}],
            "findings": [], "evidence": [], "gaps": ["gap"], "next_steps": ["finish"],
            "failure_reason": "NO_SOURCE" if status == "failed" else None,
        }),
    )
    await coordinator._handle_worker_outcome(run, outcome)
    delivered = coordinator._build_run_result(run)
    assert delivered.success == (expected == "completed")
    assert delivered.data["status"] == expected
    assert delivered.data["result"]["records"] == [{"id": 1}]


@pytest.mark.asyncio
@pytest.mark.parametrize("params", [
    {"workers": []},
    {"workers": [{"prompt": "Check", "description": "Check", "retry_count": 1}]},
    {"workers": [{"prompt": "Check", "description": "Check", "run_in_background": True}]},
    {"workers": [{"prompt": "Check", "description": "Check", "max_iterations": False}]},
    {"workers": [{"prompt": "Check", "description": "Check", "preset": "retired"}]},
    {"action": "status", "worker_ids": ["one", " "]},
    {"action": "cancel", "worker_id": "a", "worker_ids": ["b"]},
    {"action": "await", "worker_ids": ["a"], "timeout_seconds": True},
    {"action": "await", "worker_ids": ["a"], "timeout_seconds": 301},
])
async def test_worker_validation_and_execution_reject_the_same_invalid_inputs(params):
    tool = AgentTool()
    valid, error = await tool.validate_parameters(params)
    result = await tool.execute(params, _context())
    assert valid is False and result.error == error
    assert result.error_code == "INVALID_PARAMETERS"
    assert not tool.coordinator._runs and not tool.coordinator._pending_runs


def test_group_defaults_do_not_override_explicit_child_options():
    from magi.agent.workers.worker_launch_options import parse_worker_request

    request = parse_worker_request({
        "preset": "read_only", "max_iterations": 7, "inherit_context": True, "parallel": False,
        "workers": [
            {"description": "Inspect", "prompt": "First"},
            {"description": "Review", "prompt": "Second", "max_iterations": 2,
             "preset": "review", "inherit_context": False},
        ],
    })
    assert [(item.max_iterations, item.preset, item.inherit_context) for item in request.assignments()] == [
        (7, ChildRunPreset.READ_ONLY, True), (2, ChildRunPreset.REVIEW, False),
    ]

@pytest.mark.asyncio
async def test_foreground_success_is_partial_when_the_loop_exhausts_its_budget():
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    run = _state()
    coordinator = ChildRunCoordinator()
    outcome = ExecutionOutcome(
        status="completed", delivery_status="partial", stop_reason="task_budget",
        content=json.dumps({
            "result_status": "success", "summary": "Part one", "records": [{"id": 1}],
            "findings": [], "evidence": [], "gaps": [], "next_steps": [],
        }),
    )
    await coordinator._handle_worker_outcome(run, outcome)
    delivered = coordinator._build_run_result(run)
    assert not delivered.success
    assert delivered.data["status"] == delivered.data["result"]["result_status"] == "partial"
    assert delivered.data["result"]["records"] == [{"id": 1}]

@pytest.mark.asyncio
@pytest.mark.parametrize("reported", ["failed", "partial"])
async def test_foreground_missing_delivery_keeps_only_the_gap(reported):
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    run = _state()
    coordinator = ChildRunCoordinator()
    outcome = ExecutionOutcome(status="completed", delivery_status="none", content=json.dumps({
        "result_status": reported, "summary": "Unconfirmed answer", "records": [{"id": 1}],
        "findings": [{"title": "Claim", "detail": "Unconfirmed"}],
        "evidence": [{"path": "a", "detail": "Unconfirmed"}],
        "gaps": ["No file selected"], "next_steps": ["Ask which file"],
        "failure_reason": "NO_SOURCE" if reported == "failed" else None,
    }))
    await coordinator._handle_worker_outcome(run, outcome)
    delivered = coordinator._build_run_result(run)
    assert not delivered.success and delivered.data["status"] == "failed"
    result = delivered.data["result"]
    assert result["delivery_status"] == "none" and result["result_status"] == "failed"
    assert result["gaps"] == ["No file selected"] and result["next_steps"] == ["Ask which file"]
    assert not any(result[key] for key in ("findings", "records", "evidence", "artifacts", "verification"))
    assert "Unconfirmed" not in json.dumps(delivered.data)
    assert not run.observed_reads


@pytest.mark.parametrize("status,delivery,applied,uncertain", [
    ("completed", "none", 1, 0), ("completed", "none", 0, 1),
    ("completed", "unknown", 0, 0), ("completed", "uncertain", 0, 0),
    ("blocked", "none", 0, 0), ("cancelled", "none", 0, 0), ("retracted", "none", 0, 0),
])
def test_unsettled_children_cannot_return_even_a_structured_gap(status, delivery, applied, uncertain):
    from magi.agent.execution.child_result import child_delivery
    from magi.agent.execution.evidence import EffectCounts
    from magi.agent.execution.function_calling.types import ExecutionOutcome

    outcome = ExecutionOutcome(status=status, delivery_status=delivery,
        effects=EffectCounts(applied=applied, uncertain=uncertain), content=json.dumps({
            "result_status": "partial", "summary": "Not delivered", "records": [],
            "findings": [], "evidence": [], "gaps": ["No file selected"], "next_steps": [],
        }))
    assert child_delivery(ChildRunPreset.READ_ONLY, outcome) is None


@pytest.mark.asyncio
async def test_foreground_cancellation_settles_before_a_queue_error_escapes():
    coordinator = ChildRunCoordinator()
    state = _state()
    coordinator._runs[state.worker_id] = state

    async def settle():
        await state.cancel_token.wait()
        await asyncio.sleep(0)
        state.status = "cancelled"

    async def fail(owner):
        assert owner == state.owner
        raise RuntimeError("Queue unavailable")

    coordinator._background_task_manager = SimpleNamespace(revoke_children=fail)
    state.task = asyncio.create_task(settle())
    with pytest.raises(RuntimeError, match="Queue unavailable"):
        await coordinator.cancel_run_workers(state.owner, include_background=True)
    assert state.task.done() and state.status == "cancelled"


@pytest.mark.asyncio
@pytest.mark.parametrize("background", [False, True])
@pytest.mark.parametrize("revision", [None, "-1", "", "０", "1.0"])
async def test_invalid_revision_cannot_start_a_child(background, revision):
    coordinator = ChildRunCoordinator()
    context = _context(revision=revision or "")
    if revision is None:
        del context.env_vars["run_revision"]
    result = await coordinator.execute({
        "action": "launch", "description": "check", "prompt": "inspect", "preset": "read_only",
        "run_in_background": background,
    }, context)
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
    assert not coordinator._runs and not coordinator._pending_runs
