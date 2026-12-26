"""Integration tests for the file_rollback tool."""
from __future__ import annotations

from pathlib import Path

import pytest

from magi_plugin_sdk.workspace_cache import resolve_session_cache
from magi.tools.builtin.file_edit_tool import FileEditTool
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.builtin.file_rollback_tool import FileRollbackTool
from magi.tools.schema import ToolExecutionContext


def _ctx(workspace: Path, session_id: str | None = "s1") -> ToolExecutionContext:
    env_vars = {"session_id": session_id} if session_id else {}
    return ToolExecutionContext(agent_id="a", workspace=str(workspace), env_vars=env_vars)


async def _make_two_edits(workspace: Path) -> tuple[Path, Path, ToolExecutionContext]:
    a = workspace / "a.py"
    b = workspace / "b.py"
    a.write_text("a1\n")
    b.write_text("b1\n")
    ctx = _ctx(workspace)
    await FileReadTool().execute({"path": str(a)}, ctx)
    await FileEditTool().execute(
        {"path": str(a), "old_string": "a1", "new_string": "a2"}, ctx
    )
    await FileReadTool().execute({"path": str(b)}, ctx)
    await FileEditTool().execute(
        {"path": str(b), "old_string": "b1", "new_string": "b2"}, ctx
    )
    return a, b, ctx


@pytest.mark.asyncio
async def test_rollback_last_undoes_most_recent_edit(tmp_path: Path) -> None:
    a, b, ctx = await _make_two_edits(tmp_path)
    res = await FileRollbackTool().execute({"mode": "last"}, ctx)
    assert res.success, res.error
    assert b.read_text() == "b1\n"
    assert a.read_text() == "a2\n"
    assert res.data["restored"]
    assert res.data["restored"][0]["path"] == "b.py"


@pytest.mark.asyncio
async def test_rollback_all_undoes_in_reverse(tmp_path: Path) -> None:
    a, b, ctx = await _make_two_edits(tmp_path)
    res = await FileRollbackTool().execute({"mode": "all"}, ctx)
    assert res.success, res.error
    assert a.read_text() == "a1\n"
    assert b.read_text() == "b1\n"
    paths_in_order = [r["path"] for r in res.data["restored"]]
    assert paths_in_order == ["b.py", "a.py"]


@pytest.mark.asyncio
async def test_rollback_path_undoes_only_that_path(tmp_path: Path) -> None:
    a, b, ctx = await _make_two_edits(tmp_path)
    res = await FileRollbackTool().execute(
        {"mode": "path", "path": str(a)}, ctx
    )
    assert res.success, res.error
    assert a.read_text() == "a1\n"
    assert b.read_text() == "b2\n", "b must be untouched"


@pytest.mark.asyncio
async def test_rollback_dry_run_makes_no_disk_changes(tmp_path: Path) -> None:
    a, b, ctx = await _make_two_edits(tmp_path)
    before_a = a.read_text()
    before_b = b.read_text()
    res = await FileRollbackTool().execute({"mode": "all", "dry_run": True}, ctx)
    assert res.success, res.error
    assert a.read_text() == before_a
    assert b.read_text() == before_b
    assert len(res.data["restored"]) == 2
    sc = resolve_session_cache(tmp_path, "s1")
    assert len(list(sc.iter_edits())) == 2


@pytest.mark.asyncio
async def test_rollback_records_reversible_history_without_touching_other_paths(tmp_path):
    a, b, context = await _make_two_edits(tmp_path)
    cache = resolve_session_cache(tmp_path, "s1")
    before = list(cache.iter_edits())
    assert len(before) == 2
    for expected_content, count in [("a1\n", 3), ("a2\n", 4)]:
        result = await FileRollbackTool().execute({"mode": "path", "path": str(a)}, context)
        assert result.success, result.error
        assert a.read_text() == expected_content
        assert b.read_text() == "b2\n"
        history = list(cache.iter_edits())
        assert len(history) == count
        assert history[:2] == before
        assert history[-1].path == "a.py"


@pytest.mark.asyncio
async def test_rollback_requires_session_id(tmp_path: Path) -> None:
    target = tmp_path / "f.txt"
    target.write_text("x")
    res = await FileRollbackTool().execute(
        {"mode": "last"}, _ctx(tmp_path, session_id=None)
    )
    assert not res.success
    assert "session" in (res.error or "").lower()


