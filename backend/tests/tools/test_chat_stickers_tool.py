"""Sticker management uses the active session and user, never model-supplied identity."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from _shared.capability_tools import invoke_tool
from magi.bootstrap.tool_capabilities import _HostChatPort
from magi.core.tool_capabilities import ToolCapabilities
from magi.tools.builtin.chat_stickers_tool import ChatStickersTool
from magi.core.tool_context import ToolExecutionContext


@pytest.mark.asyncio
async def test_save_uses_context_identity_and_reports_the_library_result():
    manage = AsyncMock(return_value={"sticker": {"sticker_id": "st_0123456789abcdef01234567", "name": "开心"}})
    context = ToolExecutionContext(
        agent_id="chat", env_vars={"user_id": "u1", "session_id": "s1"},
        capabilities=ToolCapabilities(chat=SimpleNamespace(manage_stickers=manage)),
    )
    result = await invoke_tool(ChatStickersTool(),
        {"action": "save", "attachment_id": "a1", "name": "开心"}, context,
    )
    assert result.success
    manage.assert_awaited_once_with(user_id="u1", session_id="s1", action="save", attachment_id="a1",
                                    name="开心", sticker_id=None, required_turn_id=None)
    assert "chat_attachments" not in result.data


@pytest.mark.asyncio
@pytest.mark.parametrize("parameters", [{"action": []}, {"action": "save"}, {"action": "remove"},
                                         {"action": "save", "attachment_id": "a", "name": 4}])
async def test_invalid_management_parameters_do_not_call_host(parameters):
    result = await invoke_tool(ChatStickersTool(), parameters, ToolExecutionContext(agent_id="chat"))
    assert not result.success


@pytest.mark.asyncio
async def test_host_refuses_an_attachment_outside_the_owned_session(monkeypatch):
    read = AsyncMock(return_value=None)
    monkeypatch.setattr("magi.chat.provider.get_chat_read_service",
                        lambda: SimpleNamespace(aget_attachment_payload=read))
    with pytest.raises(ValueError, match="not available in the current session"):
        await _HostChatPort().manage_stickers(user_id="u1", session_id="s1", action="save",
                                              attachment_id="other-users-image", name="开心")
    read.assert_awaited_once_with("u1", "s1", "other-users-image")


@pytest.mark.asyncio
@pytest.mark.parametrize("args", [{"user_id": "foreign"}, {"session_id": "foreign"}, {}])
async def test_no_default_owner_or_choice_of_another_library(args):
    manage = AsyncMock()
    context = ToolExecutionContext(
        agent_id="chat", env_vars={"session_id": "s1", "user_id": "owner" if args else ""},
        capabilities=ToolCapabilities(chat=SimpleNamespace(manage_stickers=manage)),
    )
    result = await invoke_tool(ChatStickersTool(), {"action": "list", **args}, context)
    assert not result.success
    manage.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("source_turn", ["earlier", "now"])
async def test_saving_a_sticker_observes_history_opt_out(monkeypatch, source_turn):
    from magi_plugin_sdk.runtime import InvocationIdentity

    image = {"attachment_id": "image", "turn_id": source_turn}
    read = AsyncMock(return_value=image)
    save = AsyncMock(return_value={"sticker_id": "saved"})
    monkeypatch.setattr("magi.chat.provider.get_chat_read_service",
                        lambda: SimpleNamespace(aget_attachment_payload=read))
    monkeypatch.setattr("magi.core.chat_assets.mutations.run_chat_asset_mutation", save)
    context = ToolExecutionContext(
        agent_id="chat", allow_memory_lookup=False,
        invocation=InvocationIdentity(
            principal_id="owner", session_id="selected", trigger="model",
            invocation_id="save", plugin_id="core-tools", connection_id="core",
        ),
        env_vars={"user_id": "wrong", "session_id": "wrong", "turn_id": "now"},
        capabilities=ToolCapabilities(chat=_HostChatPort()),
    )
    result = await invoke_tool(
        ChatStickersTool(), {"action": "save", "name": "happy", "attachment_id": "image"}, context,
    )
    assert result.success is (source_turn == "now")
    assert save.await_count == int(source_turn == "now")
    read.assert_awaited_once_with("owner", "selected", "image")
