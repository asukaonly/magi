"""
Tests for file_read tool path handling.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from magi.tools.builtin.file_read_tool import FileReadTool
from magi.tools.schema import ToolExecutionContext


def _context(workspace: str = "./workspace") -> ToolExecutionContext:
    return ToolExecutionContext(agent_id="test-agent", workspace=workspace)


@pytest.mark.asyncio
async def test_file_read_allows_home_placeholder_after_permission_gate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    readme_path = project_dir / "README.md"
    readme_path.write_text("hello magi\n", encoding="utf-8")

    tool = FileReadTool()
    result = await tool.execute({"path": "~/project/README.md"}, _context())

    assert result.success is True
    assert result.data["content"] == "hello magi\n"


@pytest.mark.asyncio
async def test_file_read_resolves_relative_path_from_workspace(tmp_path: Path) -> None:
    workspace_dir = tmp_path / "workspace"
    docs_dir = workspace_dir / "docs"
    docs_dir.mkdir(parents=True)
    readme_path = docs_dir / "README.md"
    readme_path.write_text("workspace doc\n", encoding="utf-8")

    tool = FileReadTool()
    result = await tool.execute({"path": "docs/README.md"}, _context(str(workspace_dir)))

    assert result.success is True
    assert result.data["path"] == str(readme_path)
    assert result.data["content"] == "workspace doc\n"


@pytest.mark.asyncio
async def test_file_read_allows_absolute_path_after_permission_gate(tmp_path: Path) -> None:
    workspace_dir = tmp_path / "workspace"
    workspace_dir.mkdir()
    secret_path = tmp_path / "secret.txt"
    secret_path.write_text("do not leak\n", encoding="utf-8")

    tool = FileReadTool()
    result = await tool.execute({"path": str(secret_path)}, _context(str(workspace_dir)))

    assert result.success is True
    assert result.data["content"] == "do not leak\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("content", ["", "hello"])
async def test_file_read_at_end_returns_empty_content(tmp_path: Path, content: str) -> None:
    target = tmp_path / "file.txt"
    target.write_text(content, encoding="utf-8")
    tool = FileReadTool()

    result = await tool.execute(
        {"path": str(target), "offset": len(content)}, _context(str(tmp_path))
    )

    assert result.success
    assert result.data["content"] == ""
    assert result.data["is_complete"] is True

    beyond_end = await tool.execute(
        {"path": str(target), "offset": len(content) + 1}, _context(str(tmp_path))
    )
    assert not beyond_end.success
    assert beyond_end.error_code == "OFFSET_OUT_OF_RANGE"


@pytest.mark.asyncio
@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32", "gb18030"])
@pytest.mark.parametrize("limit", [1, 3, 4, 8, 12, 64])
async def test_byte_pages_preserve_line_endings_and_never_split_codepoints(tmp_path, encoding, limit):
    target = tmp_path / "sample.txt"
    source = "你好\r\n🙂🌸你好a"
    raw = source.encode(encoding)
    target.write_bytes(raw)
    offset, parts = 0, []
    while True:
        result = await FileReadTool().execute(
            {"path": target.name, "encoding": encoding, "offset": offset, "limit": limit},
            _context(str(tmp_path)),
        )
        assert result.success, result.error
        page = result.data
        assert page["total_size"] == len(raw)
        assert page["offset"] == offset
        assert 0 < page["size"] <= max(limit, 4) + page["content_offset"] - offset
        end = offset + page["size"]
        assert raw[page["content_offset"]:end] == page["content"].encode(page["encoding"])
        parts.append(page["content"])
        if page["is_complete"]:
            assert page["next_offset"] is None and end == len(raw)
            break
        assert page["next_offset"] == end < len(raw)
        offset = page["next_offset"]
    assert "".join(parts) == source


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [10**8, None])
async def test_default_and_large_pages_bound_actual_reads_and_session_journal(tmp_path, monkeypatch, limit):
    import builtins
    from magi_plugin_sdk.workspace_cache import resolve_session_cache

    target = tmp_path / "sample.txt"
    target.write_bytes(b"a" * 5_000_000)
    original = builtins.open
    reads = []

    def track(path, *args, **kwargs):
        handle = original(path, *args, **kwargs)
        if str(path) == str(target):
            read = handle.read

            def observe(size=-1):
                reads.append(size)
                return read(size)

            handle.read = observe
        return handle

    monkeypatch.setattr(builtins, "open", track)
    ctx = ToolExecutionContext(agent_id="test", workspace=str(tmp_path), env_vars={"session_id": "s"})
    args = {"path": target.name, **({"limit": limit} if limit else {})}
    page = (await FileReadTool().execute(args, ctx)).data
    assert page["size"] == page["next_offset"] == 16384 and not page["is_complete"]
    assert -1 not in reads and sum(reads) <= 16388
    cache = resolve_session_cache(tmp_path, "s")
    assert next(cache.iter_reads()).size_bytes == 16384
    assert cache.has_read(target)
    with target.open("ab") as handle:
        handle.write(b"b")
    assert not cache.has_read(target)


@pytest.mark.asyncio
async def test_invalid_byte_boundary_has_a_restart_instruction(tmp_path):
    (tmp_path / "sample").write_bytes("你好世界".encode())
    tool = FileReadTool()
    result = await tool.execute({"path": "sample", "offset": 4}, _context(str(tmp_path)))
    assert result.error_code == "DECODE_ERROR"
    assert "offset=0" in result.error and "next_offset" in result.error


@pytest.mark.asyncio
async def test_rendered_continuation_starts_after_visible_multibyte_prefix(tmp_path):
    import re
    from magi.agent.execution.local_tool_rendering import render_file_page

    source = "中文🙂\r\n" * 1200
    (tmp_path / "demo").write_bytes(source.encode())
    offset, pieces = 0, []
    while True:
        result = await FileReadTool().execute({"path": "demo", "offset": offset}, _context(str(tmp_path)))
        assert result.success
        shown = render_file_page(result.data, max_chars=512)
        assert len(shown.text) <= 512
        visible = shown.text.split("\n\n", 1)[1]
        pieces.append(visible)
        assert shown.end == offset + len(visible.encode())
        if shown.complete:
            break
        offset = int(re.search(r"offset=(\d+)", shown.text)[1])
        assert offset == shown.end
    assert "".join(pieces) == source
