"""Removing the unused batch limit preserves job and item ownership."""

import sqlite3
from pathlib import Path

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_batch_limit_upgrade_and_downgrade_preserve_work(tmp_path: Path) -> None:
    path = tmp_path / "batch.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "batch")
    config = _build_config(target, path)
    command.upgrade(config, "v1")
    with sqlite3.connect(path) as db:
        db.execute(
            """INSERT INTO batch_job (
                job_id, title, owner, handler_ref, status, reconcile_rounds_max,
                created_at_ms, updated_at_ms
            ) VALUES ('job', 'Task', 'user', 'handler', 'running', 9, 1, 2)"""
        )
        db.execute(
            """INSERT INTO batch_item (
                job_id, item_id, status, attempts, lease_owner, lease_expires_at_ms, updated_at_ms
            ) VALUES ('job', 'item', 'running', 2, 'lease', 999, 2)"""
        )

    for revision in ("v2", "v1", "v2"):
        if revision == "v1":
            command.downgrade(config, revision)
        else:
            command.upgrade(config, revision)
        with sqlite3.connect(path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(batch_job)")}
            assert ("reconcile_rounds_max" in columns) is (revision == "v1")
            assert db.execute(
                "SELECT job_id, title, owner, handler_ref, status FROM batch_job"
            ).fetchone() == ("job", "Task", "user", "handler", "running")
            assert db.execute(
                "SELECT job_id, item_id, status, attempts, lease_owner, lease_expires_at_ms FROM batch_item"
            ).fetchone() == ("job", "item", "running", 2, "lease", 999)
            assert "idx_batch_item_job_status" in {
                row[1] for row in db.execute("PRAGMA index_list(batch_item)")
            }


def test_manifest_upgrade_fences_old_work_and_preserves_decisions(tmp_path: Path) -> None:
    import json
    path = tmp_path / "batch.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "batch")
    config = _build_config(target, path)
    command.upgrade(config, "v2")
    with sqlite3.connect(path) as db:
        db.executemany("""
            INSERT INTO batch_job (job_id, title, owner, origin_session_id, handler_ref, handler_config,
                seed_spec, status, created_at_ms, updated_at_ms)
            VALUES (?, 'title', 'user', 'session', ?, ?, '{"root":"/work"}', ?, 1, 2)
        """, [
            ("valid", "inline", '{"prompt":"Review items"}', "running"),
            ("invalid", "old-skill", '{}', "running"),
            ("done", "old-skill", '{}', "done"),
        ])
        db.executemany("""
            INSERT INTO batch_item (job_id, item_id, status, attempts, lease_owner, lease_expires_at_ms,
                result, review_decision, updated_at_ms)
            VALUES ('valid', ?, ?, 2, 'owner', 2000, ?, '{"decision":"approve"}', 1)
        """, [("a", "running", None), ("b", "done", '{"name":"ok"}')])
    for revision in ("head", "v2", "head"):
        (command.downgrade if revision == "v2" else command.upgrade)(config, revision)
        with sqlite3.connect(path) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(batch_job)")}
            assert ("handler_ref" in columns) == (revision == "v2")
            columns = {row[1] for row in db.execute("PRAGMA table_info(batch_item)")}
            assert ("lease_expires_at_ms" in columns) == (revision == "v2")
            assert dict(db.execute("SELECT job_id, status FROM batch_job")) == {
                "valid": "paused", "invalid": "failed", "done": "done",
            }
            assert list(db.execute(
                "SELECT item_id, status, attempts, lease_owner, result, review_decision FROM batch_item ORDER BY item_id"
            )) == [
                ("a", "needs_review", 2, None, None, '{"decision":"approve"}'),
                ("b", "done", 2, None, '{"name":"ok"}', '{"decision":"approve"}'),
            ]
            assert "idx_batch_item_job_status" in {row[1] for row in db.execute("PRAGMA index_list(batch_item)")}
            if revision == "head":
                old = db.execute("SELECT handler_config FROM batch_job WHERE job_id='invalid'").fetchone()[0]
                assert json.loads(old)["source_skill"] == "old-skill"
