"""Unit tests for the batch canonical-name lookup helper used by the
recall projection layer (Phase 5)."""

from __future__ import annotations

import sqlite3

import aiosqlite
import pytest

from magi.memory.l2.entities.catalog.lookup import get_canonical_names


@pytest.mark.asyncio
async def test_returns_only_entries_with_non_empty_canonical_name(tmp_path):
    db_path = tmp_path / "catalog.sqlite"
    async with aiosqlite.connect(db_path) as db:
        await db.execute(
            "CREATE TABLE entity_catalog (" " entity_id TEXT PRIMARY KEY, canonical_name TEXT, entity_type TEXT DEFAULT 'topic')"
        )
        await db.execute(
            "CREATE TABLE entity_identity_redirects (source_entity_id TEXT PRIMARY KEY, target_entity_id TEXT)"
        )
        await db.execute("INSERT INTO entity_identity_redirects VALUES ('old_alice', 'entity_a')")
        await db.executemany(
            "INSERT INTO entity_catalog (entity_id, canonical_name) VALUES (?, ?)",
            [
                ("entity_a", "Alice"),
                ("entity_b", ""),  # empty canonical_name → dropped
                ("entity_c", None),  # NULL canonical_name → dropped
                ("entity_d", "Dave"),
            ],
        )
        await db.commit()

    result = await get_canonical_names(
        str(db_path),
        ["entity_a", "entity_b", "entity_c", "entity_d", "missing", "old_alice"],
    )
    assert result == {"entity_a": "Alice", "entity_d": "Dave", "old_alice": "Alice"}

    assert await get_canonical_names(str(db_path), []) == {}


@pytest.mark.asyncio
async def test_missing_schema_is_distinct_from_an_unknown_entity(tmp_path):
    db_path = tmp_path / "empty.sqlite"
    db_path.touch()
    with pytest.raises(sqlite3.OperationalError):
        await get_canonical_names(str(db_path), ["x"])
