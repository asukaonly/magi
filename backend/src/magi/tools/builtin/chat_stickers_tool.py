"""Manage the current user's saved picture stickers through chat."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)


class ChatStickersTool(CapabilityTool):
    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="chat_stickers",
            description=(
                "List, save or remove the current user's picture stickers. "
                "Save an uploaded image from this session by attachment_id and a short descriptive name. "
                "Save or remove only when the user requests it; do not collect images automatically. "
                "Send a saved sticker by replying only [[STICKER:sticker_id]]."
            ),
            category="chat", effect_class="local_write", effect_replay_policy="reconcilable",
            metadata={"read_only_actions": ["list"]},
            parameters=[
                ToolParameter(name="action", type=ParameterType.STRING, required=True,
                              enum=["list", "save", "remove"], description="Library operation."),
                ToolParameter(name="attachment_id", type=ParameterType.STRING, required=False,
                              description="Owned image attachment in the current session; required for save."),
                ToolParameter(name="name", type=ParameterType.STRING, required=False,
                              description="Descriptive sticker name, 1 to 80 characters; required for save."),
                ToolParameter(name="sticker_id", type=ParameterType.STRING, required=False,
                              description="Exact saved sticker ID; required for remove."),
            ],
            tags=["chat", "sticker", "emoji", "image"],
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return False, error
        required = {"list": (), "save": ("attachment_id", "name"), "remove": ("sticker_id",)}[parameters["action"]]
        if parameters.keys() != {"action", *required} or any(not parameters[key].strip() for key in required):
            return False, "Provide only the fields required for the selected sticker operation."
        if len(parameters.get("name", "").strip()) > 80:
            return False, "Sticker names may contain up to 80 characters."
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        operation = context.services.manage_stickers
        if operation is None:
            return ToolResult(
                success=False, error="An active chat session is required.",
                error_code=ToolErrorCode.MISSING_VALUE.value,
            )
        try:
            return ToolResult(success=True, data=await operation())
        except ValueError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.INVALID_PARAMETERS.value)
        except OSError:
            return ToolResult(
                success=False, error="Sticker storage is unavailable.", error_code=ToolErrorCode.EXECUTION_ERROR.value,
            )
