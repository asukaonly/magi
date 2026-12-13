"""Prove consent, one-way cutover and restart behavior on isolated memory roots."""

from __future__ import annotations

import asyncio
from contextlib import closing
import errno
import hashlib
import json
from pathlib import Path
import sqlite3

from alembic import command
import pytest

from _shared.memory_schema import apply_memory_shared_schema
from magi.bootstrap import experience_cutover as cutover
from magi.config.models import AppConfig
from magi.db import __main__ as cli
from magi.db.experience_upgrade import STAGING_NAME, legacy_counts
from magi.db.runner import (
    _build_config,
    get_migration_target,
    migration_head,
    run_upgrade_database,
    run_upgrade_head,
)
from magi.memory.portability.sqlite_schema import schema_inventory
from magi.memory.portability.storage import database_revision
from magi.memory.shared_clear import clear_shared_structured_memory
from magi.utils.runtime import RuntimePaths
from magi.utils.worker_instance import WorkerInstance

_V66 = "v66_promotion_counter"
_V67 = "v67_source_redactions"
_DRAFT_SQL = """
    INSERT INTO experience_drafts(
        draft_id, query_text, title, one_sentence_review, time_start, time_end,
        excluded_evidence_json, created_at, updated_at, user_cover_asset_ref
    ) VALUES ('draft', 'query', 'my own work', 'edited', 1, 2, '[{"event_id":"reject"}]', 2, 2, ?)
"""
_REVIEW_SQL = """
    INSERT INTO summaries(
        summary_id, summary_type, summary_category, period_start, period_end, content, source_event_ids,
        source_event_count, insight_metadata, created_at, updated_at
    ) VALUES (?, 'insight', 'episodic', 1, 2, 'story', '["event"]', 1, ?, 2, 2)
"""


def _old(tmp_path: Path, revision: str = _V67) -> RuntimePaths:
    paths = RuntimePaths(tmp_path / "offline")
    run_upgrade_database("memory_shared", paths.memory_db_path, revision=revision)
    return paths


def _domain_schema(path: Path) -> dict[tuple[str, str], tuple[str, str]]:
    with closing(sqlite3.connect(path)) as db:
        return {key: value for key, value in schema_inventory(db).items() if value[0].startswith("experience")}


def _asset(paths: RuntimePaths, payload: bytes) -> Path:
    digest = hashlib.sha256(payload).hexdigest()
    path = paths.manual_entry_assets_dir / digest[:2] / f"{digest}.png"
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(payload)
    return path


def _archive(paths: RuntimePaths) -> Path:
    path = paths.memory_dir / "archive" / "2026-11-11.db"
    path.parent.mkdir()
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE archived_l3_summaries(summary_id TEXT PRIMARY KEY, payload_json TEXT)")
        db.executemany(
            "INSERT INTO archived_l3_summaries VALUES (?, ?)",
            [
                ("old", '{"summary":{"insight_metadata":{"source_experience_id":"old"}}}'),
                ("unrelated", '{"summary":{"insight_metadata":{"source_episode_id":"ep"}}}'),
            ],
        )
    return path


