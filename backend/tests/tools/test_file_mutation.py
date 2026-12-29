"""Regression cases for exact span mapping and verified file publication."""

import asyncio
import hashlib
import os

import pytest

from magi_plugin_sdk.workspace_cache import resolve_session_cache
from magi.tools.builtin import _file_mutation as mutation
from magi.tools.builtin.file_edit_tool import FileEditTool
from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.builtin.file_write_tool import FileWriteTool
from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices


def ctx(tmp_path, **kwargs):
    return CapabilityContext(agent_id="test", workspace=str(tmp_path), caller_session_id="s", **kwargs)


async def prepare(tmp_path, data, **kwargs):
    context = ctx(tmp_path, **kwargs)
    target = tmp_path / "test.txt"
    target.write_bytes(data)
    target.chmod(0o750)
    result = await FileReadTool().execute({"path": "test.txt"}, context)
    assert result.success
    return context, target


@pytest.mark.asyncio
@pytest.mark.parametrize("data,old,new,all_matches,expected,lines", [
    (b"a\r\nb\r\n", "a\nb", "z", False, b"z\r\n", [1]),
    (b"a\r\nb\r\n", "a", "c\nd", False, b"c\r\nd\r\nb\r\n", [1]),
    (b"a\r\nb\nc\rd", "b\r\nc\nd", "y\nz\nw", False, b"a\r\ny\nz\rw", [2]),
    (b"pre a\r\nb post", "a\nb", "z", False, b"pre z post", [1]),
    (b"a more\nb\n", "a\nb", "z", False, None, []),
    (b"a\nmore b\n", "a\nb", "z", False, None, []),
    (b"a a\n", "a", "z", False, None, []),
    (b"aaa", "aa", "z", False, None, []),
    (b"a a\na\n", "a", "z", True, b"z z\nz\n", [1, 1, 2]),
    (b"a\r\nb\r\n", "a\nb", "a\nb", False, None, []),
    (b"x+.*\n", "+.*", "\\1", False, b"x\\1\n", [1]),
    ("猫😀".encode(), "😀", "狗", False, "猫狗".encode(), [1]),
])
async def test_exact_replacements(tmp_path, data, old, new, all_matches, expected, lines):
    context, target = await prepare(tmp_path, data)
    result = await FileEditTool().execute({
        "path": "test.txt", "old_string": old, "new_string": new, "replace_all": all_matches,
    }, context)
    edits = list(resolve_session_cache(tmp_path, "s").iter_edits())
    if expected is None:
        assert not result.success and result.metadata["effect_state"] == "none"
        assert target.read_bytes() == data and not edits
        return
    assert result.success and result.data["readback_verified"]
    assert result.data["matched_lines"] == lines and result.data["replacements"] == len(lines)
    assert target.read_bytes() == expected and len(edits) == 1
    assert result.data["validation_targets"] == [{
        "path": str(target.resolve()), "content_sha256": hashlib.sha256(expected).hexdigest(),
    }]
    if os.name == "posix":
        assert target.stat().st_mode & 0o777 == 0o750


@pytest.mark.asyncio
@pytest.mark.parametrize("event", ["edit", "rewrite", "late", "cancel"])
async def test_race_before_and_after_publication(tmp_path, event, monkeypatch):
    cancel = asyncio.Event()
    async def cancelled():
        return cancel.is_set()

    context, target = await prepare(tmp_path, b"before", services=CapabilityServices(cancelled=cancelled))
    stage, publish = mutation._stage, mutation._publish

    def after_stage(*args):
        stage(*args)
        if event == "cancel":
            cancel.set()
        elif event == "edit":
            target.write_bytes(b"author")
        elif event == "rewrite":
            another = tmp_path / "another"
            another.write_bytes(b"before")
            os.replace(another, target)

    def after_publish(*args):
        publish(*args)
        if event == "late":
            target.write_bytes(b"late")

    monkeypatch.setattr(mutation, "_stage", after_stage)
    monkeypatch.setattr(mutation, "_publish", after_publish)
    result = await FileEditTool().execute(
        {"path": "test.txt", "old_string": "before", "new_string": "after"}, context,
    )
    assert not result.success and not list(tmp_path.glob("*.tmp"))
    assert not list(resolve_session_cache(tmp_path, "s").iter_edits())
    if event == "late":
        assert result.operation_status == "uncertain" and not result.data["readback_verified"]
        assert "validation_targets" not in result.data and target.read_bytes() == b"late"
    else:
        assert result.metadata["effect_state"] == "none"
        assert target.read_bytes() == (b"author" if event == "edit" else b"before")


@pytest.mark.asyncio
async def test_one_writer_per_read_version_and_actual_byte_counts(tmp_path):
    context, target = await prepare(tmp_path, b"abc")
    tool = FileWriteTool()
    results = await asyncio.gather(*(
        tool.execute({"path": "test.txt", "content": text}, context) for text in ("你好", "😀")
    ))
    assert sum(result.success for result in results) == 1
    success = next(result for result in results if result.success)
    assert success.data["bytes_written"] == len(target.read_bytes()) in {4, 6}
    assert len(list(resolve_session_cache(tmp_path, "s").iter_edits())) == 1


@pytest.mark.asyncio
async def test_missing_session_read_log_fails_closed(tmp_path, monkeypatch):
    context, target = await prepare(tmp_path, b"original")
    monkeypatch.setattr("magi.tools.builtin._read_constraint.session_cache", lambda _: None)
    result = await FileWriteTool().execute({"path": "test.txt", "content": "wrong"}, context)
    assert not result.success and target.read_bytes() == b"original"
