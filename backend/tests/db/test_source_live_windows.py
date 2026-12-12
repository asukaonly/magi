"""Existing photo selections keep their accepted high water through upgrade."""
import json
import sqlite3

from magi.db.runner import run_upgrade_database


def test_photo_positions_carry_forward_without_resetting_unrelated_sources(tmp_path):
    path = tmp_path / "source.db"
    run_upgrade_database("plugin_sources", path, revision="v5")
    positions = {
        "directory": ("photo_library_directory", "150.5"),
        "library": ("photo_library_apple_photos", '{"version":1,"mode":"incremental","modified_since":201.2}'),
        "pending": ("photo_library_apple_photos", '{"version":1,"mode":"backfill","capture_before":101}'),
        "unknown": ("photo_library_apple_photos", "broken"),
        "other": ("notes", "150.5"),
    }
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO source_connections VALUES ('a','photos',1,0)")
        for name, (kind, token) in positions.items():
            db.execute("INSERT INTO source_checkpoints VALUES ('a',?,?,?,8)", (name, kind, token))
    run_upgrade_database("plugin_sources", path)
    with sqlite3.connect(path) as db:
        result = dict(db.execute("SELECT source_id,cursor FROM source_checkpoints WHERE revision=8"))
    assert json.loads(result["directory"]) == {"version": 2, "mode": "incremental", "modified_since": 150.5}
    assert json.loads(result["library"])["modified_since"] == 201.2
    assert json.loads(result["pending"])["after"] == [-101, ""]
    assert result["other"] == "150.5"
    assert result["unknown"] == "broken"
