"""
File edit tool - performs precise string replacement in files.
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Any

from ...utils.path_utils import resolve_path_from_workspace
from ..schema import (
    ParameterType,
    Tool,
    ToolErrorCode,
    ToolExecutionContext,
    ToolParameter,
    ToolResult,
    ToolSchema,
)
from ._file_mutation import FileConflict, FileRevision, publish_change, rejected

# Maximum file size to edit (10MB)
MAX_FILE_SIZE = 10 * 1024 * 1024


@dataclass(frozen=True)
class _EditRequest:
    file_path: str
    old_string: str
    new_string: str
    replace_all: bool
    encoding: str


_NEWLINE = re.compile(r"\r\n|\r|\n")


def _replace_exact(source: bytes, request: _EditRequest) -> tuple[bytes, dict[str, Any]]:
    """Match contiguous original spans, preserving all surrounding bytes and local line endings."""
    text = source.decode(request.encoding)
    if text.encode(request.encoding) != source:
        raise FileConflict("The selected encoding cannot preserve the file's original bytes")
    if not request.old_string:
        raise FileConflict("old_string cannot be empty")
    parts = _NEWLINE.split(request.old_string)
    line_break = r"(?:\r\n|\r(?!\n)|(?<!\r)\n)"
    pattern = re.compile(line_break.join(re.escape(part) for part in parts))
    first = pattern.search(text)
    if first is None:
        raise FileConflict("Text not found. Read the exact contiguous source before editing.")
    if not request.replace_all and pattern.search(text, first.start() + 1):
        raise FileConflict("Multiple occurrences. Provide unique text or use replace_all=true.")

    lines: list[int | str] = []
    replacement = _NEWLINE.split(request.new_string)
    default_break = _NEWLINE.search(text)

    def substitute(match: re.Match[str]) -> str:
        if len(lines) < 10:
            lines.append(1 + sum(1 for _ in _NEWLINE.finditer(text, 0, match.start())))
        elif len(lines) == 10:
            lines.append("...")
        if len(replacement) == 1:
            return replacement[0]
        separators = _NEWLINE.findall(match.group())
        local = _NEWLINE.search(text, match.end()) or default_break
        fallback = separators[-1] if separators else (local.group() if local else "\n")
        return replacement[0] + "".join(
            (separators[index] if index < len(separators) else fallback) + part
            for index, part in enumerate(replacement[1:])
        )

    result, count = pattern.subn(substitute, text, count=0 if request.replace_all else 1)
    return result.encode(request.encoding), {"replacements": count, "matched_lines": lines}


def _file_edit_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="path",
            type=ParameterType.STRING,
            description="The absolute path to the file to edit",
            required=True,
        ),
        ToolParameter(
            name="old_string",
            type=ParameterType.STRING,
            description=(
                "The text to replace. Must match exactly and be unique "
                "in the file (unless replace_all is true)"
            ),
            required=True,
        ),
        ToolParameter(
            name="new_string",
            type=ParameterType.STRING,
            description=("The text to replace with. Use empty string to delete the old_string"),
            required=True,
        ),
        ToolParameter(
            name="replace_all",
            type=ParameterType.BOOLEAN,
            description=(
                "Replace all occurrences of old_string. Default is false, "
                "which requires old_string to be unique"
            ),
            required=False,
            default=False,
        ),
        ToolParameter(
            name="encoding",
            type=ParameterType.STRING,
            description="File encoding",
            required=False,
            default="utf-8",
        ),
    ]


def _file_edit_examples() -> list[dict[str, Any]]:
    return [
        {
            "input": {
                "path": "/app/config.py",
                "old_string": "DEBUG = False",
                "new_string": "DEBUG = True",
            },
            "output": "Replaces the DEBUG setting in config.py",
        },
        {
            "input": {
                "path": "/app/main.py",
                "old_string": "old_function_name",
                "new_string": "new_function_name",
                "replace_all": True,
            },
            "output": "Renames function throughout the file",
        },
        {
            "input": {
                "path": "/app/temp.txt",
                "old_string": "line to remove\n",
                "new_string": "",
            },
            "output": "Deletes the specified line from the file",
        },
    ]


def _file_edit_metadata() -> dict[str, Any]:
    return {
        "task_intents": ["apply_change"],
        "domains": ["codebase", "config"],
        "operations": ["edit"],
        "query_shapes": ["targeted_patch", "exact_replacement"],
        "followed_by": ["file_read"],
        "avoid_task_intents": [
            "explore_codebase",
            "research_external",
            "clarify_requirement",
            "recall_context",
        ],
        "requires_known_target": True,
        "cost": "medium",
        "tool_hint": (
            "Use after reading the target slice and confirming the exact "
            "replacement; best for surgical in-place edits."
        ),
    }


def _edit_request(parameters: dict[str, Any], context: ToolExecutionContext) -> _EditRequest:
    return _EditRequest(
        file_path=resolve_path_from_workspace(parameters["path"], workspace=context.workspace),
        old_string=parameters["old_string"],
        new_string=parameters["new_string"],
        replace_all=parameters.get("replace_all", False),
        encoding=parameters.get("encoding", "utf-8"),
    )


class FileEditTool(Tool):
    """
    File edit tool

    Performs precise string replacement in files with atomic writes and file locking.
    """

    def _init_schema(self) -> None:
        """Initialize schema"""
        self.schema = ToolSchema(
            name="file_edit",
            description="Edit file by replacing specific text. Use this for making targeted changes to files. The file must have been read with file_read in this session before editing.",
            category="file",
            version="1.1.0",
            author="Magi Team",
            parameters=_file_edit_parameters(),
            examples=_file_edit_examples(),
            timeout=10,
            retry_on_failure=False,
            dangerous=True,  # Editing files is a dangerous operation
            effect_class="local_write",
            effect_replay_policy="reconcilable",
            tags=["file", "edit", "io"],
            metadata=_file_edit_metadata(),
        )

    async def execute(
        self, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult:
        """Replace the requested original ranges after checking their file revision."""
        request = _edit_request(parameters, context)
        try:
            revision = await asyncio.to_thread(
                FileRevision.capture, Path(request.file_path), context=context, require_read=True,
                size_limit=MAX_FILE_SIZE,
            )
            data, details = await asyncio.to_thread(_replace_exact, revision.source or b"", request)
            return await publish_change(context, revision, data, op="replace", details=details)
        except FileNotFoundError:
            return rejected(f"File not found: {request.file_path}", ToolErrorCode.FILE_NOT_FOUND)
        except IsADirectoryError:
            return rejected(f"Path is not a file: {request.file_path}", ToolErrorCode.NOT_A_FILE)
        except PermissionError:
            return rejected(f"Permission denied editing file: {request.file_path}", ToolErrorCode.PERMISSION_DENIED)
        except (UnicodeError, LookupError) as exc:
            return rejected(str(exc), ToolErrorCode.DECODE_ERROR)
        except FileConflict as exc:
            return rejected(str(exc))
        except OSError as exc:
            return ToolResult(success=False, error=str(exc), error_code=ToolErrorCode.WRITE_ERROR.value)
