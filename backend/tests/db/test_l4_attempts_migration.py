"""Derived workflow prose cannot become a user instruction during upgrade."""

from pathlib import Path
import sqlite3

from alembic import command

from magi.db.runner import MIGRATION_TARGETS, _build_config


def test_retire_generated_workflows_preserves_reliability_and_saved_defaults(tmp_path: Path) -> None:
    path = tmp_path / "memory.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "memory_shared")
    cfg = _build_config(target, path)
    command.upgrade(cfg, "v80_task_defaults")
    with sqlite3.connect(path) as db:
        db.executemany(
            """INSERT INTO procedural_skills(
                skill_id,skill_name,skill_category,skill_type,total_attempts,success_count,
                circuit_breaker_state,optimized_prompt,source_event_ids,created_at,updated_at
            ) VALUES (?,?,?,'test',7,4,'open',?,'["event"]',1,1)""",
            [("tool", "preview", "tool", "auto"), ("simple", "clock", "tool", None),
             ("user", "monthly", "task_preference", "explicit")],
        )
        db.execute("INSERT INTO l4_task_defaults VALUES(?, 'user', 100, 3)", ("d" * 64,))
        db.execute("INSERT INTO l4_skills_fts VALUES('tool', 'auto'), ('simple', 'clock'), ('user', 'sensitive')")
        db.execute("INSERT INTO l4_skill_chunks VALUES('old','tool',0,'auto',0,4,1,0,0)")
    command.upgrade(cfg, "v81_l4_attempts")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT total_attempts,success_count,circuit_breaker_state,optimized_prompt "
            "FROM procedural_skills WHERE skill_id='tool'"
        ).fetchone() == (7, 4, "open", None)
        assert dict(db.execute("SELECT skill_id, content FROM l4_skills_fts")) == {
            "simple": "clock", "tool": "preview tool",
        }
        assert not db.execute("SELECT 1 FROM l4_skill_chunks").fetchall()
        assert db.execute(
            "SELECT optimized_prompt,embedding_status,revision FROM procedural_skills JOIN l4_task_defaults USING(skill_id)"
        ).fetchall() == [("explicit", "disabled", 3)]
        assert "pending_trace_count" not in {row[1] for row in db.execute("PRAGMA table_info(procedural_skills)")}
    command.downgrade(cfg, "v80_task_defaults")
    command.upgrade(cfg, "head")
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT COUNT(*) FROM procedural_skills").fetchone()[0] == 3