@pytest.mark.parametrize(
    "expected_error_field,mode_value",
    [
        pytest.param("mode", "wat", id="rollback_rejects_unknown_mode"),
        pytest.param("path", "path", id="rollback_path_mode_requires_path"),
    ],
)
@pytest.mark.asyncio
async def test_rollback_rejects_invalid_mode_or_missing_path(
    tmp_path: Path, expected_error_field, mode_value
) -> None:
    res = await FileRollbackTool().execute({"mode": mode_value}, _ctx(tmp_path))
    assert not res.success
    assert expected_error_field in (res.error or "").lower()

@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["last","all","path"])
async def test_rollback_without_history_preserves_file_and_empty_journal(tmp_path, mode):
    from magi_plugin_sdk.workspace_cache import resolve_session_cache
    untouched = tmp_path / "untouched.txt"
    untouched.write_bytes(b"untouched bytes")
    params = {"mode":mode}
    if mode == "path":
        params["path"] = str(untouched)
    result = await FileRollbackTool().execute(params, _ctx(tmp_path))
    assert result.success, result.error
    assert result.data["restored"] == []
    assert untouched.read_bytes() == b"untouched bytes"
    assert list(resolve_session_cache(tmp_path,"s1").iter_edits()) == []


@pytest.mark.asyncio
async def test_rollback_verifies_snapshot_instead_of_requiring_original_syntax_to_pass(tmp_path):
    from magi.agent.execution.completion_gate import CompletionGate
    from magi.agent.execution.completion_policy import CompletionPolicy
    from magi.agent.execution.contracts import CompletionOutcome
    from magi.agent.execution.evidence import ToolExecutionEvidence
    from magi.agent.execution.tool_metadata import resolve_tool_capability_metadata
    from types import SimpleNamespace
    from magi.tools.builtin.file_write_tool import FileWriteTool
    from magi.tools.builtin.verify_tool import VerifyTool

    path = tmp_path / "original.json"
    path.write_text("original invalid JSON")
    context = _ctx(tmp_path)
    evidence = []

    async def call(tool, parameters):
        result = await tool.execute(parameters, context)
        assert result.success, result.error
        schema = tool.get_schema()
        metadata = resolve_tool_capability_metadata(SimpleNamespace(get_tool=lambda _: tool), schema.name)
        evidence.append(ToolExecutionEvidence(
            tool_name=schema.name, success=result.success, effect_class=metadata.effect_class.value,
            replay_policy=schema.effect_replay_policy, result=result.data,
        ))
        return result

    await call(FileReadTool(), {"path": str(path)})
    await call(FileWriteTool(), {"path": str(path), "content": "different invalid JSON"})
    await call(VerifyTool(), {"mode": "paths", "paths": [str(path)]})
    restored = await call(FileRollbackTool(), {"mode": "last"})
    assert restored.data["results"][0]["status"] == "pass"
    assert path.read_text() == "original invalid JSON"
    gate = CompletionGate()
    assert gate.evaluate(policy=CompletionPolicy(), evidence=evidence, repair_iterations=0).outcome is CompletionOutcome.COMPLETE
    await call(VerifyTool(), {"mode": "paths", "paths": [str(path)]})
    assert gate.evaluate(policy=CompletionPolicy(), evidence=evidence, repair_iterations=0).outcome is CompletionOutcome.COMPLETE
    await call(FileReadTool(), {"path": str(path)})
    await call(FileWriteTool(), {"path": str(path), "content": "another invalid JSON"})
    assert gate.evaluate(policy=CompletionPolicy(), evidence=evidence, repair_iterations=0).reason_code == "validation_required"


@pytest.mark.asyncio
async def test_rollback_readback_mismatch_does_not_create_passing_receipt(tmp_path, monkeypatch):
    _, _, context = await _make_two_edits(tmp_path)
    from magi.tools.builtin import _file_mutation

    original = _file_mutation._publish

    def replace_after_publish(revision, staged):
        original(revision, staged)
        revision.path.write_bytes(b"incorrect snapshot")

    monkeypatch.setattr(_file_mutation, "_publish", replace_after_publish)
    result = await FileRollbackTool().execute({"mode": "last"}, context)
    assert not result.success and result.operation_status == "uncertain"
    assert result.data["restored"][0]["ok"] is False
    assert result.data["results"][0]["status"] == "fail"


@pytest.mark.asyncio
async def test_rollback_does_not_overwrite_external_work_or_discard_prior_results(tmp_path):
    a, b, context = await _make_two_edits(tmp_path)
    a.write_bytes(b"new external work")
    result = await FileRollbackTool().execute({"mode": "all"}, context)
    assert not result.success
    assert a.read_bytes() == b"new external work" and b.read_text() == "b1\n"
    assert [entry["ok"] for entry in result.data["restored"]] == [True, False]
    assert [item["path"] for item in result.data["validation_targets"]] == [str(b)]
    assert result.metadata["effect_state"] == "committed"
