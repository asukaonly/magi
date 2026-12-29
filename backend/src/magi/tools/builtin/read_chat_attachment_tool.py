"""Builtin tool for reading managed chat attachments by attachment id."""

from __future__ import annotations

from typing import Any

from magi_plugin_sdk.storage_models.chat_asset_keys import normalize_chat_asset_component
from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.tools import (
    ParameterType,
    ToolErrorCode,
    ToolParameter,
    ToolResult,
    ToolSchema,
)

DEFAULT_ATTACHMENT_READ_LIMIT = 24_000
MAX_ATTACHMENT_READ_LIMIT = 120_000


class ReadChatAttachmentTool(CapabilityTool):
    """Read a previously attached managed chat file for the active session."""

    def _init_schema(self) -> None:
        self.schema = ToolSchema(
            name="read_chat_attachment",
            description=(
                "Read one managed chat attachment by attachment_id or list older references by before token. "
                "Use this when the user asks about an earlier uploaded or generated chat attachment, "
                "such as a PDF report, text file, or image. Prefer file_read for explicit filesystem paths."
            ),
            category="chat",
            parameters=[
                ToolParameter(
                    name="action", type=ParameterType.STRING, enum=["read", "list"], default="read",
                    description="Read one file, or list the current session's attachment references.",
                ),
                ToolParameter(
                    name="before", type=ParameterType.STRING,
                    description="For list only. Copy the continuation from the manifest or next_before. Omit for newest.",
                ),
                ToolParameter(
                    name="attachment_id",
                    type=ParameterType.STRING,
                    description="Attachment id from the session attachment references.",
                ),
                ToolParameter(
                    name="offset",
                    type=ParameterType.INTEGER,
                    required=False,
                    default=0,
                    min_value=0,
                    description="Character offset for text-like attachments.",
                ),
                ToolParameter(
                    name="limit",
                    type=ParameterType.INTEGER,
                    required=False,
                    default=DEFAULT_ATTACHMENT_READ_LIMIT,
                    min_value=1, max_value=MAX_ATTACHMENT_READ_LIMIT,
                    description="Maximum characters to return for text-like attachments.",
                ),
            ],
            timeout=20,
            dangerous=False,
            effect_class="read_only",
            effect_replay_policy="read_only",
            tags=["chat", "attachment", "read"],
            metadata={
                "search_terms": ["聊天附件", "上传文件", "会话附件"],
                "task_intents": [
                    "inspect_attachment",
                    "recall_context",
                    "answer_from_uploaded_file",
                ],
                "domains": ["chat", "attachments"],
                "operations": ["read", "inspect"],
                "query_shapes": ["attachment_id", "followup_reference"],
                "tool_hint": (
                    "Use for previously uploaded/generated chat attachments referenced by attachment_id. "
                    "Use file_read instead when the user gives a concrete filesystem path."
                ),
            },
        )


    async def validate_parameters(self, parameters: dict[str, Any]) -> tuple[bool, str | None]:
        valid, error = await super().validate_parameters(parameters)
        if not valid:
            return False, error
        if parameters.get("action") == "list":
            if parameters.keys() - {"action", "before"}:
                return False, "List accepts only an optional before token."
            return True, None
        if parameters.keys() - {"action", "attachment_id", "offset", "limit"}:
            return False, "Read accepts only an attachment ID, offset and limit."
        if any(isinstance(parameters.get(key), bool) for key in ("offset", "limit")):
            return False, "Offset and limit must be integers."
        try:
            normalize_chat_asset_component(parameters.get("attachment_id"), label="attachment_id")
        except ValueError as exc:
            return False, str(exc)
        return True, None

    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        if parameters.get("action") == "list":
            listing = context.services.list_attachments
            if listing is None:
                return ToolResult(
                    success=False, error="Chat history is unavailable.", error_code=ToolErrorCode.POLICY_BLOCKED.value,
                )
            try:
                return ToolResult(success=True, data=await listing())
            except ValueError:
                return ToolResult(
                    success=False, error="Invalid attachment continuation. List again without a token.",
                    error_code=ToolErrorCode.INVALID_PARAMETERS.value,
                )

        read = context.services.read_attachment
        if read is None:
            return ToolResult(
                success=False, error="Chat access with a user_id and session_id is required.",
                error_code=ToolErrorCode.POLICY_BLOCKED.value,
            )
        try:
            page = await read()
        except FileNotFoundError:
            return ToolResult(
                success=False, error="Attachment not found.", error_code=ToolErrorCode.FILE_NOT_FOUND.value,
            )
        except ValueError:
            return ToolResult(
                success=False, error="Invalid attachment identifier or page offset.",
                error_code=ToolErrorCode.INVALID_PARAMETERS.value,
            )
        if page.metadata.get("kind") == "image":
            return ToolResult(
                success=True, data={
                    "attachment": page.metadata, "content_kind": "image", "readable_text": False,
                    "summary": "Image attachment metadata is available. Use a vision-capable turn to inspect pixels.",
                },
            )
        if page.text is None:
            return ToolResult(
                success=False, error="Attachment content is not readable as text.",
                error_code=ToolErrorCode.READ_ERROR.value,
                data={"attachment": page.metadata, "parse_status": page.parse_status},
            )
        returned = len(page.text)
        end = page.offset + returned
        at_end = end >= page.total_chars
        return ToolResult(
            success=True,
            data={
                "attachment": page.metadata, "content_kind": "text", "text": page.text,
                "offset": page.offset, "limit": page.limit, "returned_chars": returned,
                "total_chars": page.total_chars, "version": page.version,
                "is_complete": at_end, "next_offset": None if at_end else end,
                "source_truncated": page.source_truncated, "parse_status": page.parse_status,
                "page_count": page.page_count,
                "summary": _summary_for_text_read(
                    page.metadata, returned, page.total_chars, at_end and not page.source_truncated,
                ),
            },
        )


def _summary_for_text_read(
    metadata: dict[str, Any],
    returned_chars: int,
    total_chars: int,
    is_complete: bool,
) -> str:
    name = str(metadata.get("original_name") or "attachment").strip() or "attachment"
    state = "complete" if is_complete else "partial"
    return f"Read {returned_chars} of {total_chars} character(s) from {name} ({state})."
