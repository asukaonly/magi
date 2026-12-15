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
    parents: dict[str, str], query: list[float], result: LocalScores,
) -> tuple[bool, BlockPlan | None]:
    matrix = dense_matrix(blocks, plan, ids, dimension)
    if matrix is None:
        return False, None
    found, values, layout = matrix
    _score(found, values, parents, query, result)
    return True, layout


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
                    used, layout = await asyncio.to_thread(
                        _score_blocks, blocks, plan, ids, dimension, parents, query, result,
                    )
                    del dense, blocks
                    if used:
                        if layout is not None and plan is None:
                            plans.remember(key, layout)
                        continue
            vectors = await host.get_local_vectors(
                entity_ids=ids, model_key=model_key, dimension=dimension,
            )
            found = [key for key in ids if key in vectors and len(vectors[key]) == dimension]
            matrix = np.asarray([vectors[key] for key in found], dtype=np.float32)
            await asyncio.to_thread(_score, found, matrix, parents, query, result)
        return result
