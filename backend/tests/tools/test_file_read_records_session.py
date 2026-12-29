"""file_read must record successful reads into the session cache."""
from __future__ import annotations

from _shared.capability_tools import dispatch_registered
from pathlib import Path

import pytest

from magi_plugin_sdk.workspace_cache import resolve_session_cache
from magi.tools.builtin.file_read_tool import FileReadTool
from magi_plugin_sdk.capability_tools import CapabilityContext


def _ctx(workspace: Path, session_id: str | None = "s1") -> CapabilityContext:
    return CapabilityContext(agent_id="a", workspace=str(workspace), caller_session_id=session_id or "")


@pytest.mark.asyncio
async def test_file_read_records_into_session_cache(tmp_path: Path) -> None:
    import hashlib

    target = tmp_path / "hello.txt"
    target.write_text("hi\n")
    tool = FileReadTool()
    res = await tool.execute({"path": str(target)}, _ctx(tmp_path))
    assert res.success
    sc = resolve_session_cache(tmp_path, "s1")
    records = list(sc.iter_reads())
    assert len(records) == 1
    assert records[0].path == "hello.txt"
    assert records[0].sha256 == hashlib.sha256(b"hi\n").hexdigest()
    assert records[0].size_bytes == 3
    assert records[0].line_count == 1
    assert sc.has_read(target)
    assert list(resolve_session_cache(tmp_path, "other-session").iter_reads()) == []


@pytest.mark.asyncio
async def test_file_read_no_session_id_does_not_record(tmp_path: Path) -> None:
    target = tmp_path / "hello.txt"
    target.write_text("hi\n")
    tool = FileReadTool()
    res = await tool.execute({"path": str(target)}, _ctx(tmp_path, session_id=None))
    assert res.success
    cache_dir = tmp_path / ".magi"
    if cache_dir.exists():
        sessions = cache_dir / "sessions"
        assert not sessions.exists() or not list(sessions.iterdir())


@pytest.mark.asyncio
async def test_file_read_failure_does_not_record(tmp_path: Path) -> None:
    tool = FileReadTool()
    res = await tool.execute({"path": str(tmp_path / "nope.txt")}, _ctx(tmp_path))
    assert not res.success
    cache_dir = tmp_path / ".magi" / "sessions" / "s1"
    if cache_dir.exists():
        reads = cache_dir / "read-ranges.jsonl"
        assert not reads.exists() or reads.read_text() == ""


@pytest.mark.asyncio
async def test_authenticated_session_owns_read_retry_snapshot_and_verification(tmp_path: Path) -> None:
    from magi_plugin_sdk.runtime import InvocationIdentity
    from magi.core.tool_context import ToolExecutionContext
    from magi.tools.builtin.file_edit_tool import FileEditTool
    from magi.tools.builtin.verify_tool import VerifyTool
    from magi.tools.registry import ToolRegistry

    target = tmp_path / "note.txt"
    target.write_text("original")
    registry = ToolRegistry()
    for tool in (FileReadTool, FileEditTool, VerifyTool):
        registry.register(tool)
    identity = InvocationIdentity(
        principal_id="owner", session_id="verified", trigger="model",
        invocation_id="read", plugin_id="core-tools", connection_id="core",
    )
    context = ToolExecutionContext(
        agent_id="test", workspace=str(tmp_path), env_vars={"session_id": "other"},
        invocation=identity, permissions=["dangerous_tools"],
    )
    assert (await dispatch_registered(registry, "file_read", {"path": "note.txt"}, context)).success
    assert resolve_session_cache(tmp_path, "verified").has_read(target)
    assert not resolve_session_cache(tmp_path, "other").has_read(target)
    edit = {"path": "note.txt", "old_string": "original", "new_string": "updated"}
    other = context.model_copy(update={"invocation": identity.model_copy(update={"session_id": "other"})})
    blocked = await dispatch_registered(registry, "file_edit", edit, other)
    assert not blocked.success and blocked.error_code == "FILE_READ_REQUIRED"
    assert (await dispatch_registered(registry, "file_edit", edit, context)).success
    assert len(list(resolve_session_cache(tmp_path, "verified").iter_edits())) == 1
    assert not list(resolve_session_cache(tmp_path, "other").iter_edits())
    checked = await dispatch_registered(registry, "verify", {"mode": "changed"}, context)
    assert checked.success and checked.data["summary"]["pass"] == 1
    sessionless = context.model_copy(update={"invocation": identity.model_copy(update={"session_id": None})})
    assert (await dispatch_registered(registry, "file_read", {"path": "note.txt"}, sessionless)).success
    assert not resolve_session_cache(tmp_path, "other").has_read(target)
