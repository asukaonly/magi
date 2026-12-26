"""
File write tool
"""

import asyncio
from pathlib import Path
from dataclasses import dataclass
from typing import Dict, Any

from ..schema import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from ...utils.path_utils import resolve_path_from_workspace
from ._file_mutation import FileConflict, FileRevision, publish_change, rejected


@dataclass(frozen=True)
class _FileWriteRequest:
    path: str
    content: str
    encoding: str
    mode: str
    create_dirs: bool


class FileWriteTool(Tool):
    """
    File write tool

    Writes content to files
    """

    def _init_schema(self) -> None:
        """initialize Schema"""
        self.schema = _build_file_write_schema()

    async def execute(
        self, parameters: Dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        """Stage the intended bytes and return their verified content identity."""
        request = _parse_file_write_request(parameters)
        if request.mode not in {"overwrite", "append"}:
            return rejected("Unknown file write mode")
        path = Path(resolve_path_from_workspace(request.path, workspace=context.workspace))
        try:
            if request.create_dirs and not await context.is_cancelled():
                await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
            revision = await asyncio.to_thread(
                FileRevision.capture, path, context=context,
                require_read=request.mode == "overwrite", allow_create=True,
            )
            data = request.content.encode(request.encoding)
            if request.mode == "append" and revision.source:
                # Preserve an existing byte order mark only at the beginning of the file.
                signature = "".encode(request.encoding)
                data = revision.source + data.removeprefix(signature)
            written = len(data) - (len(revision.source or b"") if request.mode == "append" else 0)
            return await publish_change(
                context, revision, data, op="write" if request.mode == "overwrite" else None,
                details={"mode": request.mode, "encoding": request.encoding, "bytes_written": written},
            )
        except PermissionError:
            return rejected(f"Permission denied writing to file: {path}", ToolErrorCode.PERMISSION_DENIED)
        except IsADirectoryError:
            return rejected(f"Path is a directory: {path}", ToolErrorCode.IS_DIRECTORY)
        except (FileConflict, UnicodeError, LookupError) as exc:
            return rejected(str(exc))
        except OSError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.WRITE_ERROR.value)


def _build_file_write_schema() -> ToolSchema:
    return ToolSchema(
        name="file_write",
        description=(
            "Write file content. When overwriting an existing file, that file must "
            "have been read with file_read in this session first. Creating a new "
            "file or appending does not require a prior read."
        ),
        category="file",
        version="1.0.0",
        author="Magi Team",
        parameters=_file_write_parameters(),
        examples=_file_write_examples(),
        timeout=10,
        retry_on_failure=False,
        dangerous=True,
        effect_class="local_write",
        effect_replay_policy="reconcilable",
        tags=["file", "write", "io"],
        metadata=_file_write_metadata(),
    )


def _file_write_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="path",
            type=ParameterType.STRING,
            description="File path",
            required=True,
        ),
        ToolParameter(
            name="content",
            type=ParameterType.STRING,
            description="Content to write",
            required=True,
        ),
        ToolParameter(
            name="encoding",
            type=ParameterType.STRING,
            description="File encoding",
            required=False,
            default="utf-8",
        ),
        ToolParameter(
            name="mode",
            type=ParameterType.STRING,
            description="Write mode: overwrite=overwrite, append=append",
            required=False,
            default="overwrite",
            enum=["overwrite", "append"],
        ),
        ToolParameter(
            name="create_dirs",
            type=ParameterType.BOOLEAN,
            description="Whether to automatically create directories",
            required=False,
            default=False,
        ),
    ]


def _file_write_examples() -> list[dict[str, Any]]:
    return [
        {
            "input": {
                "path": "/tmp/test.txt",
                "content": "Hello, World!",
                "mode": "overwrite",
            },
            "output": "Creates file with content",
        },
        {
            "input": {
                "path": "log.txt",
                "content": "New log entry\n",
                "mode": "append",
            },
            "output": "Appends to existing file",
        },
    ]


def _file_write_metadata() -> dict[str, Any]:
    return {
        "task_intents": ["apply_change", "create_artifact"],
        "domains": ["codebase", "docs"],
        "operations": ["edit", "create"],
        "query_shapes": ["new_file", "full_rewrite"],
        "followed_by": [],
        "avoid_task_intents": [
            "explore_codebase",
            "trace_implementation",
            "research_external",
            "clarify_requirement",
            "recall_context",
        ],
        "requires_known_target": True,
        "cost": "medium",
        "tool_hint": (
            "Use to create a new file or rewrite full contents once the "
            "destination path and content are already settled; prefer file_edit "
            "for precise edits."
        ),
    }


def _parse_file_write_request(parameters: Dict[str, Any]) -> _FileWriteRequest:
    return _FileWriteRequest(
        path=parameters["path"],
        content=parameters["content"],
        encoding=parameters.get("encoding", "utf-8"),
        mode=parameters.get("mode", "overwrite"),
        create_dirs=parameters.get("create_dirs", False),
    )
