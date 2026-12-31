"""Ordered, byte-bounded history transfer over the worker's pull protocol."""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any

from .history_imports import (
    MAX_HISTORY_IMPORT_CONTENT_LENGTH,
    MAX_HISTORY_IMPORT_RECORDS_PER_SOURCE,
    MAX_HISTORY_IMPORT_SOURCES,
    MAX_HISTORY_IMPORT_TOTAL_CONTENT_CHARS,
    MAX_HISTORY_IMPORT_TOTAL_RECORDS,
    HistoryImportEmptyError,
    HistoryImportLimitError,
    HistoryImportParseResult,
    HistoryImportRecord,
    HistoryImportSource,
)
from .i18n import language_context
from .transport import MAX_FRAME_BYTES, ProtocolError

# A single legal record can exceed a frame after JSON escaping. Bound the
# incomplete line independently of the transport and the aggregate text limit.
_MAX_LINE_BYTES = 6 * MAX_HISTORY_IMPORT_CONTENT_LENGTH + 64 * 1024
_MAX_TRANSFER_BYTES = 320 * 1024 * 1024


def _lines(result: HistoryImportParseResult) -> Iterator[bytes]:
    """Write counts followed by source headers and their individual records."""
    yield (
        json.dumps(
            {"sources": len(result.sources), "warnings": result.warnings},
            ensure_ascii=False,
        ).encode()
        + b"\n"
    )
    for source in result.sources:
        header = source.model_dump(exclude={"records"})
        header["records"] = len(source.records)
        yield json.dumps(header, ensure_ascii=False).encode() + b"\n"
        for record in source.records:
            yield record.model_dump_json().encode() + b"\n"


async def stream_history_import(
    parse: Callable[..., Any],
    request: dict[str, Any],
) -> AsyncIterator[dict[str, Any]]:
    """Execute on first pull so cancellation can always close the result owner."""
    # Leave room for the typed response envelope and base64 expansion.
    frame_limit = request["frame_limit"]
    if not 1024 <= frame_limit <= MAX_FRAME_BYTES:
        raise ProtocolError("Invalid history stream frame limit")
    chunk_size = (frame_limit - 512) // 4 * 3
    digest = hashlib.sha256()
    total = sequence = 0
    pending = bytearray()
    try:
        with language_context(request["language"]):
            result = parse(request["paths"], **request["options"])
            if inspect.isawaitable(result):
                result = await result
        if not isinstance(result, HistoryImportParseResult):
            raise ProtocolError("Invalid history importer output")
        for line in _lines(result):
            total += len(line)
            if len(line) > _MAX_LINE_BYTES or total > _MAX_TRANSFER_BYTES:
                raise HistoryImportLimitError
            digest.update(line)
            pending.extend(line)
            while len(pending) >= chunk_size:
                yield {"sequence": sequence, "data": bytes(pending[:chunk_size])}
                del pending[:chunk_size]
                sequence += 1
        if pending:
            yield {"sequence": sequence, "data": bytes(pending)}
            sequence += 1
        yield {"sequence": sequence, "digest": digest.hexdigest()}
    except HistoryImportLimitError:
        yield {"sequence": sequence, "error": "limit"}
    except HistoryImportEmptyError:
        yield {"sequence": sequence, "error": "empty"}


async def _verified_lines(chunks: AsyncIterator[Any]) -> AsyncIterator[bytes]:
    digest = hashlib.sha256()
    pending = bytearray()
    total = sequence = 0
    complete = False
    async for chunk in chunks:
        if (
            complete
            or not isinstance(chunk, dict)
            or not isinstance(chunk.get("sequence"), int)
            or isinstance(chunk["sequence"], bool)
            or chunk["sequence"] != sequence
        ):
            raise ProtocolError("Unexpected history stream sequence")
        sequence += 1
        if chunk.get("error") == "limit":
            raise HistoryImportLimitError
        if chunk.get("error") == "empty":
            raise HistoryImportEmptyError
        if set(chunk) == {"sequence", "digest"}:
            if pending or chunk["digest"] != digest.hexdigest():
                raise ProtocolError("Incomplete or corrupt history stream")
            complete = True
            continue
        data = chunk.get("data")
        if (
            set(chunk) != {"sequence", "data"}
            or not isinstance(data, bytes)
            or not data
        ):
            raise ProtocolError("Invalid history stream data")
        total += len(data)
        if total > _MAX_TRANSFER_BYTES:
            raise HistoryImportLimitError
        digest.update(data)
        start = 0
        while True:
            end = data.find(b"\n", start)
            if end < 0:
                pending.extend(data[start:])
                if len(pending) >= _MAX_LINE_BYTES:
                    raise HistoryImportLimitError
                break
            if len(pending) + end - start >= _MAX_LINE_BYTES:
                raise HistoryImportLimitError
            yield bytes(pending) + data[start:end]
            pending.clear()
            start = end + 1
    if not complete:
        raise ProtocolError("Missing history stream trailer")


async def _header(
    lines: AsyncIterator[bytes],
    field: str,
    maximum: int,
) -> tuple[int, dict[str, Any]]:
    meta = json.loads(await anext(lines))
    if (
        not isinstance(meta, dict)
        or not isinstance(meta.get(field), int)
        or isinstance(meta[field], bool)
        or meta[field] < 1
    ):
        raise ProtocolError("Invalid history stream count")
    count = meta.pop(field)
    if count > maximum:
        raise HistoryImportLimitError
    return count, meta


async def receive_history_import(
    chunks: AsyncIterator[Any],
) -> HistoryImportParseResult:
    """Return validated, complete sources only after verifying stream termination."""
    lines = _verified_lines(chunks)
    total_records = total_chars = 0
    sources = []
    try:
        count, header = await _header(lines, "sources", MAX_HISTORY_IMPORT_SOURCES)
        for _ in range(count):
            size, meta = await _header(
                lines, "records", MAX_HISTORY_IMPORT_RECORDS_PER_SOURCE
            )
            total_records += size
            if total_records > MAX_HISTORY_IMPORT_TOTAL_RECORDS:
                raise HistoryImportLimitError
            records = []
            for _ in range(size):
                record = HistoryImportRecord.model_validate_json(await anext(lines))
                total_chars += len(record.content)
                if total_chars > MAX_HISTORY_IMPORT_TOTAL_CONTENT_CHARS:
                    raise HistoryImportLimitError
                records.append(record)
            sources.append(HistoryImportSource(records=records, **meta))
        if await anext(lines, None) is not None:
            raise ProtocolError("Unexpected additional history data")
        return HistoryImportParseResult(sources=sources, **header)
    except StopAsyncIteration as exc:
        raise ProtocolError("Truncated history result") from exc
