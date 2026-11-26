"""Check portable vector indexes against the installed SQLite extension."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path
import sqlite3

import pytest

from magi.memory.embedding.embedding_service import EmbeddingResult
from magi.memory.embedding.sqlite_factory import SqliteVectorIndexFactory
from magi.memory.portability.errors import MemoryPortabilityError
from magi.memory.portability.sqlite_schema import validate_dynamic_vector_schema
from magi.memory.portability.storage import _load_sqlite_vec


@pytest.fixture
async def vector_database(tmp_path: Path) -> Path:
    path = tmp_path / "l1.db"
    factory = SqliteVectorIndexFactory(
        l1_db_path=str(path), memory_db_path=str(tmp_path / "shared.db")
    )
    try:
        await factory.create("l1").upsert(
            entity_id="chunk-1",
            embedding=EmbeddingResult(model_name="model", dimension=3, vector=[0.0, 1.0, 0.0]),
            metadata={"partition_value": "owner"},
        )
    finally:
        await factory.close()
    return path


def test_unregistered_empty_index_accepts_the_host_shape_with_a_bare_name(
    vector_database: Path,
) -> None:
    with closing(sqlite3.connect(vector_database)) as db:
        _load_sqlite_vec(db)
        # An old, emptied model index may still exist alongside the current one.
        db.execute(
            "CREATE VIRTUAL TABLE l1_event_vec_0123456789ab USING vec0("
            "embedding float[7], user_id text partition key)"
        )
        objects = validate_dynamic_vector_schema(db, target_name="l1")
    assert ("table", "l1_event_vec_0123456789ab") in objects


@pytest.mark.parametrize(
    "variation", ["extra_table", "extra_column", "wrong_partition", "wrong_dimension"]
)
def test_vector_schema_rejects_nonstandard_layouts(vector_database: Path, variation: str) -> None:
    with closing(sqlite3.connect(vector_database)) as db:
        _load_sqlite_vec(db)
        root = db.execute("SELECT vec_table FROM l1_event_chunk_vectors").fetchone()[0]
        if variation == "extra_table":
            db.execute(f'CREATE TABLE "{root}_extra" (value TEXT)')
        elif variation == "extra_column":
            shadow = db.execute(
                "SELECT name FROM pragma_table_list WHERE type = 'shadow' AND name GLOB ? ORDER BY name LIMIT 1",
                (f"{root}_*",),
            ).fetchone()[0]
            db.execute(f'ALTER TABLE "{shadow}" ADD COLUMN extra INTEGER')
        elif variation == "wrong_partition":
            db.execute(
                "CREATE VIRTUAL TABLE l1_event_vec_0123456789ab USING vec0(embedding float[7])"
            )
        else:
            db.execute("UPDATE l1_event_chunk_vectors SET embedding_dim = 4")
        with pytest.raises(MemoryPortabilityError) as error:
            validate_dynamic_vector_schema(db, target_name="l1")
        assert error.value.code == "database_schema_invalid"
