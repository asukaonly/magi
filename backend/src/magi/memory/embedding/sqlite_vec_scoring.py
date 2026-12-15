"""Bounded exact cosine plans for authorized sqlite-vec rows."""
from __future__ import annotations

import asyncio
from itertools import islice
import math
from typing import Any, cast

import aiosqlite
import numpy as np

from .local_cosine import normalize_rows, query_scores
from .ports import LocalScores, LocalVector
from .sqlite_vec_blocks import BlockPlan, dense_matrix, read_blocks

_WORK_BYTES = 8 * 1024 * 1024
_MAX_CHILDREN = 2048


def _score_blocks(
    blocks: list[aiosqlite.Row], plan: BlockPlan | None, ids: list[str], dimension: int,
    query: list[float],
) -> tuple[list[str], LocalVector, BlockPlan | None] | None:
    matrix = dense_matrix(blocks, plan, ids, dimension)
    if matrix is None:
        return None
    found, values, layout = matrix
    normalize_rows(values)
    return found, query_scores(values, query), layout


def _score_points(
    ids: list[str], vectors: dict[str, LocalVector], dimension: int, query: list[float],
) -> tuple[list[str], LocalVector]:
    found = [key for key in ids if key in vectors and len(vectors[key]) == dimension]
    if not found:
        return [], np.empty(0, dtype=np.float32)
    matrix = np.asarray([vectors[key] for key in found], dtype=np.float32)
    normalize_rows(matrix)
    return found, query_scores(matrix, query)


async def _score_page(
    host: Any, ids: list[str], model_key: str, dimension: int, query: list[float],
) -> tuple[list[str], LocalVector]:
    if len(ids) >= 128:
        if not host._initialized:
            await host.initialize()
        async with host._db_lock:
            plans = host._block_plans
            dense = await read_blocks(
                host._require_db(), plans, registry=host._registry_table,
                column=host._entity_column, table=host._vec_table_name(model_key, dimension),
                model_key=model_key, dimension=dimension, ids=ids,
            )
        if dense is not None:
            blocks, key, plan = dense
            batch = await asyncio.to_thread(_score_blocks, blocks, plan, ids, dimension, query)
            if batch is not None:
                found, scores, layout = batch
                if layout is not None and plan is None:
                    plans.remember(key, layout)
                return found, scores
    vectors = await host.get_local_vectors(entity_ids=ids, model_key=model_key, dimension=dimension)
    return await asyncio.to_thread(_score_points, ids, vectors, dimension, query)


def _batch_size(dimension: int, query: list[float]) -> int:
    if dimension <= 0 or len(query) != dimension:
        raise ValueError("Query vector dimension does not match the local index")
    return min(_MAX_CHILDREN, max(1, _WORK_BYTES // (4 * dimension)))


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
        result = LocalScores({}, {})
        batch_size = _batch_size(dimension, query)
        chunks = iter(parents)
        while ids := list(islice(chunks, batch_size)):
            found, values = await _score_page(self, ids, model_key, dimension, query)
            for key, score in zip(found, values.tolist(), strict=True):
                parent = parents[key]
                count = result.counts.get(parent, 0)
                result.counts[parent] = count + 1
                # Match maximum.reduceat even for non-finite evidence across work units.
                if not count or math.isnan(score) or score >= result.scores[parent]:
                    result.scores[parent] = score
        return result

    async def score_ordered_vectors(
        self, *, entity_ids: list[str], model_key: str, dimension: int, query: list[float],
    ) -> tuple[LocalVector, int]:
        """Avoid a second ID map and parent reduction for one-to-one batches."""
        size = _batch_size(dimension, query)
        result = np.full(len(entity_ids), np.nan, dtype=np.float32)
        count = 0
        for offset in range(0, len(entity_ids), size):
            ids = entity_ids[offset:offset + size]
            found, values = await _score_page(self, ids, model_key, dimension, query)
            count += len(found)
            if len(found) == len(ids):
                result[offset:offset + len(ids)] = values
            else:
                available = dict(zip(found, values, strict=True))
                result[offset:offset + len(ids)] = [available.get(key, np.nan) for key in ids]
        return result, count
