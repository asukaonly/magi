"""Read bounded byte ranges without splitting encoded characters."""

import asyncio
import codecs
import os
import stat
from dataclasses import dataclass
from typing import Any

from magi_plugin_sdk.workspace_cache import file_version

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
from ._read_constraint import record_read_in_session

_PAGE_BYTES = 16 * 1024
# These encodings can restart at a character boundary without decoder state.
_ENCODINGS = frozenset({
    "utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32", "utf-32-le",
    "utf-32-be", "ascii", "iso8859-1", "cp1252", "gb18030", "gbk", "big5", "shift_jis",
})


@dataclass(frozen=True)
class _ReadRequest:
    file_path: str
    encoding: str
    offset: int
    limit: int


def _file_read_parameters() -> list[ToolParameter]:
    return [
        ToolParameter(
            name="path",
            type=ParameterType.STRING,
            description="File path",
            required=True,
        ),
        ToolParameter(
            name="encoding",
            type=ParameterType.STRING,
            description="Seekable text encoding. Use the same encoding for each page.",
            required=False,
            default="utf-8",
        ),
        ToolParameter(
            name="offset",
            type=ParameterType.INTEGER,
            description="Start byte offset. Use next_offset from the previous page.",
            required=False,
            default=0,
            min_value=0,
        ),
        ToolParameter(
            name="limit",
            type=ParameterType.INTEGER,
            description=f"Byte target, capped at {_PAGE_BYTES}. Reads at least one complete character.",
            required=False,
            default=_PAGE_BYTES,
            min_value=1,
        ),
    ]


def _file_read_examples() -> list[dict[str, Any]]:
    return [
        {
            "input": {"path": "/tmp/test.txt"},
            "output": "Read the first page",
        },
        {
            "input": {"path": "config.json", "limit": 1024},
            "output": "Reads first 1KB of file",
        },
    ]


def _file_read_metadata() -> dict[str, Any]:
    return {
        "task_intents": [
            "trace_implementation",
            "verify_source_claim",
            "inspect_config",
        ],
        "domains": ["codebase", "config"],
        "operations": ["verify", "inspect"],
        "query_shapes": ["exact_path", "focused_slice"],
        "followed_by": [],
        "avoid_task_intents": [
            "research_external",
            "clarify_requirement",
            "recall_context",
        ],
        "requires_known_target": True,
        "cost": "medium",
        "tool_hint": (
            "Use after glob or grep has narrowed the target; best for "
            "confirming the controlling code path or verifying a concrete "
            "claim from source."
        ),
    }


def _read_request(
    parameters: dict[str, Any],
    context: ToolExecutionContext,
) -> _ReadRequest:
    return _ReadRequest(
        file_path=resolve_path_from_workspace(
            parameters.get("path"),
            workspace=context.workspace,
            default=".",
        ),
        encoding=parameters.get("encoding", "utf-8"),
        offset=parameters.get("offset", 0),
        limit=parameters.get("limit", _PAGE_BYTES),
    )


def _error_result(error: str, error_code: ToolErrorCode) -> ToolResult:
    return ToolResult(success=False, error=error, error_code=error_code.value)


def _decode_page(raw: bytes, *, encoding: str, limit: int, at_end: bool) -> tuple[str, bytes]:
    """Decode complete code points. Only the first one may exceed the byte target."""
    decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
    end = min(len(raw), limit)
    text = decoder.decode(raw[:end], final=at_end and end == len(raw))
    while not text and end < len(raw):
        end += 1
        text = decoder.decode(raw[end - 1:end], final=at_end and end == len(raw))
    pending, _ = decoder.getstate()
    consumed = raw[:end - len(pending)]
    if text.encode(encoding) != consumed or (raw and not text):
        raise UnicodeError("Input is not byte-preserving in this encoding")
    return text, consumed


