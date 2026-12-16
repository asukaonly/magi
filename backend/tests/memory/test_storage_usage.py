"""Footprint reporting must not mistake inactive local files for remote storage."""

import asyncio
from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from magi.bootstrap.memory_storage_usage import compose_memory_storage_usage
from magi.config.memory_models import MemorySettings, VectorStorageSettings
from magi.config.storage_models import StructuredStorageSettings, StorageSelection
from magi.memory.local_storage_usage import LocalMemoryStorageUsage
from magi.utils.runtime import RuntimePaths


@pytest.mark.parametrize("external", ["mysql", "chroma"])
async def test_external_storage_has_no_complete_local_measurement(tmp_path, external):
    paths = RuntimePaths(tmp_path)
    paths.l1_memory_db_path.write_bytes(b"inactive local data")
    memory = MemorySettings(vector_storage=VectorStorageSettings(
        backend="chroma" if external == "chroma" else "sqlite_vec",
    ))
    structured = StructuredStorageSettings(
        memory_events=StorageSelection(connection_id="conn_" + "a"*32, provider_id="mysql") if external == "mysql" else StorageSelection(),
    )
    reader = compose_memory_storage_usage(paths, memory, structured)
    assert await reader.measure_bytes() is None
    (paths.models_cache_dir / "model").write_bytes(b"123")
    usage = await reader.breakdown(inspect_pages=False)
    assert usage.active is None
    assert usage.models == 3


async def test_local_measurement_includes_separate_vector_database_once(tmp_path):
    paths = RuntimePaths(tmp_path)
    paths.l1_memory_db_path.write_bytes(b"12")
    paths.memory_db_path.write_bytes(b"123")
    vectors = tmp_path / "vectors.db"
    vectors.write_bytes(b"12345")
    await asyncio.to_thread(Path(f"{vectors}-wal").write_bytes, b"1234567")
    reader = compose_memory_storage_usage(
        paths, MemorySettings(vector_storage=VectorStorageSettings(sqlite_path=str(vectors))),
        StructuredStorageSettings(),
    )
    assert await reader.measure_bytes() == 17
    assert await LocalMemoryStorageUsage((vectors, vectors)).measure_bytes() == 12


async def test_unreadable_database_reports_unknown_instead_of_partial_total(tmp_path, monkeypatch):
    path = tmp_path / "protected.db"
    path.write_bytes(b"private")
    original = Path.stat

    def fail_owned_stat(self, *args, **kwargs):
        if self == path:
            raise PermissionError("unavailable")
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", fail_owned_stat)
    assert await LocalMemoryStorageUsage((path,)).measure_bytes() is None


async def test_breakdown_attributes_each_file_once_and_deep_read_is_opt_in(tmp_path, monkeypatch):
    from magi.memory import local_storage_usage

    paths = RuntimePaths(tmp_path)
    archive = tmp_path / "archive"
    archive.mkdir()
    (archive / "other.txt").write_bytes(b"ignored")
    batch = archive / "2026-12-16.db"
    with closing(sqlite3.connect(batch)) as db:
        db.execute("CREATE TABLE retained_vectors(key TEXT PRIMARY KEY, embedding BLOB) WITHOUT ROWID")
        db.execute("INSERT INTO retained_vectors VALUES('a', zeroblob(8192))")
        db.commit()
    with closing(sqlite3.connect(paths.l1_memory_db_path)) as db:
        if not db.execute("SELECT sqlite_compileoption_used('ENABLE_DBSTAT_VTAB')").fetchone()[0]:
            pytest.skip("SQLite was built without dbstat")
        db.execute("CREATE TABLE facts(id INTEGER PRIMARY KEY, text TEXT)")
        db.execute("CREATE INDEX by_text ON facts(text)")
        db.execute("CREATE VIRTUAL TABLE l1_events_fts USING fts5(text)")
        db.execute("CREATE TABLE l1_event_chunks(key TEXT PRIMARY KEY)")
        db.execute("CREATE TABLE scratch(id INTEGER PRIMARY KEY, v BLOB)")
        db.execute("INSERT INTO scratch(v) VALUES(zeroblob(100000))")
        db.execute("DROP TABLE scratch")
        db.commit()
        pages = dict(db.execute("SELECT name,pgsize FROM dbstat WHERE aggregate=TRUE"))
        reusable = db.execute("PRAGMA freelist_count").fetchone()[0] * db.execute("PRAGMA page_size").fetchone()[0]
    (paths.models_cache_dir / "model").write_bytes(b"12")
    (paths.memory_backups_dir / "safety.magibackup").write_bytes(b"123")
    (paths.chat_resources_dir / "audio").write_bytes(b"1234")
    paths.manual_entry_assets_dir.mkdir(parents=True)
    (paths.manual_entry_assets_dir / "photo").write_bytes(b"12345")
    vectors = paths.memory_db_path
    with closing(sqlite3.connect(vectors)) as db:
        db.execute("CREATE TABLE l2_entity_vec_abcdefabcdef_vector_chunks00(id INTEGER)")
        vector_pages = db.execute(
            "SELECT pgsize FROM dbstat WHERE name='l2_entity_vec_abcdefabcdef_vector_chunks00' AND aggregate=TRUE"
        ).fetchone()[0]
    reader = compose_memory_storage_usage(paths, MemorySettings(
        archive_path=str(archive), vector_storage=VectorStorageSettings(sqlite_path=str(vectors)),
    ), StructuredStorageSettings())
    with monkeypatch.context() as patch:
        patch.setattr(local_storage_usage, "inspect_database_pages", lambda *_: pytest.fail("Unexpected deep scan"))
        summary = await reader.breakdown(inspect_pages=False)
    assert summary.active == paths.l1_memory_db_path.stat().st_size + vectors.stat().st_size
    assert summary.archives == batch.stat().st_size
    assert summary.resources == 9 and summary.models == 2 and summary.backups == 3
    assert summary.active_pages is summary.archive_pages is None
    details = await reader.breakdown(inspect_pages=True)
    assert details.active_pages.other_indexes == pages["by_text"]
    assert details.active_pages.full_text == sum(v for k, v in pages.items() if k.startswith("l1_events_fts_"))
    assert details.active_pages.reusable == reusable > 0
    assert details.active_pages.vectors == (
        pages["l1_event_chunks"] + pages["sqlite_autoindex_l1_event_chunks_1"] + vector_pages
    )
    assert details.archive_pages.vectors >= 8192


async def test_unreadable_pages_are_unknown_and_do_not_hide_other_categories(tmp_path):
    db = tmp_path / "bad.db"
    db.write_bytes(b"not a database")
    models = tmp_path / "models"
    models.mkdir()
    files = tmp_path / "files"
    files.mkdir()
    try:
        (files / "external").symlink_to(models, target_is_directory=True)
    except OSError:
        pytest.skip("Symbolic links are unavailable")
    reader = LocalMemoryStorageUsage((db,), resources=(files,), models=(models,))
    report = await reader.breakdown(inspect_pages=True)
    assert report.active == db.stat().st_size and report.active_pages is None
    assert report.resources is None and report.models == 0