def test_snapshot_releases_both_sqlite_handles_before_cutover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = tmp_path / "source.db"
    with closing(sqlite3.connect(source)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE source(value TEXT)")
        writer.commit()

    handles: list[sqlite3.Connection] = []
    connect = sqlite3.connect

    def track_connection(*args: object, **kwargs: object) -> sqlite3.Connection:
        connection = connect(*args, **kwargs)
        handles.append(connection)
        return connection

    monkeypatch.setattr(sqlite3, "connect", track_connection)
    cutover.sqlite_backup_private(source, tmp_path / "backup.db")
    assert len(handles) == 2
    for connection in handles:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            connection.execute("SELECT 1")


@pytest.mark.parametrize("revision", [_V66, _V67])
def test_empty_domain_upgrades_to_identical_fresh_schema(tmp_path: Path, revision: str) -> None:
    paths = _old(tmp_path, revision)
    run_upgrade_head(paths, targets=(get_migration_target("memory_shared"),))
    assert database_revision(paths.memory_db_path) == migration_head("memory_shared")
    fresh = tmp_path / "new.db"
    run_upgrade_database("memory_shared", fresh)
    baseline = tmp_path / "baseline.db"
    asyncio.run(apply_memory_shared_schema(str(baseline)))
    assert _domain_schema(paths.memory_db_path) == _domain_schema(fresh) == _domain_schema(baseline)
    with closing(sqlite3.connect(fresh)) as db, db:
        db.execute(_DRAFT_SQL, ("manual-entry-asset://ab.png",))
        db.execute("DELETE FROM experience_drafts")
        assert db.execute("SELECT asset_ref FROM experience_cover_reclaims").fetchone() == ("manual-entry-asset://ab.png",)
        db.execute("INSERT INTO experience_feedback VALUES ('owner','less','event')")
        db.execute("INSERT INTO experience_receipts VALUES ('owner','retry','digest','exp')")
        db.execute("INSERT INTO experience_dependencies VALUES ('exp','title','event')")
    run_upgrade_database("memory_shared", fresh)
    asyncio.run(clear_shared_structured_memory(str(fresh)))
    with closing(sqlite3.connect(fresh)) as db, db:
        for table in ("experience_feedback", "experience_receipts", "experience_dependencies", "experience_cover_reclaims"):
            assert db.execute(f"SELECT * FROM {table}").fetchall() == []


def test_legacy_draft_requires_consent_before_any_startup_or_cli_migration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    paths = _old(tmp_path, _V66)
    with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
        db.execute(_DRAFT_SQL, (None,))
    before = paths.memory_db_path.read_bytes()
    monkeypatch.setattr(cli, "get_runtime_paths", lambda: paths)
    with pytest.raises(RuntimeError, match="experience-cutover"):
        run_upgrade_head(paths)
    with pytest.raises(RuntimeError, match="experience-cutover"):
        cli.main(["upgrade"])
    assert not paths.personal_tasks_db_path.exists()
    preview = cutover.experience_cutover(paths.base_dir)
    assert preview["impact"]["experience_drafts"] == preview["impact"]["exclusions"] == 1
    assert paths.memory_db_path.read_bytes() == before
    with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
        db.execute("UPDATE experience_drafts SET title='edited after preview'")
    with pytest.raises(ValueError, match="source changed"):
        cutover.experience_cutover(paths.base_dir, backup=tmp_path / "backup", start_fresh=preview["fingerprint"])
    assert not (tmp_path / "backup").exists()
    assert database_revision(paths.memory_db_path) == _V66
    with WorkerInstance(paths.base_dir), pytest.raises(RuntimeError, match="already owns"):
        cutover.experience_cutover(paths.base_dir)


@pytest.mark.parametrize("case", ["archive", "custom_archive", "orphan_member", "review"])
def test_preflight_does_not_depend_on_a_formal_experience(tmp_path: Path, case: str) -> None:
    paths = _old(tmp_path)
    if case in {"archive", "custom_archive"}:
        archive = _archive(paths)
        if case == "custom_archive":
            target = tmp_path / "offline archive"
            archive.parent.rename(target)
            paths.config_dir.mkdir(parents=True, exist_ok=True)
            config = AppConfig.model_validate({"agent": {"memory": {"archive_path": str(target)}}})
            (paths.config_dir / "agent.yaml").write_text(
                config.model_dump_json(include={"agent": {"memory": {"archive_path"}}}), encoding="utf-8"
            )
    else:
        with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
            if case == "orphan_member":
                db.execute("""
                    INSERT INTO experience_members(experience_id, member_type, member_id, added_at)
                    VALUES ('old', 'event', 'ignored', 2)
                """)
            else:
                db.execute(_REVIEW_SQL, ("old", '{"source_experience_id":"gone"}'))
        cfg = _build_config(get_migration_target("memory_shared"), paths.memory_db_path)
        with pytest.raises(ValueError, match="offline backup"):
            command.upgrade(cfg, "head")
    with pytest.raises(RuntimeError, match="Legacy experiences"):
        run_upgrade_head(paths)
    assert database_revision(paths.memory_db_path) == _V67
    if case == "custom_archive":
        preview = cutover.experience_cutover(paths.base_dir)
        assert preview["impact"]["archived_reviews"] == 1
        backup = tmp_path / "saved"
        cutover.experience_cutover(paths.base_dir, backup=backup, start_fresh=preview["fingerprint"])
        with closing(sqlite3.connect(target / archive.name)) as db:
            assert db.execute("SELECT summary_id FROM archived_l3_summaries").fetchall() == [("unrelated",)]
        with closing(sqlite3.connect(backup / "data" / "memory" / "archive" / archive.name)) as db:
            assert db.execute("SELECT COUNT(*) FROM archived_l3_summaries").fetchone() == (2,)


@pytest.mark.parametrize("settings", ["memory: []", "memory: {archive_path: 42}", "memory: {archive_path: /missing/offline-drive}"])
def test_legacy_preflight_stops_when_archive_is_uncertain(tmp_path: Path, settings: str) -> None:
    paths = _old(tmp_path)
    paths.config_dir.mkdir(parents=True, exist_ok=True)
    (paths.config_dir / "agent.yaml").write_text(f"agent:\n  {settings}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="archive"):
        run_upgrade_head(paths)
    assert database_revision(paths.memory_db_path) == _V67


@pytest.mark.parametrize("revision", [_V66, _V67])
def test_authorized_wal_cutover_preserves_unrelated_content_and_owners(tmp_path: Path, revision: str) -> None:
    paths = _old(tmp_path, revision)
    archive = _archive(paths)
    shared, orphan = _asset(paths, b"shared"), _asset(paths, b"orphan")
    shared_ref = "manual-entry-asset://" + shared.name
    with closing(sqlite3.connect(paths.memory_db_path)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("UPDATE memory_clear_state SET generation=123")
        writer.execute("INSERT INTO memory_source_event_tombstones VALUES ('gone', 'withdrawn', 1)")
        writer.execute("""
            INSERT INTO manual_entries(entry_id, created_at, event_at, body, attachments_json)
            VALUES ('mine', 1, 1, 'my note', ?)
        """, (json.dumps([shared_ref]),))
        writer.execute("""
            INSERT INTO experiences(
                experience_id, time_start, time_end, user_note, user_cover_asset_ref, created_at, updated_at
            ) VALUES ('exp', 1, 2, 'my note', ?, 2, 2)
        """, (shared_ref,))
        writer.execute(_DRAFT_SQL, ("manual-entry-asset://" + orphan.name,))
        writer.execute("""
            INSERT INTO episodes(episode_id, time_start, time_end, created_at, updated_at)
            VALUES ('ep', 1, 2, 2, 2)
        """)
        writer.executemany(_REVIEW_SQL, [
            ("mine", '{"source_experience_id":"exp"}'), ("ep", '{"source_episode_id":"ep"}'),
        ])
        writer.executemany("INSERT INTO l3_summaries_fts VALUES (?, 'story')", [("mine",), ("ep",)])
        writer.execute("INSERT INTO l3_summary_chunks VALUES ('chunk','mine',0,'story',0,5,1,0,0)")
        writer.execute("INSERT INTO vector_projection_namespaces VALUES ('l3','server','instance',0,0)")
        writer.execute("""
            INSERT INTO vector_projection_entries
            VALUES ('l3','chunk','model',8,0,1,'record','collection',NULL,1)
        """)
        writer.execute("""
            INSERT INTO vector_projection_operations(namespace,kind,collection_id,record_id)
            VALUES ('l3','upsert','collection','record')
        """)
        writer.commit()
        report = cutover.experience_cutover(paths.base_dir)
        assert report["impact"]["annotations"] == 1
        assert report["impact"]["covers"] == 2
        assert report["impact"]["archived_reviews"] == 1
        backup = tmp_path / "old-version"
        result = cutover.experience_cutover(paths.base_dir, backup=backup, start_fresh=report["fingerprint"])
        assert result["status"] == "completed"
    original = backup / "data" / "memory" / "memory.db"
    assert database_revision(original) == revision
    with closing(sqlite3.connect(original)) as db, db:
        assert db.execute("SELECT title FROM experience_drafts").fetchone() == ("my own work",)
        assert db.execute("SELECT user_note FROM experiences").fetchone() == ("my note",)
    assert (backup / orphan.relative_to(paths.base_dir)).read_bytes() == b"orphan"
    assert shared.exists() and not orphan.exists()
    assert not any(legacy_counts(paths.memory_db_path, [archive]).values())
    with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
        assert db.execute("SELECT generation FROM memory_clear_state").fetchone() == (123,)
        assert db.execute("SELECT event_id FROM memory_source_event_tombstones").fetchone() == ("gone",)
        assert db.execute("SELECT episode_id FROM episodes").fetchone() == ("ep",)
        assert db.execute("SELECT body FROM manual_entries").fetchone() == ("my note",)
        assert db.execute("SELECT summary_id FROM summaries").fetchall() == [("ep",)]
        assert db.execute("SELECT summary_id FROM l3_summaries_fts").fetchall() == [("ep",)]
        assert not db.execute("SELECT * FROM l3_summary_chunks").fetchall()
        assert not db.execute("SELECT * FROM vector_projection_entries").fetchall()
        assert db.execute("SELECT kind FROM vector_projection_operations").fetchall() == [("delete",)]
    with closing(sqlite3.connect(archive)) as db, db:
        assert db.execute("SELECT summary_id FROM archived_l3_summaries").fetchall() == [("unrelated",)]
    assert cutover.experience_cutover(paths.base_dir, backup=backup, start_fresh=report["fingerprint"]) == {
        "status": "current"
    }


@pytest.mark.parametrize("failure", ["space", "migration", "publish", "post_commit"])
def test_interruption_never_replays_over_a_later_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    paths = _old(tmp_path)
    archive = _archive(paths)
    with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
        db.execute(_DRAFT_SQL, (None,))
    preview = cutover.experience_cutover(paths.base_dir)
    before = paths.memory_db_path.read_bytes()

    def interrupt(*_args: object) -> None:
        raise OSError(errno.ENOSPC, "injected failure")

    with monkeypatch.context() as context:
        target = {
            "space": "ensure_free_space", "migration": "_stage_database",
            "publish": "_publish", "post_commit": "_finish",
        }[failure]
        context.setattr(cutover, target, interrupt)
        with pytest.raises(OSError, match="injected failure"):
            cutover.experience_cutover(
                paths.base_dir, start_fresh=preview["fingerprint"], backup=tmp_path / "backup",
            )
    if failure == "post_commit":
        with pytest.raises(RuntimeError, match="--resume"):
            run_upgrade_head(paths)
        with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
            db.execute("UPDATE memory_clear_state SET generation=321")
        assert cutover.experience_cutover(paths.base_dir, resume=True)["status"] == "completed"
        with closing(sqlite3.connect(paths.memory_db_path)) as db, db:
            assert db.execute("SELECT generation FROM memory_clear_state").fetchone() == (321,)
        assert not any(legacy_counts(paths.memory_db_path, [archive]).values())
    else:
        assert paths.memory_db_path.read_bytes() == before
        assert database_revision(paths.memory_db_path) == _V67
        assert legacy_counts(paths.memory_db_path, [archive])["archived_reviews"] == 1
    assert not (paths.memory_dir / STAGING_NAME).exists()


def test_organization_index_interruption_retries_from_v68(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.engine import Connection
    from magi.db.runner import MigrationExecutionError

    path = tmp_path / "timeline.db"
    run_upgrade_database("memory_shared", path, revision="v68_experience_curation")
    execute = Connection.exec_driver_sql

    def interrupt(db, sql, *args, **kwargs):
        if sql.startswith("CREATE TRIGGER timeline_review_delete"):
            raise OSError(errno.ENOSPC, "Disk full")
        return execute(db, sql, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Connection, "exec_driver_sql", interrupt)
        with pytest.raises(MigrationExecutionError):
            run_upgrade_database("memory_shared", path)
    assert database_revision(path) == "v68_experience_curation"
    with closing(sqlite3.connect(path)) as db:
        assert not db.execute(
            "SELECT name FROM sqlite_master WHERE name='timeline_object_events'"
        ).fetchall()
    run_upgrade_database("memory_shared", path)
    assert database_revision(path) == migration_head("memory_shared")
