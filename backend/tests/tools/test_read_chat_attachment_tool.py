from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from _shared.capability_tools import dispatch_registered, invoke_tool
from magi.core.chat_assets.mutations import run_chat_asset_mutation
from magi.tools.builtin.read_chat_attachment_tool import ReadChatAttachmentTool
from magi.core.tool_context import ToolExecutionContext
from magi.utils.runtime import get_runtime_paths, set_runtime_dir
from magi.core.tool_capabilities import ToolCapabilities


class _FakeChatPort:
    """Fake ChatPort that routes through the real ingestion service for parse calls."""

    def __init__(self, payload: dict[str, Any] | None) -> None:
        self.payload = payload
        # Use the real ingestion service for prepare_runtime_attachment so that
        # file parsing (text extraction, derived path writing) works in tests.
        from magi.chat.attachment_ingestion import LocalChatAttachmentIngestionService
        self._ingestion = LocalChatAttachmentIngestionService()

    async def aget_attachment_payload(
        self,
        user_id: str,
        session_id: str,
        attachment_id: str,
    ) -> dict[str, Any] | None:
        assert user_id == "local_user"
        assert session_id == "session-1"
        assert attachment_id == "att-1"
        return self.payload

    async def prepare_runtime_attachment(
        self,
        *,
        session_id: str,
        turn_id: str,
        attachment: dict[str, Any],
    ) -> dict[str, Any]:
        return await run_chat_asset_mutation(
            self._ingestion.prepare_runtime_attachment,
            session_id=session_id,
            turn_id=turn_id,
            attachment=attachment,
        )


def _context() -> ToolExecutionContext:
    return ToolExecutionContext(
        agent_id="chat-agent",
        env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "turn-current"},
        capabilities=ToolCapabilities(chat=_FakeChatPort(None)),  # placeholder; overridden per-test
    )


@pytest.mark.asyncio
async def test_read_chat_attachment_reads_text_attachment_by_id(tmp_path: Path) -> None:
    original_runtime_base = get_runtime_paths().base_dir
    set_runtime_dir(tmp_path / "runtime")
    try:
        runtime_paths = get_runtime_paths()
        attachment_dir = runtime_paths.chat_files_dir / "session-1" / "turn-1"
        attachment_dir.mkdir(parents=True, exist_ok=True)
        attachment_path = attachment_dir / "att-1__notes.md"
        attachment_path.write_text("Alpha\nBeta\nGamma", encoding="utf-8")
        payload = {
            "attachment_id": "att-1",
            "turn_id": "turn-1",
            "kind": "text_file",
            "original_name": "notes.md",
            "mime_type": "text/markdown",
            "size_bytes": attachment_path.stat().st_size,
            "storage_path": str(attachment_path),
            "sha256": "sha",
        }
        caps = ToolCapabilities(chat=_FakeChatPort(payload))
        ctx = ToolExecutionContext(
            agent_id="chat-agent",
            env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "turn-current"},
            capabilities=caps,
        )
        tool = ReadChatAttachmentTool()

        result = await invoke_tool(tool, {"attachment_id": "att-1", "limit": 8}, ctx)

        assert result.success is True
        assert result.data["text"] == "Alpha\nBe"
        assert result.data["is_complete"] is False
        assert result.data["next_offset"] == 8
        assert result.data["attachment"]["attachment_id"] == "att-1"
        assert result.data["attachment"]["turn_id"] == "turn-1"
        assert "storage_path" not in result.data["attachment"]
        assert (runtime_paths.chat_derived_dir / "session-1" / "turn-1" / "att-1.txt").is_file()
    finally:
        set_runtime_dir(original_runtime_base)


@pytest.mark.asyncio
async def test_read_chat_attachment_returns_image_metadata_without_path(tmp_path: Path) -> None:
    original_runtime_base = get_runtime_paths().base_dir
    set_runtime_dir(tmp_path / "runtime")
    try:
        runtime_paths = get_runtime_paths()
        attachment_dir = runtime_paths.chat_images_dir / "session-1" / "turn-1"
        attachment_dir.mkdir(parents=True, exist_ok=True)
        attachment_path = attachment_dir / "att-1__photo.png"
        attachment_path.write_bytes(b"png")
        payload = {
            "attachment_id": "att-1",
            "turn_id": "turn-1",
            "kind": "image",
            "original_name": "photo.png",
            "mime_type": "image/png",
            "size_bytes": attachment_path.stat().st_size,
            "storage_path": str(attachment_path),
        }
        caps = ToolCapabilities(chat=_FakeChatPort(payload))
        ctx = ToolExecutionContext(
            agent_id="chat-agent",
            env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "turn-current"},
            capabilities=caps,
        )
        tool = ReadChatAttachmentTool()

        result = await invoke_tool(tool, {"attachment_id": "att-1"}, ctx)

        assert result.success is True
        assert result.data["content_kind"] == "image"
        assert result.data["readable_text"] is False
        assert result.data["attachment"]["original_name"] == "photo.png"
        assert "storage_path" not in result.data["attachment"]
    finally:
        set_runtime_dir(original_runtime_base)


