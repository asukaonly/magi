"""Exercise child read receipts through the actual tool, coordinator and completion gate."""

from __future__ import annotations

from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from _shared.run_inputs import scripted_control

from agent.permission_helpers import AllowAllPermissionGateway
from magi.agent.execution.action_binding import ActionReceipt
from magi.agent.execution.child_result import ForegroundDelivery
from magi.agent.execution.function_calling.child_instructions import current_child_reads
from magi.agent.execution.function_calling.run_journal import FunctionCallingRunJournal
from magi.agent.execution.plan_evidence import PlanEvidence
from magi.agent.execution.function_calling.orchestrator import FunctionCallingOrchestrator
from magi.agent.execution.function_calling.run_input import AgentRunRequest
from magi.agent.runtime_tools import AgentTool
from magi.agent.turn_input import UserTurnInput
from magi.context.prompt_lifecycle import DEFAULT_HEADLESS_SYSTEM_PROMPT
from magi.control.run_control import RunInputMessage
from magi.llm.model_context import ModelContextProfile, ResolvedModel
from magi.llm.provider_bridge import LLMProviderBridge, ProviderResponse, ProviderToolCall
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.agent.execution.child_context import ChildLaunchContext
from magi.tools.registry import ToolRegistry


def _call(name, **args):
    call = {"id": name, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
    return ProviderResponse(
        tool_calls=[ProviderToolCall(name, name, args)],
        assistant_message={"role": "assistant", "content": "", "tool_calls": [call]},
    )


def _report(name, status="success"):
    return ProviderResponse(content=json.dumps({
        "result_status": status, "summary": f"{name} contains ALPHA", "records": [],
        "findings": [], "evidence": [{"path": name, "detail": "ALPHA"}], "gaps": [], "next_steps": [],
        "action_receipts": [{"kind": "file", "operation": "file_read", "target": name, "confirmed": True}],
    }))


@pytest.mark.parametrize("case", [
    "single", "parallel", "serial", "partial", "mixed", "fabricated", "other",
    "same_name", "wrong_revision", "prefix", "save", "read_save", "vague",
])
async def test_parent_can_rely_only_on_current_observed_child_file_reads(tmp_path, case, runtime_paths_with_schema):
    from magi.agent.background import BackgroundTaskStore

    paths = ["west.txt", "east.txt"] if case in {"parallel", "serial", "mixed"} else ["west.txt"]
    for name in [*paths, "other.txt", "sub/west.txt"]:
        file = tmp_path / name
        file.parent.mkdir(exist_ok=True)
        file.write_text("ALPHA\nSECRET-SOURCE", encoding="utf-8")

    registry = ToolRegistry()
    registry.bind_tool_effect_ledger(BackgroundTaskStore(db_path=str(runtime_paths_with_schema.background_tasks_db_path)))
    registry.register(AgentTool)
    registry.register(FileReadTool)
    resolved = ResolvedModel(
        SimpleNamespace(model_name="stub", provider_name="test"),
        ModelContextProfile("test", "stub", 128_000, 1024),
    )
    events = []
    agent = registry.get_tool("agent")
    agent.configure(
        llm_adapter=resolved.adapter, active_model_provider=lambda: resolved, tool_registry_instance=registry,
        permission_gateway_provider=AllowAllPermissionGateway,
    )
    host = FunctionCallingOrchestrator(
        registry, active_model_provider=lambda: resolved, permission_gateway=AllowAllPermissionGateway(),
        runtime_trace_store=AsyncMock(append_run_event=AsyncMock(side_effect=events.append)),
    )
    control, inputs = scripted_control()
    proposals = []
    parent_messages = []

    async def provider(_, **kwargs):
        messages = kwargs["messages"]
        instruction = next((m["content"] for m in messages if str(m.get("content", "")).startswith("Extract: ")), "")
        if instruction:
            name = instruction.removeprefix("Extract: ")
            if case == "fabricated":
                return _report(name)
            if not any(m["role"] == "tool" for m in messages):
                path = {"other": "other.txt", "same_name": "sub/west.txt"}.get(case, name)
                proposals.append(path)
                return _call("file_read", path=path, limit=5 if case == "prefix" else 256)
            if case == "wrong_revision":
                inputs.append(RunInputMessage(content="Check again after the update."))
            partial = case == "partial" or (case == "mixed" and name == "east.txt")
            return _report(name, "partial" if partial else "success")

        parent_messages.append(json.dumps(messages))
        if len(parent_messages) == 1:
            assignments = [
                {"description": "Get code", "prompt": f"Extract: {name}", "preset": "read_only"}
                for name in paths
            ]
            if len(paths) > 1:
                return _call("agent", action="launch", workers=assignments, parallel=case != "serial")
            return _call("agent", action="launch", **assignments[0])
        return ProviderResponse(content="ALPHA")

    query = "Read the whole file " + " and ".join(paths) + "."
    if case == "read_save":
        query += " Save the code to result.txt."
    if case == "save":
        query = "Save the file west.txt."
    if case == "vague":
        query = "Read the file."
    deliveries = []
    record = FunctionCallingRunJournal.record_terminal

    async def capture(self, state, outcome, **kwargs):
        if state.run_id == "parent":
            deliveries.extend(state.tool_evidence)
        return await record(self, state, outcome, **kwargs)

    with patch.object(LLMProviderBridge, "chat_with_tools", provider), patch.object(
        FunctionCallingRunJournal, "record_terminal", capture,
    ):
        outcome = await host.run(AgentRunRequest(
            turn=UserTurnInput(text=query), system_prompt=DEFAULT_HEADLESS_SYSTEM_PROMPT,
            selected_tools=["agent", "file_read"], user_id="owner", control=control, session_id="session",
            execution_workspace=str(tmp_path), run_id="parent", run_revision=7, turn_id="first",
        ))
    if case in {"partial", "mixed"}:
        import sqlite3

        assert outcome.effects.uncertain == 0 and outcome.effects.failed_no_effect == 1
        with sqlite3.connect(runtime_paths_with_schema.background_tasks_db_path) as database:
            assert database.execute("SELECT state FROM tool_effect_attempts").fetchall() == [("failed_no_effect",)]
    assert len(parent_messages) == 2
    assert len(proposals) == (0 if case == "fabricated" else len(paths))
    assert "SECRET-SOURCE" not in str(parent_messages)
    assert "action_receipts" not in str(parent_messages)
    assert "observed_reads" not in str(events)
    assert "observed_reads" not in outcome.to_dict()
    for state in agent.coordinator._runs.values():
        assert not state.observed_reads
        for action in ("status", "await"):
            report = await agent.execute(
                {"action": action, "worker_id": state.worker_id},
                ChildLaunchContext(
                    agent_id="chat:owner", workspace=str(tmp_path),
                    env_vars={"user_id": "owner", "session_id": "session", "run_id": "parent", "run_revision": "7"},
                ),
            )
            assert report.data["child_run_id"] == state.child_run_id
            assert not isinstance(report, ForegroundDelivery)
    assert outcome.content == "ALPHA" and len(deliveries) == 1
    child, = deliveries
    refs = (child.evidence_id,)
    proof = PlanEvidence.for_dispatch(deliveries, query)
    assert not proof("save", "result.txt", refs) and not proof("save", "west.txt", refs)
    if case in {"partial", "mixed", "fabricated", "wrong_revision", "prefix"}:
        assert not child.action_receipts
        assert not proof("file_read", "west.txt", refs)
    elif case in {"other", "same_name"}:
        assert not proof("file_read", "west.txt", refs)
        assert proof("file_read", proposals[0], refs)
    else:
        assert outcome.succeeded
        assert all(proof("file_read", path, refs) for path in paths)


def test_only_one_current_revision_can_be_used_and_private_proof_never_roundtrips(tmp_path):
    west = ActionReceipt("file", str(tmp_path / "west.txt"), "file_read", True, version="v1", complete=True)
    east = replace(west, target=str(tmp_path / "east.txt"))
    reads = (west, replace(west, version="v2"), east)
    result = ForegroundDelivery.completed({"requires_review": False}, reads)
    assert str(tmp_path) not in result.model_dump_json()
    assert not ForegroundDelivery.model_validate(result.model_dump()).observed_reads
    outside = replace(east, target=str(tmp_path.parent / "elsewhere" / "east.txt"))
    assert current_child_reads((*reads, outside), result.data, str(tmp_path)) == (east,)
    assert not current_child_reads(reads, {"requires_review": True}, str(tmp_path))
    assert not current_child_reads(reads, {}, str(tmp_path))
    assert not current_child_reads(reads, result.data, None)


@pytest.mark.parametrize("counts,settlement", [
    ([(0, 0), (0, 0)], "none"),
    ([(0, 0), (1, 0)], "committed"),
    ([(1, 0), (0, 1)], "uncertain"),
    ([(1, 0), None], "uncertain"),
    ([], "uncertain"),
])
def test_partial_group_settles_only_against_private_member_receipts(counts, settlement):
    from magi.agent.execution.evidence import EffectCounts
    from magi.agent.workers.worker_status import foreground_delivery
    from magi_plugin_sdk.tools import ToolResult

    runs = [
        SimpleNamespace(
            observed_reads=(), status="partial",
            settled_effects=EffectCounts(applied=value[0], uncertain=value[1]) if value else None,
        )
        for value in counts
    ]
    outcome = foreground_delivery(ToolResult(success=False, data={"effect_state": "none"}), runs)
    assert not outcome.success
    if settlement == "uncertain":
        assert outcome.operation_status == "uncertain"
    else:
        assert outcome.metadata["effect_state"] == settlement


@pytest.mark.parametrize("action,read", [("status", True), ("await", True), ("launch", False), ("cancel", False)])
def test_only_worker_observation_actions_can_skip_the_effect_ledger(action, read):
    from magi.agent.execution.tool_metadata import resolve_tool_capability_metadata

    registry = ToolRegistry()
    registry.register(AgentTool)
    effect = resolve_tool_capability_metadata(registry, "agent", arguments={"action": action})
    assert effect.replay_policy.requires_ledger is not read
    assert effect.effect_class.reusable_as_extra is read
