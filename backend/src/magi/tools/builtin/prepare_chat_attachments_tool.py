"""Builtin tool for importing local files into managed chat attachments."""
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


class PrepareChatAttachmentsTool(CapabilityTool):
    """Import local files into managed chat attachments for the active turn."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="prepare_chat_attachments",
            description="Import local files into managed chat attachments for the current chat turn.",
            category="chat",
            effect_class="local_write",
            effect_replay_policy="reconcilable",
            parameters=[
                ToolParameter(
                    name="file_paths",
                    type=ParameterType.ARRAY,
                    required=True,
                    array_item_type=ParameterType.STRING,
                    description="Absolute local file paths to import as chat attachments.",
                ),
            ],
        )

    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return False, error
        if parameters.keys() != {"file_paths"} or not parameters["file_paths"]:
            return False, "Provide a nonempty file_paths array only."
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        prepare = context.services.prepare_attachments
        if prepare is None:
            return ToolResult(
                success=False, error="An active chat turn is required.",
                error_code=ToolErrorCode.MISSING_VALUE.value,
            )
        try:
            attachments = await prepare()
        except PermissionError:
            return ToolResult(
                success=False, error="Attachment access was withdrawn.",
                error_code=ToolErrorCode.ACCESS_DENIED.value,
            )
        except ValueError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.INVALID_PATH.value)
        except OSError:
            return ToolResult(
                success=False, error="Could not import the requested attachment.",
                error_code=ToolErrorCode.READ_ERROR.value,
            )
        return ToolResult(
            success=True,
            data={
                "chat_attachments": attachments,
                "summary": f"Prepared {len(attachments)} chat attachment(s).",
            },
        )
