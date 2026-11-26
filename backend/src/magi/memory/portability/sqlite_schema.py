"""SQLite schema inventory and restore validation for model-specific vector indexes."""

from __future__ import annotations

from contextlib import closing
import re
import sqlite3

from .errors import MemoryPortabilityError
from .storage import _load_sqlite_vec
from .vector_snapshot import VAULT_VECTOR_SPECS


_VECTOR_REGISTRY_COLUMNS = (
    "vec_rowid",
    "entity_column",
    "embedding_model",
    "embedding_dim",
    "vec_table",
    "metadata",
    "created_at",
    "updated_at",
)
_MAX_VECTOR_DIMENSION = 65_536


def schema_inventory(connection: sqlite3.Connection) -> dict[tuple[str, str], tuple[str, str]]:
    inventory: dict[tuple[str, str], tuple[str, str]] = {}
    rows = connection.execute(
        """
        SELECT type, name, tbl_name, sql
        FROM sqlite_master
        WHERE name NOT GLOB 'sqlite_autoindex_*'
          AND name NOT IN ('sqlite_sequence', 'sqlite_stat1', 'sqlite_stat4')
        ORDER BY type, name
        """
    ).fetchall()
    for row in rows:
        object_type = str(row[0])
        name = str(row[1])
        table_name = str(row[2])
        sql = normalize_schema_sql(str(row[3] or ""))
        inventory[(object_type, name)] = (table_name, sql)
    return inventory


def normalize_schema_sql(value: str) -> str:
    return re.sub(r"\s+", " ", value.strip()).casefold()


def validate_dynamic_vector_schema(
    connection: sqlite3.Connection,
    *,
    target_name: str,
) -> set[tuple[str, str]]:
    """Admit only host registries and vec0 objects produced by the installed extension."""
    specs = VAULT_VECTOR_SPECS.get(target_name, ())
    if not specs:
        return set()
    objects = schema_inventory(connection)
    allowed: set[tuple[str, str]] = set()
    for registry, entity_column, vec_prefix, partitioned in specs:
        registry_key = ("table", registry)
        index_name = f"idx_{registry}_model"
        family = {
            key: signature
            for key, signature in objects.items()
            if key[1].startswith(f"{vec_prefix}_") or signature[0].startswith(f"{vec_prefix}_")
        }
        if registry_key not in objects:
            if family:
                raise MemoryPortabilityError(
                    "database_schema_invalid",
                    "A memory vector index is missing its registry.",
                )
            continue

        columns = tuple(
            str(row[1]) for row in connection.execute(f'PRAGMA table_xinfo("{registry}")')
        )
        expected_columns = tuple(
            entity_column if column == "entity_column" else column
            for column in _VECTOR_REGISTRY_COLUMNS
        )
        if columns != expected_columns:
            raise MemoryPortabilityError(
                "database_schema_invalid",
                "A memory vector registry contains an unsupported schema.",
            )
        index = objects.get(("index", index_name))
        if index is None or index[0] != registry:
            raise MemoryPortabilityError(
                "database_schema_invalid",
                "A memory vector registry is missing its model index.",
            )
        index_columns = tuple(
            str(row[2]) for row in connection.execute(f'PRAGMA index_info("{index_name}")')
        )
        if index_columns != ("embedding_model",):
            raise MemoryPortabilityError(
                "database_schema_invalid",
                "A memory vector registry contains an unsupported index.",
            )
        root_pattern = re.compile(rf"{re.escape(vec_prefix)}_[0-9a-f]{{12}}")
        roots = {
            name: _approved_dimension(name, sql, partitioned=partitioned)
            for (kind, name), (owner, sql) in family.items()
            if kind == "table" and owner == name and root_pattern.fullmatch(name)
        }
        for dimension, table in connection.execute(
            f'SELECT DISTINCT embedding_dim, vec_table FROM "{registry}"'
        ):
            if table not in roots or dimension != roots[table]:
                raise MemoryPortabilityError(
                    "database_schema_invalid",
                    "A memory vector registry does not match its vector table.",
                )
        _check_vector_objects(family, roots, partitioned=partitioned)
        allowed.update(family)
        allowed.add(registry_key)
        allowed.add(("index", index_name))
    return allowed


def _approved_dimension(name: str, sql: str, *, partitioned: bool) -> int:
    partition = ", user_id text partition key" if partitioned else ""
    identifier = re.escape(name)
    match = re.fullmatch(
        rf'create virtual table (?:"{identifier}"|{identifier}) using vec0\('
        rf"embedding float\[([0-9]{{1,5}})\]{partition}\)",
        sql,
    )
    if match is None or not (1 <= int(match[1]) <= _MAX_VECTOR_DIMENSION):
        raise MemoryPortabilityError(
            "database_schema_invalid",
            "A memory vector table contains an unsupported schema.",
        )
    return int(match[1])


def _check_vector_objects(
    family: dict[tuple[str, str], tuple[str, str]],
    roots: dict[str, int],
    *,
    partitioned: bool,
) -> None:
    if not family:
        return
    partition = ", user_id text partition key" if partitioned else ""
    with closing(sqlite3.connect(":memory:")) as reference:
        _load_sqlite_vec(reference)
        for name, dimension in roots.items():
            # Names and dimensions passed the host grammar. Only this template runs here.
            reference.execute(
                f'CREATE VIRTUAL TABLE "{name}" USING vec0(embedding float[{dimension}]{partition})'
            )
        expected = schema_inventory(reference)
    # The root grammar accepts either quoted or bare names. For every generated
    # object compare its type, name, owning table and normalized schema SQL.
    if family.keys() != expected.keys() or any(
        family[key] != signature for key, signature in expected.items() if key[1] not in roots
    ):
        raise MemoryPortabilityError(
            "database_schema_invalid",
            "A memory vector index contains an unsupported schema.",
        )
