"""Bounded exact cosine plans for authorized sqlite-vec rows."""
from __future__ import annotations

import asyncio
from itertools import islice
import json
import math
import sys
from typing import Any, cast

import aiosqlite
import numpy as np
import sqlite_vec

from .local_cosine import normalize_rows, query_scores
from .ports import LocalScores, LocalVector

# The bundled vec0 layout is a private physical optimization. Other layouts
# always use vec0's point API. Neither plan truncates the authorized population.
_BLOCK_ROWS = 1024
_BLOCK_VERSION = "0.1.9"
_WORK_BYTES = 8 * 1024 * 1024
_MAX_CHILDREN = 2048


async def _blocks(
    db: aiosqlite.Connection, *, registry: str, column: str, table: str,
    model_key: str, dimension: int, ids: list[str],
) -> list[aiosqlite.Row]:
    """Read dense slabs under the same statement snapshot as their registry.

    The block count is checked *before* loading blobs. A scattered batch must
    never turn a few hundred point reads into hundreds of multi-MiB blobs.
    The unary plus removes SQLite's integer affinity on the join operand so
    the untyped vec0 blob primary key uses its index.
    """
    block_bytes = _BLOCK_ROWS * dimension * 4
    max_blocks = min(_WORK_BYTES // block_bytes, max(1, len(ids) // 128))
    if (not max_blocks or sys.byteorder != "little"
            or sqlite_vec.__version__ != _BLOCK_VERSION):
        return []
    info = await db.execute_fetchall(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name IN (?, ?, ?, ?)",
        tuple(table + suffix for suffix in ("_info", "_chunks", "_rowids", "_vector_chunks00")),
    )
    if len(list(info)) != 4:
        return []
    rows = await db.execute_fetchall(
        f"""WITH blocks AS MATERIALIZED (
                SELECT m.chunk_id, group_concat(ids.key) AS positions,
                       group_concat(m.chunk_offset) AS offsets, group_concat(r.vec_rowid) AS keys
                FROM json_each(?) AS ids
                CROSS JOIN {registry} AS r ON r.{column} = ids.value
                LEFT JOIN "{table}_rowids" AS m ON m.rowid = r.vec_rowid
                WHERE r.embedding_model = ? AND r.embedding_dim = ? AND r.vec_table = ?
                GROUP BY m.chunk_id
            )
            SELECT b.positions, b.offsets, b.keys, c.validity, c.rowids, v.vectors
            FROM blocks AS b
            LEFT JOIN "{table}_chunks" AS c ON c.chunk_id = b.chunk_id AND c.size = ?
            LEFT JOIN "{table}_vector_chunks00" AS v ON v.rowid = +b.chunk_id
                AND length(v.vectors) = ?
            WHERE (SELECT count(*) FROM blocks) <= ?
              AND (SELECT value FROM "{table}_info" WHERE key = 'CREATE_VERSION') = ?
              AND vec_version() = ?""",
        (json.dumps(ids), model_key, dimension, table, _BLOCK_ROWS, block_bytes,
         max_blocks, "v" + _BLOCK_VERSION, "v" + _BLOCK_VERSION),
    )
    return list(rows)


def _dense_matrix(
    blocks: list[aiosqlite.Row], ids: list[str], dimension: int,
) -> tuple[list[str], LocalVector] | None:
    """Copy only verified, authorized offsets into the scoring matrix."""
    matrix = np.empty((len(ids), dimension), dtype=np.float32)
    present = np.zeros(len(ids), dtype=np.bool_)
    for positions, offsets, keys, validity, rowids, vectors in blocks:
        if (offsets is None or validity is None or len(validity) != _BLOCK_ROWS // 8
                or rowids is None or len(rowids) != _BLOCK_ROWS * 8 or vectors is None):
            return None
        order = np.fromstring(positions, dtype=np.int64, sep=",")
        slots = np.fromstring(offsets, dtype=np.int64, sep=",")
        expected = np.fromstring(keys, dtype=np.int64, sep=",")
        if (len(order) != len(slots) or len(slots) != len(expected)
                or np.any(slots < 0) or np.any(slots >= _BLOCK_ROWS)):
            return None
        valid = np.unpackbits(np.frombuffer(validity, dtype=np.uint8), bitorder="little")
        if not valid[slots].all() or not np.array_equal(np.frombuffer(rowids, "<i8")[slots], expected):
            return None
        matrix[order] = np.frombuffer(vectors, "<f4").reshape(_BLOCK_ROWS, dimension)[slots]
        present[order] = True
    if present.all():
        return ids, matrix
    return [ids[i] for i in np.flatnonzero(present)], matrix[present]


def _score(
    ids: list[str], matrix: LocalVector, parents: dict[str, str], query: list[float],
    result: LocalScores,
) -> None:
    if not ids:
        return
    normalize_rows(matrix)
    values = query_scores(matrix, query)
    for key, score in zip(ids, values.tolist(), strict=True):
        parent = parents[key]
        count = result.counts.get(parent, 0)
        result.counts[parent] = count + 1
        # Match maximum.reduceat, including non-finite evidence, across batches.
        if not count or math.isnan(score) or score >= result.scores[parent]:
            result.scores[parent] = score


class SqliteVecScoringMixin:
    """Keep vector transport, batch size and the physical layout inside SQLite."""

    async def local_vector_revision(self) -> tuple[object, ...]:
        host = cast(Any, self)
        await host.initialize()
        async with host._db_lock:
            db = host._require_db()
            # data_version covers commits on *other* connections. total_changes
            # covers this handle, and the token prevents ABA after reopen.
            [(version,)] = await db.execute_fetchall("PRAGMA data_version")
            return host._read_token, version, db.total_changes

    async def score_local_vectors(
        self, *, parents: dict[str, str], model_key: str, dimension: int, query: list[float]
    ) -> LocalScores:
        if dimension <= 0 or len(query) != dimension:
            raise ValueError("Query vector dimension does not match the local index")
        host = cast(Any, self)
        result = LocalScores({}, {})
        batch_size = min(_MAX_CHILDREN, max(1, _WORK_BYTES // (4 * dimension)))
        chunks = iter(parents)
        while ids := list(islice(chunks, batch_size)):
            dense = None
            if len(ids) >= 128:
                await host.initialize()
                async with host._db_lock:
                    blocks = await _blocks(
                        host._require_db(), registry=host._registry_table, column=host._entity_column,
                        table=host._vec_table_name(model_key, dimension), model_key=model_key,
                        dimension=dimension, ids=ids,
                    )
                if blocks:
                    dense = await asyncio.to_thread(_dense_matrix, blocks, ids, dimension)
                del blocks
            if dense is not None:
                found, matrix = dense
            else:
                vectors = await host.get_local_vectors(
                    entity_ids=ids, model_key=model_key, dimension=dimension,
                )
                found = [key for key in ids if key in vectors and len(vectors[key]) == dimension]
                matrix = np.asarray([vectors[key] for key in found], dtype=np.float32)
            await asyncio.to_thread(_score, found, matrix, parents, query, result)
        return result
