"""Versioned, bounded physical read plans for dense sqlite-vec batches."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import sys

import aiosqlite
import numpy as np
from numpy.typing import NDArray

from .ports import LocalVector

# Only the bundled release layout is known. Unknown tables use vec0 point reads.
_BLOCK_ROWS = 1024
_BLOCK_VERSION = "0.1.9"
_WORK_BYTES = 8 * 1024 * 1024
_MAX_PLANS = 2048
_MAX_LOCATIONS = 1_200_000
Key = tuple[str, str, int, bytes]


@dataclass(frozen=True, slots=True)
class _Locations:
    positions: NDArray[np.uint16]
    slots: NDArray[np.uint16]
    rowids: NDArray[np.int64]
    slices: tuple[slice, slice] | None


@dataclass(frozen=True, slots=True)
class BlockPlan:
    version: int
    changes: int
    locations: dict[int, _Locations]
    count: int


class BlockPlans:
    """An index handle owns only hashes and physical offsets, never raw blobs."""

    def __init__(self, extension_version: str) -> None:
        self.extension_version = extension_version
        self._entries: OrderedDict[Key, BlockPlan] = OrderedDict()
        self._size = 0

    def get(self, key: Key) -> BlockPlan | None:
        plan = self._entries.get(key)
        if plan is not None:
            self._entries.move_to_end(key)
        return plan

    def remember(self, key: Key, plan: BlockPlan) -> None:
        if old := self._entries.pop(key, None):
            self._size -= old.count
        self._entries[key] = plan
        self._size += plan.count
        while self._size > _MAX_LOCATIONS or len(self._entries) > _MAX_PLANS:
            self._size -= self._entries.popitem(last=False)[1].count


async def _reuse(
    db: aiosqlite.Connection, table: str, plan: BlockPlan, block_bytes: int,
) -> list[aiosqlite.Row]:
    # The check and reads share one SQLite statement snapshot. The version
    # fences commits from other handles and total_changes fences this handle.
    rows = await db.execute_fetchall(
        f"""SELECT c.chunk_id, c.validity, c.rowids, v.vectors
            FROM json_each(?) AS requested
            CROSS JOIN "{table}_chunks" AS c ON c.chunk_id = requested.value
            CROSS JOIN "{table}_vector_chunks00" AS v ON v.rowid = +c.chunk_id
            WHERE (SELECT data_version FROM pragma_data_version) = ? AND total_changes() = ?
              AND c.size = ? AND length(v.vectors) = ?""",
        (json.dumps(list(plan.locations)), plan.version, plan.changes, _BLOCK_ROWS, block_bytes),
    )
    return list(rows)


async def read_blocks(
    db: aiosqlite.Connection, plans: BlockPlans, *, registry: str, column: str, table: str,
    model_key: str, dimension: int, ids: list[str],
) -> tuple[list[aiosqlite.Row], Key, BlockPlan | None] | None:
    """Read dense slabs under the same statement snapshot as their registry.

    The block count is checked *before* loading blobs. A scattered batch must
    never turn a few hundred point reads into hundreds of multi-MiB blobs.
    The unary plus removes SQLite's integer affinity on the join operand so
    the untyped vec0 blob primary key uses its index.
    """
    block_bytes = _BLOCK_ROWS * dimension * 4
    max_blocks = min(_WORK_BYTES // block_bytes, max(1, len(ids) // 128))
    if (not max_blocks or sys.byteorder != "little"
            or plans.extension_version != _BLOCK_VERSION):
        return None
    encoded = json.dumps(ids)
    key = (table, model_key, dimension, hashlib.sha256(encoded.encode()).digest())
    if plan := plans.get(key):
        cached = await _reuse(db, table, plan, block_bytes)
        if len(cached) == len(plan.locations):
            return cached, key, plan
    info = await db.execute_fetchall(
        "SELECT name FROM sqlite_schema WHERE type='table' AND name IN (?, ?, ?, ?)",
        tuple(table + suffix for suffix in ("_info", "_chunks", "_rowids", "_vector_chunks00")),
    )
    if len(list(info)) != 4:
        return None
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
            SELECT b.chunk_id, c.validity, c.rowids, v.vectors, b.positions, b.offsets, b.keys,
                   (SELECT data_version FROM pragma_data_version), total_changes()
            FROM blocks AS b
            LEFT JOIN "{table}_chunks" AS c ON c.chunk_id = b.chunk_id AND c.size = ?
            LEFT JOIN "{table}_vector_chunks00" AS v ON v.rowid = +b.chunk_id
                AND length(v.vectors) = ?
            WHERE (SELECT count(*) FROM blocks) <= ?
              AND (SELECT value FROM "{table}_info" WHERE key = 'CREATE_VERSION') = ?
              AND vec_version() = ?""",
        (encoded, model_key, dimension, table, _BLOCK_ROWS, block_bytes,
         max_blocks, "v" + _BLOCK_VERSION, "v" + _BLOCK_VERSION),
    )
    blocks = list(rows)
    return (blocks, key, None) if blocks else None


