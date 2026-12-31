"""The history stream is all-or-nothing even when a peer drops a frame."""

import pytest

from magi_plugin_sdk import history_transport as transport
from magi_plugin_sdk.history_imports import (
    HistoryImportLimitError,
    HistoryImportParseResult,
    HistoryImportRecord,
    HistoryImportSource,
)
from magi_plugin_sdk.transport import ProtocolError, pack


async def _stream(parts):
    for part in parts:
        yield part


@pytest.fixture
def archive():
    records = [
        HistoryImportRecord(
            message_key=str(i),
            source_order=i,
            speaker_id="sender",
            speaker_name="昵称",
            content="你好\n世界🌍" * 100,
            parent_message_key=str(i - 1) if i else None,
        )
        for i in range(3)
    ]
    return HistoryImportParseResult(
        sources=[
            HistoryImportSource(
                session_key="one",
                source_id="one",
                source_name="one",
                records=records,
            )
        ]
    )


async def _parts(archive):
    request = {"paths": [], "language": None, "options": {}, "frame_limit": 1024}
    return [
        part
        async for part in transport.stream_history_import(
            lambda paths: archive, request
        )
    ]


@pytest.mark.asyncio
async def test_tiny_frames_preserve_newlines_and_split_codepoints(archive):
    parts = await _parts(archive)
    assert len(parts) > 3
    for part in parts:
        pack(
            {
                "id": "x" * 128,
                "kind": "response",
                "ok": True,
                "result": {"done": False, "item": part},
            },
            max_bytes=1024,
        )
    assert await transport.receive_history_import(_stream(parts)) == archive


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "fault", ["skipped", "duplicate", "bad_digest", "truncated", "extra"]
)
async def test_malformed_result_never_completes(archive, fault):
    parts = await _parts(archive)
    if fault == "skipped":
        del parts[1]
    elif fault == "duplicate":
        parts.insert(2, parts[1])
    elif fault == "bad_digest":
        parts[-1]["digest"] = "0" * 64
    elif fault == "truncated":
        parts.pop()
    else:
        parts.append(parts[-1])
    with pytest.raises(ProtocolError):
        await transport.receive_history_import(_stream(parts))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "budget",
    [
        "MAX_HISTORY_IMPORT_TOTAL_RECORDS",
        "MAX_HISTORY_IMPORT_TOTAL_CONTENT_CHARS",
        "_MAX_TRANSFER_BYTES",
        "_MAX_LINE_BYTES",
    ],
)
async def test_receiving_side_enforces_limits_independently(
    archive, monkeypatch, budget
):
    parts = await _parts(archive)
    monkeypatch.setattr(transport, budget, 1)
    with pytest.raises(HistoryImportLimitError):
        await transport.receive_history_import(_stream(parts))
