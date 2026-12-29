"""Chat operations bound to the authenticated owner, workspace and turn."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityServices

from magi.core.tool_context import ToolExecutionContext
from magi.utils.workspace_access import workspace_error

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def sticker_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Bind the operation to the current library and eligible attachment scope."""
    port = host.capabilities.chat if host.capabilities else None
    user, session = host.caller_user_id, host.caller_session_id
    action = parameters["action"]
    required_turn = None if host.allow_memory_lookup else host.env_vars.get("turn_id", "").strip()
    if port is None or not user or not session or (action == "save" and required_turn == ""):
        return CapabilityServices()
    attachment, name, sticker = parameters.get("attachment_id"), parameters.get("name"), parameters.get("sticker_id")

    async def manage() -> dict[str, Any]:
        return await port.manage_stickers(
            user_id=user, session_id=session, action=action, attachment_id=attachment,
            name=name, sticker_id=sticker, required_turn_id=required_turn,
        )

    return CapabilityServices(manage_stickers=scope.once(manage))


def prepare_service(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    """Recheck the workspace between imports, including after an asynchronous copy."""
    port = host.capabilities.chat if host.capabilities else None
    session, turn = host.caller_session_id, host.env_vars.get("turn_id", "").strip()
    if port is None or not session or not turn or not host.caller_user_id:
        return CapabilityServices()
    paths = tuple(parameters["file_paths"])
    workspace = host.workspace

    async def prepare() -> list[dict[str, Any]]:
        attachments = []
        for path in paths:
            if host.before_dispatch is not None:
                await host.before_dispatch()
            if workspace_error("prepare_chat_attachments", {"file_paths": [path]}, workspace):
                raise PermissionError("Attachment path changed")
            attachment = await port.ingest_local_file(session_id=session, turn_id=turn, file_path=path)
            attachments.append(attachment)
        return attachments

    return CapabilityServices(prepare_attachments=scope.once(prepare))
