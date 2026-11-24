"""Tests for clearing persona-learned state without deleting persona config."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import aiosqlite
import pytest

from _shared.sqlite_privacy import assert_sqlite_fragment_absent
from magi.personality.emotional_state import EmotionalStateEngine
from magi.personality.growth_memory import GrowthMemoryEngine
from magi.personality.loader import PersonalityConfig
from magi.personality.models import EmotionalState
from magi.personality.self_memory import SelfMemory
from magi.personality.session_state import SessionStateEngine


BEHAVIOR_SCHEMA = """
CREATE TABLE task_interactions (task_id TEXT PRIMARY KEY);
CREATE TABLE category_statistics (category TEXT PRIMARY KEY);
CREATE TABLE behavior_profiles (task_category TEXT PRIMARY KEY);
"""

EMOTIONAL_SCHEMA = """
CREATE TABLE persona_outcome_receipts (outcome_id TEXT PRIMARY KEY);
CREATE TABLE session_micro_states (
    persona_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    state_tag TEXT NOT NULL,
    reason TEXT NOT NULL,
    ttl_turns INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (persona_id, session_id)
);
CREATE TABLE emotional_state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE emotional_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    persona_id TEXT
);
"""

GROWTH_SCHEMA = """
CREATE TABLE persona_reflections (id TEXT PRIMARY KEY);
CREATE TABLE persona_reflection_runs (run_key TEXT PRIMARY KEY);
CREATE TABLE persona_outcome_receipts (outcome_id TEXT PRIMARY KEY);
CREATE TABLE milestones (id TEXT PRIMARY KEY);
CREATE TABLE relationships (user_id TEXT PRIMARY KEY);
CREATE TABLE relationship_norms (norm_id TEXT PRIMARY KEY);
CREATE TABLE personality_evolution (id INTEGER PRIMARY KEY AUTOINCREMENT);
CREATE TABLE growth_statistics (key TEXT PRIMARY KEY);
"""


async def _prepare_database(path: Path, schema: str, inserts: str) -> None:
    async with aiosqlite.connect(path) as db:
        await db.executescript(schema)
        await db.executescript(inserts)
        await db.commit()


async def _table_count(path: Path, table_name: str) -> int:
    async with aiosqlite.connect(path) as db:
        cursor = await db.execute(f"SELECT COUNT(*) FROM {table_name}")
        row = await cursor.fetchone()
    assert row is not None
    return int(row[0])


@pytest.mark.asyncio
async def test_clear_learned_state_removes_all_persona_rows_and_caches(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private_markers = {
        "behavior": "magi-behavior-private-marker-that-must-not-survive",
        "emotion": "magi-emotion-private-marker-that-must-not-survive",
        "growth": "magi-growth-private-marker-that-must-not-survive",
    }
    behavior_path = tmp_path / "behavior.db"
    emotional_path = tmp_path / "emotional.db"
    growth_path = tmp_path / "growth.db"
    await _prepare_database(
        behavior_path,
        BEHAVIOR_SCHEMA,
        f"""
        INSERT INTO task_interactions VALUES ('{private_markers["behavior"]}');
        INSERT INTO task_interactions VALUES ('task-b');
        INSERT INTO category_statistics VALUES ('chat');
        INSERT INTO behavior_profiles VALUES ('chat');
        """,
    )
    await _prepare_database(
        emotional_path,
        EMOTIONAL_SCHEMA,
        f"""
        INSERT INTO emotional_state VALUES (
            'current:a', '{json.dumps(EmotionalState().__dict__)}', 1.0
        );
        INSERT INTO emotional_state VALUES (
            'current:b', '{json.dumps(EmotionalState().__dict__)}', 1.0
        );
        INSERT INTO emotional_events (persona_id) VALUES ('{private_markers["emotion"]}');
        INSERT INTO emotional_events (persona_id) VALUES ('b');
        INSERT INTO session_micro_states VALUES ('a', 'sess-1', 'engaged', '{private_markers["emotion"]}-carryover', 2, 1.0);
        """,
    )
    await _prepare_database(
        growth_path,
        GROWTH_SCHEMA,
        f"""
        INSERT INTO milestones VALUES ('{private_markers["growth"]}');
        INSERT INTO persona_reflections VALUES ('{private_markers["growth"]}-thought');
        INSERT INTO persona_reflection_runs VALUES ('reflection-run');
        INSERT INTO relationships VALUES ('user-a');
        INSERT INTO relationship_norms VALUES ('{private_markers["growth"]}-norm');
        INSERT INTO personality_evolution DEFAULT VALUES;
        INSERT INTO growth_statistics VALUES ('total_interactions');
        """,
    )

    emotion = EmotionalStateEngine(str(emotional_path), persona_id="a")
    session_state = SessionStateEngine(str(emotional_path), persona_id="a")
    growth = GrowthMemoryEngine(str(growth_path), persona_id="a")
    emotion._current_state = EmotionalState(current_mood="happy")
    emotion._event_history.append(object())  # type: ignore[arg-type]
    growth._relationship_cache["user-a"] = object()  # type: ignore[assignment]
    growth._milestone_cache = [object()]  # type: ignore[list-item]

    config = PersonalityConfig(name="kept-persona")
    monkeypatch.setattr(
        "magi.personality.self_memory.get_runtime_paths",
        lambda: SimpleNamespace(
            self_memory_db_path=tmp_path / "self_memory.db",
            behavior_db_path=behavior_path,
        ),
    )
    self_memory = SelfMemory(
        personality_name="kept-persona",
        personality_config=config,
    )
    self_memory._emotion_engine = emotion
    self_memory._session_state_engine = session_state
    self_memory._growth_engine = growth

    deleted = await self_memory.clear_learned_state()

    assert deleted == 16
    assert self_memory._personality_config is config
    assert emotion._current_state is None
    assert emotion._event_history == []
    assert growth._relationship_cache == {}
    assert growth._milestone_cache is None
    for path, tables in (
        (
            behavior_path,
            ("task_interactions", "category_statistics", "behavior_profiles"),
        ),
        (emotional_path, ("session_micro_states", "emotional_state", "emotional_events")),
        (
            growth_path,
            (
                "persona_reflections",
                "persona_reflection_runs",
                "milestones",
                "relationships",
                "relationship_norms",
                "personality_evolution",
                "growth_statistics",
            ),
        ),
    ):
        for table_name in tables:
            assert await _table_count(path, table_name) == 0
    assert_sqlite_fragment_absent(behavior_path, private_markers["behavior"])
    assert_sqlite_fragment_absent(emotional_path, private_markers["emotion"])
    assert_sqlite_fragment_absent(growth_path, private_markers["growth"])
    assert await self_memory.clear_learned_state() == 0


@pytest.mark.parametrize("enable_evolution", [True, False])
@pytest.mark.asyncio
async def test_clear_learned_state_does_not_create_historical_behavior_database(
    tmp_path: Path,
    enable_evolution,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    behavior_path = tmp_path / "missing" / "behavior.db"
    monkeypatch.setattr(
        "magi.personality.self_memory.get_runtime_paths",
        lambda: SimpleNamespace(
            self_memory_db_path=tmp_path / "self_memory.db",
            behavior_db_path=behavior_path,
        ),
    )
    self_memory = SelfMemory(
        enable_evolution=enable_evolution,
        personality_name="kept-persona",
        personality_config=PersonalityConfig(name="kept-persona"),
    )

    assert await self_memory.clear_learned_state() == 0
    assert not behavior_path.parent.exists()
