"""Baseline schema checks for persona growth and session-state databases."""

import sqlite3

from alembic import command
import pytest

from magi.db.runner import MIGRATION_TARGETS, _build_config


pytestmark = pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")


def _relationship_indexes(db):
    names = db.execute("""SELECT name FROM sqlite_master
        WHERE type='index' AND tbl_name='relationships' AND sql IS NOT NULL""").fetchall()
    return {name: db.execute(f"PRAGMA index_xinfo('{name}')").fetchall() for (name,) in names}


def _relationship_primary_key(db):
    columns = db.execute("PRAGMA table_info(relationships)").fetchall()
    return [row[1] for row in sorted(columns, key=lambda row: row[5]) if row[5]]


def _table_columns(db, table_name: str) -> set[str]:
    return {row[1] for row in db.execute(f"PRAGMA table_info({table_name})").fetchall()}


def test_growth_baseline_schema_supports_multi_persona_relationships_and_norm_provenance(tmp_path):
    path = tmp_path / "growth.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "growth_memory")
    config = _build_config(target, path)
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        assert _relationship_primary_key(db) == ["persona_id", "user_id"]
        assert set(_relationship_indexes(db)) == {
            "idx_relationships_updated",
            "idx_relationships_persona",
        }
        assert "active_dates" in _table_columns(db, "relationships")
        assert {"source_turn_id", "source_session_ref", "source_refs_json"} <= _table_columns(
            db, "relationship_norms"
        )
        db.execute(
            """INSERT INTO relationships (
                user_id, depth, first_interaction, last_interaction, total_interactions,
                interaction_types, sentiment_score, trust_level, notes, updated_at, persona_id, active_dates
            ) VALUES ('user-a', 0.1, 1, 2, 3, '{}', 0, 0.5, '[]', 2, 'persona-a', '["2026-01-01"]')"""
        )
        db.execute(
            """INSERT INTO relationships (
                user_id, depth, first_interaction, last_interaction, total_interactions,
                interaction_types, sentiment_score, trust_level, notes, updated_at, persona_id, active_dates
            ) VALUES ('user-a', 0.1, 1, 2, 4, '{}', 0, 0.5, '[]', 2, 'persona-b', '["2026-01-01"]')"""
        )
        assert db.execute("SELECT COUNT(*) FROM relationships").fetchone() == (2,)
    command.downgrade(config, "base")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='relationship_norms'"
        ).fetchone() is None


def test_emotional_baseline_schema_contains_session_micro_states_and_receipts(tmp_path):
    path = tmp_path / "emotion.db"
    target = next(item for item in MIGRATION_TARGETS if item.name == "emotional")
    config = _build_config(target, path)
    command.upgrade(config, "head")
    with sqlite3.connect(path) as db:
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
        assert {"session_micro_states", "persona_outcome_receipts"} <= tables
        assert "emotional_state" not in tables
        assert "emotional_events" not in tables
        db.execute(
            "INSERT INTO persona_outcome_receipts VALUES ('persona', 'outcome', 'session_state', 'user', 1)"
        )
    command.downgrade(config, "base")
    with sqlite3.connect(path) as db:
        assert db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='persona_outcome_receipts'"
        ).fetchone() is None
