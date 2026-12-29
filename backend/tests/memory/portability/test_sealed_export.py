"""Exercise sealed visibility against real snapshots and ZIP members."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import zipfile

import pytest

from magi.memory.portability.errors import MemoryPortabilityError
from magi.memory.portability.export import build_readable_export
from magi.memory.portability.storage import create_memory_snapshot, discard_snapshot
from magi.utils.runtime import RuntimePaths

from .test_export_contract import (
    _FakeUnifiedMemory,
    _migrate_memory_databases,
    _seed_archive,
    _seed_public_memory_contract,
)


@pytest.mark.asyncio
async def test_readable_export_omits_sealed_events_notes_payloads_and_unverified_derivatives(
    tmp_path: Path,
) -> None:
    paths = RuntimePaths(tmp_path / "runtime")
    _migrate_memory_databases(paths)
    _seed_public_memory_contract(paths)
    archive_dir = paths.memory_dir / "archive"
    _seed_archive(archive_dir)
    with sqlite3.connect(paths.memory_db_path) as connection:
        connection.executemany(
            """INSERT INTO manual_entries(entry_id,event_at,created_at,body,l1_event_id)
               VALUES(?,10,10,?,?)""",
            [("entry-1", "text to keep out", "event-1"), ("entry-2", "permitted note", "event-2")],
        )
        connection.executemany(
            """INSERT INTO timeline_seals(seal_id,owner_id,event_id,entry_id,session_id,turn_id)
               VALUES(?,'user-1',?,?,?,?)""",
            [
                ("a" * 32, "event-1", "entry-1", None, None),
                ("b" * 32, "archived-event-1", None, None, None),
                ("c" * 32, "question", None, "session-1", "turn-private"),
            ],
        )
    with sqlite3.connect(paths.l1_memory_db_path) as connection:
        connection.executemany(
            """INSERT INTO fact_events(event_id,timestamp,created_at,event_type,source,source_item_id,
               memory_domain,cognition_eligible,retention_class,session_id,turn_id,session_seq,user_id,
               content,author_type,content_type,importance_score,evidence_status,evidence_class,
               evidence_rule_version,l1_retrieval_scope)
               VALUES (?,10,11,'AIResponse','chat',?,1,1,3,'session-1',?,?,'user-1',?,1,1,0.8,2,2,6,2)""",
            [
                ("answer", "reply-1", "turn-private", 2, "private reply"),
                ("other", "reply-2", "turn-public", 3, "other reply"),
            ],
        )
    snapshot = await create_memory_snapshot(
        runtime_paths=paths,
        archive_dir=archive_dir,
        unified_memory=_FakeUnifiedMemory(),
        include_l0=True,
        include_vault=False,
    )
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    try:
        output, manifest = build_readable_export(
            snapshot=snapshot,
            output_directory=output_dir,
            include_l0=True,
            live_memory=paths.memory_db_path,
        )
        assert manifest["selection"] == "unsealed_originals"
        assert not manifest["includes_l0"]
        assert manifest["source_counts"]["manual_entries"] == 1
        assert manifest["source_counts"]["l1_events"] == 1
        with zipfile.ZipFile(output) as archive:
            payload = b"\n".join(archive.read(name) for name in archive.namelist())
            for phrase in (
                b"hello memory",
                b"full source text",
                b"archived public content",
                b"text to keep out",
                b"private reply",
                b"remember the export",
                b"Alice wrote",
            ):
                assert phrase not in payload
            assert b"permitted note" in payload and b"other reply" in payload
            assert b"Sealed records" in archive.read("README.txt")
        with sqlite3.connect(paths.memory_db_path) as db:
            db.execute("DELETE FROM timeline_seals")
        with pytest.raises(MemoryPortabilityError, match="visibility changed"):
            build_readable_export(
                snapshot=snapshot,
                output_directory=output_dir,
                include_l0=True,
                live_memory=paths.memory_db_path,
            )
        assert list(output_dir.iterdir()) == [output]
    finally:
        discard_snapshot(snapshot)