def _runs(
    positions: NDArray[np.uint16], offsets: NDArray[np.int64],
) -> tuple[slice, slice] | None:
    """Contiguous time windows often cover whole runs in reverse write order."""
    if len(offsets) < 4 or not (positions[1:] == positions[:-1] + 1).all():
        return None
    dest = slice(int(positions[0]), int(positions[-1]) + 1)
    if (offsets[1:] == offsets[:-1] + 1).all():
        return dest, slice(int(offsets[0]), int(offsets[-1]) + 1)
    if (offsets[1:] == offsets[:-1] - 1).all():
        return dest, slice(int(offsets[0]), int(offsets[-1]) - 1 if offsets[-1] else None, -1)
    return None


def dense_matrix(
    blocks: list[aiosqlite.Row], plan: BlockPlan | None, ids: list[str], dimension: int,
) -> tuple[list[str], LocalVector, BlockPlan | None] | None:
    """Copy only verified, authorized offsets into the scoring matrix."""
    matrix = np.empty((len(ids), dimension), dtype=np.float32)
    present = np.zeros(len(ids), dtype=np.bool_)
    locations: dict[int, _Locations] = {}
    for row in blocks:
        block, validity, rowids, vectors = row[:4]
        if (validity is None or len(validity) != _BLOCK_ROWS // 8
                or rowids is None or len(rowids) != _BLOCK_ROWS * 8 or vectors is None):
            return None
        if plan is None:
            if row[5] is None:
                return None
            order = np.fromstring(row[4], dtype=np.uint16, sep=",")
            offsets = np.fromstring(row[5], dtype=np.int64, sep=",")
            expected = np.fromstring(row[6], dtype=np.int64, sep=",")
            if (len(order) != len(offsets) or len(offsets) != len(expected)
                    or np.any(offsets < 0) or np.any(offsets >= _BLOCK_ROWS)):
                return None
            loc = _Locations(order, offsets.astype(np.uint16), expected, _runs(order, offsets))
            locations[block] = loc
        else:
            loc = plan.locations[block]
        valid = np.unpackbits(np.frombuffer(validity, dtype=np.uint8), bitorder="little")
        if not valid[loc.slots].all() or not np.array_equal(np.frombuffer(rowids, "<i8")[loc.slots], loc.rowids):
            return None
        source = np.frombuffer(vectors, "<f4").reshape(_BLOCK_ROWS, dimension)
        if loc.slices:
            matrix[loc.slices[0]] = source[loc.slices[1]]
        else:
            matrix[loc.positions] = source[loc.slots]
        if plan is None:
            present[loc.positions] = True
    if plan is None and not present.all():
        return [ids[i] for i in np.flatnonzero(present)], matrix[present], None
    if plan is None:
        plan = BlockPlan(blocks[0][7], blocks[0][8], locations, len(ids))
    return ids, matrix, plan
