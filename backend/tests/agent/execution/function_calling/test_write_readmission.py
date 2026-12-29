"""A typed, no-effect file prerequisite is renewable only by a recorded read."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from agent.agent_run_helpers import run_agent
from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.background import BackgroundTaskStore
from magi.agent.execution.instructions import RunInstructions
from magi.agent.execution.checkpoint import AgentRunCheckpoint
from magi.agent.execution.function_calling import FunctionCallingOrchestrator, ToolCall, ToolCallResult
from magi.agent.execution.reasoning import ReasoningPolicy, ReasoningState
from magi.tools.effect_ledger import ToolEffectState
from magi.agent.execution.tool_progress import failure_prerequisite, observe_read
from magi.agent.turn_input import UserTurnInput
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.tools.builtin.file_edit_tool import FileEditTool
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.builtin.file_write_tool import FileWriteTool
from magi.tools.registry import ToolRegistry


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["file_edit", "file_write"])
@pytest.mark.parametrize("sequence,expected,failures", [
    ("ere", "beta", ["FILE_READ_REQUIRED"]),
    ("erd", "beta", ["FILE_READ_REQUIRED"]),
    ("ee", "alpha", ["FILE_READ_REQUIRED", "REPEATED_FAILED_TOOL_CALL"]),
    ("eore", "beta", ["FILE_READ_REQUIRED"]),
    ("eoe", "alpha", ["FILE_READ_REQUIRED", "REPEATED_FAILED_TOOL_CALL"]),
    ("erc", "alpha changed", ["FILE_READ_REQUIRED", "FILE_READ_REQUIRED"]),
    ("ercre", "beta changed", ["FILE_READ_REQUIRED", "FILE_READ_REQUIRED"]),
])
async def test_inspected_revision_and_only_that_revision_can_be_edited(
    tmp_path, operation, sequence, expected, failures, runtime_paths_with_schema,
):
    target = tmp_path / "note.txt"
    target.write_text("alpha")
    (tmp_path / "other.txt").write_text("alpha")
    registry = ToolRegistry()
    ledger = BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path))
    registry.bind_tool_effect_ledger(ledger)
    for tool in (FileReadTool, FileEditTool, FileWriteTool):
        registry.register(tool)
    model = ResolvedModel(
        SimpleNamespace(model_name="offline", provider_name="test"), ModelContextProfile("test", "offline", 32000, 2048),
    )
    host = FunctionCallingOrchestrator(
        tool_registry=registry, active_model_provider=lambda: model, permission_gateway=AllowAllPermissionGateway(),
    )
    steps = iter(enumerate(sequence))

    async def respond(**kwargs):
        index, action = next(steps, (None, None))
        if action is None:
            return {"content": "End."}
        if action == "c":
            target.write_text("alpha changed")
        name = "file_read" if action in {"r", "o"} else operation
        args = {"path": "other.txt" if action == "o" else "note.txt"}
        if name == "file_write":
            args.update(content="beta")
            if action == "d":
                args.update(mode="overwrite")
        if name == "file_edit":
            args.update(old_string="alpha", new_string="beta")
            if action == "d":
                args.update(replace_all=False)
        call = ToolCall(id=f"call-{index}", name=name, arguments=args)
        return {
            "assistant_message": {"role": "assistant", "content": "", "tool_calls": [{
                "id": call.id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)},
            }]},
            "tool_calls": [call],
        }

    host._call_llm_with_tools = respond
    result = await run_agent(
        host, turn=UserTurnInput(text="Edit note.txt"), user_id="owner", session_id="session",
        system_prompt="Replace alpha with beta", execution_workspace=str(tmp_path),
        selected_tools=["file_read", operation], max_iterations=7,
    )
    assert [item["error_code"] for item in result.tool_failures] == failures
    with sqlite3.connect(ledger.db_path) as db:
        states = [row[0] for row in db.execute("SELECT state FROM tool_effect_attempts")]
    assert states.count("failed_no_effect") == failures.count("FILE_READ_REQUIRED")
    assert states.count("succeeded") == int(expected.startswith("beta"))
    assert "uncertain" not in states
    assert target.read_text() == ("beta" if operation == "file_write" and sequence == "ercre" else expected)


def test_checkpoint_preserves_recoverable_and_permanent_blocks_independently():
    policy = ReasoningPolicy()
    def reject(name, effect):
        return failure_prerequisite(ToolCallResult(
            "call", name, False, error_code="FILE_READ_REQUIRED", effect_state=effect, file_read_scope="scope",
        ))

    rejected = ToolEffectState.FAILED_NO_EFFECT
    blocks = {
        "edit": reject("file_edit", rejected), "send": reject("send", rejected),
        "unknown": reject("file_edit", ToolEffectState.UNCERTAIN), "unproven": reject("file_edit", None),
        "done": reject("file_write", ToolEffectState.SUCCEEDED),
    }
    snapshot = AgentRunCheckpoint(
        instructions=RunInstructions(""),
        run_id="r", user_id="u", session_id="s", turn_id="t", messages=[], effective_system_prompt="system",
        iteration=1, reasoning_policy=policy, reasoning_state=ReasoningState.start(policy),
        requires_authorization=False, allow_memory_lookup=False, blocked_attempts=blocks,
    )
    restored = AgentRunCheckpoint.from_dict(json.loads(json.dumps(snapshot.to_dict())))
    for scope, data in (("other", {"version": "v"}), ("scope", {}), (None, {"version": "v"})):
        observe_read(restored.blocked_attempts, ToolCallResult(
            "read", "file_read", True, data=data, file_read_scope=scope,
        ))
        assert restored.blocked_attempts == blocks
    observe_read(restored.blocked_attempts, ToolCallResult(
        "read", "file_read", True, data={"version": "v"}, file_read_scope="scope",
    ))
    assert restored.blocked_attempts == {"send": None, "unknown": None, "done": None, "unproven": None}
