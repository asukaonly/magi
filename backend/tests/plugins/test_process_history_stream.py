"""History importer adapters transfer a complete archive through a real worker."""

import asyncio
from pathlib import Path

import pytest

from magi_plugin_sdk.history_imports import HistoryImportEmptyError, HistoryImportLimitError
from magi_plugin_sdk.transport import ProtocolError, pack
from magi.plugins.process_runtime import ProcessLimits, ProcessPluginProxy
import test_process_runtime

plugin_setup = test_process_runtime.plugin_setup


IMPORTER = r"""
from magi_plugin_sdk.history_imports import (
    HistoryImportEmptyError, HistoryImportLimitError, HistoryImporterSpec,
    HistoryImportParseResult, HistoryImportSource, HistoryImportRecord,
)

class Archive:
    async def parse(self, paths, *, start_month=None, end_month=None):
        name = paths[0].name
        if name == "empty":
            raise HistoryImportEmptyError
        if name == "limit":
            raise HistoryImportLimitError
        if name == "slow":
            await asyncio.sleep(10)
        sources = []
        for month in (start_month, end_month):
            if not month:
                continue
            records = [HistoryImportRecord(
                message_key=f"m{i}", source_order=i, speaker_id="sender", speaker_name="名片",
                parent_message_key=f"m{i-1}" if i else None,
                content=("\x01"*1000000 if i == 100 else f"手紙-{i}"),
            ) for i in range(10000 if name == "large" else 1)]
            sources.append(HistoryImportSource(
                source_id=month, session_key=month, source_name=month, records=records, warnings=[month]
            ))
        return HistoryImportParseResult(sources=sources, warnings=[name])

def _importers(self):
    spec = HistoryImporterSpec(importer_id="fixture", display_name="Archive",
                               accepted_extensions=["json"], format_version="1")
    return [(spec.importer_id, Archive(), spec)]
TestPlugin.get_history_importers = _importers
"""


@pytest.fixture
def importer_proxy(plugin_setup):
    manifest, _, _ = plugin_setup
    Path(manifest.plugin_dir, "plugin.py").write_text(
        test_process_runtime.PLUGIN + IMPORTER, encoding="utf-8"
    )
    owner = ProcessPluginProxy(*plugin_setup, limits=ProcessLimits(max_frame_bytes=512 * 1024))
    try:
        yield owner
    finally:
        owner._terminate()


@pytest.mark.asyncio
async def test_multi_frame_import_on_parser_worker_loop(importer_proxy):
    _, importer, _ = importer_proxy.get_history_importers()[0]

    def parse():
        return asyncio.run(
            importer.parse(
                [Path("large")],
                start_month="2025-04",
                end_month="2025-09",
            )
        )

    result = await asyncio.to_thread(parse)
    assert result.warnings == ["large"]
    assert [s.source_id for s in result.sources] == ["2025-04", "2025-09"]
    for source in result.sources:
        assert source.warnings == [source.source_id]
        assert len(source.records) == 10_000
        assert source.records[100].content == "\x01" * 1_000_000
        assert source.records[-1].content == "手紙-9999"
        assert source.records[-1].parent_message_key == "m9998"
    with pytest.raises(ProtocolError, match="byte limit"):
        pack({"result": result})
    assert importer_proxy.diagnostics["pending"] == 0


@pytest.mark.asyncio
async def test_import_errors_and_cancellation_leave_no_open_stream(importer_proxy):
    _, importer, _ = importer_proxy.get_history_importers()[0]
    for name, error in (("limit", HistoryImportLimitError), ("empty", HistoryImportEmptyError)):
        with pytest.raises(error):
            await importer.parse([Path(name)])
    with pytest.raises(asyncio.TimeoutError):
        await asyncio.wait_for(importer.parse([Path("slow")]), timeout=0.2)
    result = await importer.parse([Path("next")], start_month="2025-02")
    assert result.sources[0].records[0].content == "手紙-0"
    assert importer_proxy.diagnostics["pending"] == 0