@pytest.mark.asyncio
async def test_read_chat_attachment_requires_session_id() -> None:
    caps = ToolCapabilities(chat=_FakeChatPort(None))
    tool = ReadChatAttachmentTool()

    result = await invoke_tool(tool,
        {"attachment_id": "att-1"},
        ToolExecutionContext(
            agent_id="chat-agent",
            env_vars={"user_id": "local_user"},
            capabilities=caps,
        ),
    )

    assert result.success is False
    assert "session_id is required" in str(result.error)


@pytest.mark.asyncio
async def test_read_long_attachment_pages_through_tail_and_cached_content() -> None:
    runtime_paths = get_runtime_paths()
    attachment_dir = runtime_paths.chat_files_dir / "session-1" / "turn-1"
    attachment_dir.mkdir(parents=True, exist_ok=True)
    attachment_path = attachment_dir / "att-1__long.txt"
    text = "A" * 120_000 + "Tail"
    attachment_path.write_text(text, encoding="utf-8")
    payload = {
        "attachment_id": "att-1", "turn_id": "turn-1", "kind": "text_file",
        "original_name": "long.txt", "mime_type": "text/plain", "parse_status": "pending",
        "size_bytes": attachment_path.stat().st_size, "storage_path": str(attachment_path),
    }
    ctx = _context()
    ctx.capabilities = ToolCapabilities(chat=_FakeChatPort(payload))
    tool = ReadChatAttachmentTool()

    first = await invoke_tool(tool, {"attachment_id": "att-1", "limit": 120_000}, ctx)
    assert first.success is True
    assert first.data["text"] == text[:120_000]
    assert first.data["total_chars"] == len(text)
    assert first.data["is_complete"] is False
    assert first.data["next_offset"] == 120_000
    assert first.data["source_truncated"] is False

    for _ in range(2):
        tail = await invoke_tool(tool, {"attachment_id": "att-1", "offset": first.data["next_offset"]}, ctx)
        assert tail.success is True
        assert tail.data["text"] == "Tail"
        assert tail.data["total_chars"] == len(text)
        assert tail.data["is_complete"] is True
        assert tail.data["next_offset"] is None
        assert tail.data["source_truncated"] is False
        assert tail.data["parse_status"] == "parsed"


@pytest.mark.asyncio
async def test_cached_attachment_preserves_source_extraction_metadata() -> None:
    runtime_paths = get_runtime_paths()
    attachment_dir = runtime_paths.chat_files_dir / "session-1" / "turn-1"
    attachment_dir.mkdir(parents=True, exist_ok=True)
    attachment_path = attachment_dir / "att-1__report.pdf"
    attachment_path.write_bytes(b"%PDF-")
    derived_dir = runtime_paths.chat_derived_dir / "session-1" / "turn-1"
    derived_dir.mkdir(parents=True, exist_ok=True)
    (derived_dir / "att-1.txt").write_text("Extracted text", encoding="utf-8")
    payload = {
        "attachment_id": "att-1", "turn_id": "turn-1", "kind": "pdf",
        "original_name": "report.pdf", "mime_type": "application/pdf",
        "parse_status": "parsed", "truncated": True, "page_count": 8,
        "storage_path": str(attachment_path), "size_bytes": attachment_path.stat().st_size,
    }
    ctx = _context()
    ctx.capabilities = ToolCapabilities(chat=_FakeChatPort(payload))

    result = await invoke_tool(ReadChatAttachmentTool(), {"attachment_id": "att-1"}, ctx)

    assert result.success is True
    assert result.data["text"] == "Extracted text"
    assert result.data["source_truncated"] is True
    assert "(partial)" in result.data["summary"]
    assert result.data["page_count"] == 8
    assert result.data["parse_status"] == "parsed"


