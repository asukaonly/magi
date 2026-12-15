"""Verify device-bound reservations survive migration and downgrade attempts."""

from contextlib import closing
from pathlib import Path
import sqlite3

from alembic import command
import pytest

from magi.db.runner import _build_config, get_migration_target


def test_pending_upload_blocks_downgrade_and_preserves_release_queue(tmp_path: Path):
    path = tmp_path / "memory.db"
    config = _build_config(get_migration_target("memory_shared"), path)
    command.upgrade(config, "v71_detached_drafts")
    ref = "manual-entry-asset://" + "1" * 64 + ".png"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO experience_cover_reclaims(asset_ref) VALUES (?)", (ref,))
    command.upgrade(config, "v72_managed_images")
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("INSERT INTO pending_image_uploads VALUES (?, 'device', 10)", (ref,))
    with pytest.raises(ValueError, match="Pending uploads"):
        command.downgrade(config, "v71_detached_drafts")
    with closing(sqlite3.connect(path)) as db, db:
        assert db.execute("SELECT * FROM pending_image_uploads").fetchall() == [(ref, "device", 10)]
        db.execute("DELETE FROM pending_image_uploads")
    command.downgrade(config, "v71_detached_drafts")
    command.upgrade(config, "v72_managed_images")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT asset_ref FROM experience_cover_reclaims").fetchall() == [(ref,)]
        assert db.execute("SELECT * FROM pending_image_uploads").fetchall() == []
