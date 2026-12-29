from __future__ import annotations

from pathlib import Path

import pytest

from _shared.capability_tools import invoke_tool
from magi.tools.builtin.prepare_chat_attachments_tool import (
    PrepareChatAttachmentsTool,
)
from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_capabilities import ToolCapabilities


class _AsyncChatPort:
    def __init__(self) -> None:
        self.imported_paths: list[str] = []

    def get_attachment_payload(self, user_id, session_id, attachment_id):
        return None

    async def prepare_runtime_attachment(
        self,
        *,
        session_id,
        turn_id,
        attachment,
    ):
        return attachment

    async def ingest_local_file(
        self,
        *,
        session_id,
        turn_id,
        file_path,
        original_name=None,
        mime_type=None,
    ):
        assert session_id == "session-1"
        assert turn_id == "turn-1"
        assert Path(file_path).is_file()
        self.imported_paths.append(file_path)
        return {
            "attachment_id": "attachment-1",
            "kind": "text_file",
            "original_name": Path(file_path).name,
        }


@pytest.mark.asyncio
async def test_prepare_chat_attachments_awaits_chat_port_import(
    tmp_path: Path,
) -> None:
    source = tmp_path / "notes.txt"
    source.write_text("hello", encoding="utf-8")
    chat_port = _AsyncChatPort()
    context = ToolExecutionContext(
        agent_id="chat-agent",
        workspace=str(tmp_path),
        env_vars={"user_id": "owner", "session_id": "session-1", "turn_id": "turn-1"},
        capabilities=ToolCapabilities(chat=chat_port),
    )

    result = await invoke_tool(PrepareChatAttachmentsTool(),
        {"file_paths": [str(source)]},
        context,
    )

    assert result.success is True
    assert chat_port.imported_paths == [str(source)]
    assert result.data["chat_attachments"] == [
        {
            "attachment_id": "attachment-1",
            "kind": "text_file",
            "original_name": "notes.txt",
        }
    ]


@pytest.mark.asyncio
async def test_batch_import_rechecks_a_changed_path_after_first_copy(tmp_path: Path):
    from unittest.mock import AsyncMock

    work = tmp_path / "workspace"
    work.mkdir()
    first = work / "first.txt"
    first.write_text("first", encoding="utf-8")
    second = work / "next.txt"
    second.write_text("second", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("other", encoding="utf-8")

    async def import_first(**kwargs):
        second.unlink()
        try:
            second.symlink_to(outside)
        except OSError:
            pytest.skip("Symbolic links are unavailable")
        return {"attachment_id": "first"}

    port = _AsyncChatPort()
    port.ingest_local_file = AsyncMock(side_effect=import_first)
    context = ToolExecutionContext(
        agent_id="chat", workspace=str(work),
        env_vars={"user_id": "owner", "session_id": "active", "turn_id": "turn"},
        capabilities=ToolCapabilities(chat=port),
    )
    result = await invoke_tool(
        PrepareChatAttachmentsTool(), {"file_paths": [str(first), str(second)]}, context,
    )
    assert not result.success and result.error_code == "ACCESS_DENIED"
    port.ingest_local_file.assert_awaited_once_with(
        session_id="active", turn_id="turn", file_path=str(first),
    )