@pytest.mark.asyncio
@pytest.mark.parametrize("field", ["user_id", "session_id"])
async def test_attachment_scope_cannot_be_overridden_in_model_arguments(field):
    from magi.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(ReadChatAttachmentTool)
    assert field not in registry.get_tool_info("read_chat_attachment")["input_schema"]["properties"]
    context = ToolExecutionContext(
        agent_id="chat", permissions=["authenticated"],
        env_vars={"user_id": "local_user", "session_id": "session-1", "turn_id": "current"},
        capabilities=ToolCapabilities(chat=_FakeChatPort(None)),
    )
    result = await dispatch_registered(registry, "read_chat_attachment", {"attachment_id": "att-1", field: "foreign"}, context)
    assert not result.success and result.error_code == "INVALID_PARAMETERS"


@pytest.mark.asyncio
async def test_private_attachment_is_bound_to_invocation_and_only_current_upload_survives_opt_out():
    from magi_plugin_sdk.runtime import InvocationIdentity

    payload = {"attachment_id": "att-1", "kind": "image", "turn_id": "earlier", "original_name": "PRIVATE"}
    identity = InvocationIdentity(
        principal_id="local_user", session_id="session-1", trigger="model",
        invocation_id="call", plugin_id="core-tools", connection_id="core",
    )
    context = ToolExecutionContext(
        agent_id="chat", allow_memory_lookup=False,
        env_vars={"user_id": "other", "session_id": "other", "turn_id": "current"},
        capabilities=ToolCapabilities(chat=_FakeChatPort(payload)), invocation=identity,
    )
    tool = ReadChatAttachmentTool()
    denied = await invoke_tool(tool, {"attachment_id": "att-1"}, context)
    assert not denied.success and "PRIVATE" not in str(denied)
    payload["turn_id"] = "current"
    result = await invoke_tool(tool, {"attachment_id": "att-1"}, context)
    assert result.success and result.data["attachment"]["original_name"] == "PRIVATE"
    sessionless = context.model_copy(update={"invocation": identity.model_copy(update={"session_id": None})})
    assert not (await invoke_tool(tool, {"attachment_id": "att-1"}, sessionless)).success


@pytest.mark.asyncio
@pytest.mark.parametrize("source_available", [True, False])
async def test_preview_is_never_used_as_a_full_read(source_available):
    from magi.agent.execution.action_binding import bind_actions

    source = get_runtime_paths().chat_files_dir / "session-1/turn-1/att-1__notes.txt"
    source.parent.mkdir(exist_ok=True, parents=True)
    if source_available:
        source.write_text("Beginning and essential tail", encoding="utf-8")
    payload = {
        "attachment_id": "att-1", "turn_id": "turn-1", "kind": "text_file",
        "original_name": "notes.txt", "mime_type": "text/plain",
        "parse_status": "parsed", "storage_path": str(source),
        "derived_text_excerpt": "Beginning", "size_bytes": 28,
    }
    ctx = _context()
    ctx.capabilities = ToolCapabilities(chat=_FakeChatPort(payload))
    arguments = {"attachment_id": "att-1"}
    result = await invoke_tool(ReadChatAttachmentTool(), arguments, ctx)
    assert result.success is source_available
    receipts = bind_actions(
        "read_chat_attachment", arguments, success=result.success, result=result.data,
        user_id="local_user", session_id="session-1", workspace=None, turn_id="turn",
    )
    if source_available:
        assert result.data["text"] == "Beginning and essential tail"
        assert receipts[0].complete
    else:
        assert not any(receipt.complete for receipt in receipts)
        assert "Beginning" not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("override", [
    {"turn_id": None}, {"session_id": "elsewhere"}, {"attachment_id": "another"},
])
async def test_wrong_or_unknown_asset_origin_is_not_replaced_by_call_scope(override):
    payload = {"attachment_id": "att-1", "kind": "image", "turn_id": "first", "original_name": "SECRET", **override}
    ctx = _context()
    ctx.capabilities = ToolCapabilities(chat=_FakeChatPort(payload))
    result = await invoke_tool(ReadChatAttachmentTool(), {"attachment_id": "att-1"}, ctx)
    assert not result.success and "SECRET" not in str(result)


@pytest.mark.asyncio
@pytest.mark.parametrize("update", [
    {"offset": True}, {"limit": 120_001}, {"offset": 1.5}, {"before": "token"}, {"file_path": "/other"},
])
async def test_unsupported_page_parameters_fail_before_read(update):
    result = await invoke_tool(ReadChatAttachmentTool(), {"attachment_id": "att-1", **update}, _context())
    assert not result.success and result.error_code == "INVALID_PARAMETERS"