def _page_encoding(encoding: str, prefix: bytes) -> tuple[str, int]:
    """Resolve the initial byte order once per descriptor, including later seeks."""
    name = codecs.lookup(encoding).name
    if name not in _ENCODINGS:
        raise LookupError("A seekable text encoding is required")
    if name == "utf-8-sig":
        return "utf-8", 3 if prefix.startswith(codecs.BOM_UTF8) else 0
    if name in {"utf-16", "utf-32"}:
        markers = (
            (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
            if name == "utf-16" else (codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)
        )
        for order, marker in zip(("le", "be"), markers, strict=True):
            if prefix.startswith(marker):
                return f"{name}-{order}", len(marker)
        if prefix:
            raise UnicodeError("Missing byte-order mark")
        return name + "-le", 0
    return name, 0


class FileReadTool(Tool):
    """Read text pages and record the exact bytes inspected in this session."""

    def _init_schema(self) -> None:
        """initialize Schema"""
        self.schema = ToolSchema(
            name="file_read",
            description="Read one text page. Continue with next_offset until is_complete.",
            category="file",
            version="1.0.0",
            author="Magi Team",
            parameters=_file_read_parameters(),
            examples=_file_read_examples(),
            timeout=10,
            retry_on_failure=False,
            dangerous=False,
            effect_replay_policy="read_only",
            tags=["file", "read", "io"],
            metadata=_file_read_metadata(),
        )

    async def execute(
        self, parameters: dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        """Read a bounded page, even when no limit was specified."""
        request = _read_request(parameters, context)
        if type(request.offset) is not int or request.offset < 0 or type(request.limit) is not int or request.limit < 1:
            return _error_result("Expected offset >= 0 and limit >= 1", ToolErrorCode.INVALID_PARAMETERS)
        try:
            return await asyncio.to_thread(self._read_page, request, context)
        except FileNotFoundError:
            return _error_result(f"File not found: {request.file_path}", ToolErrorCode.FILE_NOT_FOUND)
        except IsADirectoryError:
            return _error_result("Expected a regular file", ToolErrorCode.NOT_A_FILE)
        except PermissionError:
            return _error_result("Permission denied reading file", ToolErrorCode.PERMISSION_DENIED)
        except (UnicodeError, LookupError):
            return _error_result(
                "Cannot decode this range. Verify the encoding and use offset=0 or the previous next_offset.",
                ToolErrorCode.DECODE_ERROR,
            )
        except OSError as exc:
            return _error_result(str(exc), ToolErrorCode.READ_ERROR)

    @staticmethod
    def _read_page(request: _ReadRequest, context: ToolExecutionContext) -> ToolResult:
        if not stat.S_ISREG(os.stat(request.file_path).st_mode):
            return _error_result("Expected a regular file", ToolErrorCode.NOT_A_FILE)
        with open(request.file_path, "rb") as handle:
            observed = os.fstat(handle.fileno())
            total = observed.st_size
            if request.offset > total:
                return _error_result(f"Offset exceeds {total} bytes", ToolErrorCode.OFFSET_OUT_OF_RANGE)
            encoding, bom = _page_encoding(request.encoding, handle.read(4))
            if 0 < request.offset < bom:
                return _error_result("Start at offset=0", ToolErrorCode.OFFSET_OUT_OF_RANGE)
            start = max(request.offset, bom)
            handle.seek(start)
            limit = min(request.limit, _PAGE_BYTES)
            raw = handle.read(max(4, limit))
            text, consumed = _decode_page(
                raw, encoding=encoding, limit=limit, at_end=start + len(raw) == total,
            )
            version = file_version(observed)
            if (
                file_version(os.fstat(handle.fileno())) != version
                or file_version(os.stat(request.file_path)) != version
                or (not consumed and start < total)
            ):
                return _error_result("File changed during read. Restart at offset=0.", ToolErrorCode.READ_ERROR)
        end = start + len(consumed)
        if consumed or not total:
            record_read_in_session(
                context, request.file_path, offset=start, data=consumed, observed=observed,
            )
        return ToolResult(success=True, data={
            "path": request.file_path, "content": text, "encoding": encoding,
            "offset": request.offset, "content_offset": start, "size": end - request.offset,
            "total_size": total, "version": version, "is_complete": end == total,
            "next_offset": end if end < total else None,
        })
