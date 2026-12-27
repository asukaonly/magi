"""Upgrade existing defaults without reconstructing scrubbed task names."""

from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_default_scope_upgrade_uses_only_attributable_live_task_settings(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    cfg = _build_config(target, path)
    command.upgrade(cfg, "v81_l4_attempts")
    params = {"user_id": "a", "persona_id": "b", "task_category": "general", "scope_words": " 周 报 "}
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO procedural_skills(
                skill_id, skill_name, skill_category, skill_type, optimized_params, source_event_ids, created_at, updated_at
            ) VALUES (?, ?, ?, 'task_preference', ?, '[]', 1, 1)""",
            [
                ("one", "one", "task_preference", json.dumps(params)),
                ("gone", "gone", "__forgotten__", None),
                ("partial", "partial", "task_preference", '{"task_scope":"private"}'),
            ],
        )
        db.executemany("INSERT INTO l4_task_defaults VALUES(?, ?, 100, 2)",
                       [(str(i) * 64, key) for i, key in enumerate(("one", "gone", "partial"))])
    expected = sha256(json.dumps(list(params.values()), ensure_ascii=False).encode()).hexdigest()
    for cycle in range(2):
        if cycle:
            command.downgrade(cfg, "v81_l4_attempts")
        command.upgrade(cfg, "v82_task_scope")
        with sqlite3.connect(path) as db:
            assert dict(db.execute("SELECT skill_id, scope_digest FROM l4_task_defaults")) == {
                "one": expected, "gone": None, "partial": None,
            }
            assert db.execute("SELECT DISTINCT accepted_at, revision FROM l4_task_defaults").fetchall() == [(100, 2)]
            assert "idx_l4_default_scope" in {row[1] for row in db.execute("PRAGMA index_list(l4_task_defaults)")}
