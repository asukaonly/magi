"""Search helpers for sqlite-vec backed memory indexes."""

from __future__ import annotations

import json
from math import isfinite
from typing import Any, cast

import numpy as np
import sqlite_vec

from .embedding_service import EmbeddingResult
from .ports import LocalVector, VectorSearchHit
from .scoped_search import ScopedParents, nearest_parents, scan_distances
from .sqlite_vec_types import _deserialize_float32_blob


# vec0 rejects KNN searches above this limit, including chunk overfetch from L1.
_SQLITE_VEC_MAX_K = 4096


class SqliteVecSearchMixin:
    """Nearest-neighbor and raw-vector reads for sqlite-vec indexes."""

    async def search(
        self,
        *,
        embedding: EmbeddingResult,
        limit: int,
        max_distance: float | None = None,
        partition_value: str | None = None,
    ) -> list[VectorSearchHit]:
        host = cast(Any, self)
        await host.initialize()
        vec_table = host._vec_table_name(host._embedding_model_key(embedding), embedding.dimension)
        async with host._db_lock:
            db = host._require_db()
            if not await host._table_exists(db, vec_table):
                return []

            search_limit = min(_SQLITE_VEC_MAX_K, max(1, int(limit)))
            clauses = ["embedding MATCH ?", "k = ?"]
            params: list[Any] = [sqlite_vec.serialize_float32(embedding.vector), search_limit]
            if max_distance is not None:
                clauses.append("distance < ?")
                params.append(float(max_distance))
            if partition_value is not None and host._partition_key_column:
                clauses.append(f"{host._partition_key_column} = ?")
                params.append(partition_value)
            where = " AND ".join(clauses)
            sql = f'SELECT rowid, distance FROM "{vec_table}" WHERE {where} ORDER BY distance'

            async with db.execute(sql, tuple(params)) as cursor:
                vector_rows = await cursor.fetchall()

            if not vector_rows:
                return []

            rowids = [int(row["rowid"]) for row in vector_rows]
            placeholders = ", ".join("?" for _ in rowids)
            async with db.execute(
                f"SELECT vec_rowid, {host._entity_column} FROM {host._registry_table} WHERE vec_rowid IN ({placeholders})",
                tuple(rowids),
            ) as cursor:
                registry_rows = await cursor.fetchall()

        entity_by_rowid = {
            int(row["vec_rowid"]): str(row[host._entity_column]) for row in registry_rows
        }
        hits: list[VectorSearchHit] = []
        for row in vector_rows:
            entity_id = entity_by_rowid.get(int(row["rowid"]))
            if entity_id is None:
                continue
            hits.append(VectorSearchHit(entity_id=entity_id, distance=float(row["distance"])))
        return hits

    async def scoped_neighbors(
        self, *, embedding: EmbeddingResult, parents: ScopedParents, limit: int,
        partition_value: str | None, max_distance: float | None,
    ) -> list[VectorSearchHit]:
        """Use a short exact vec0 prefix only when it proves the scoped result."""
        if (parents.intersect is not None and parents.size_hint > _SQLITE_VEC_MAX_K
                and limit < _SQLITE_VEC_MAX_K):
            # Both readers use L2. vec0 may choose arbitrarily among equal
            # distances. A strictly worse last row rules out unseen ties at K.
            # A short registry join alone never proves the scope was exhausted.
            pool = await self.search(
                embedding=embedding, partition_value=partition_value,
                limit=min(_SQLITE_VEC_MAX_K, max(96, 4 * limit)),
            )
            if pool and isfinite(pool[-1].distance):
                allowed = await parents.intersect([hit.entity_id for hit in pool])
                best = nearest_parents(pool, allowed, limit, max_distance)
                if len(best) == limit and best[-1].distance < pool[-1].distance:
                    return best
        return await scan_distances(
            lambda ids: self.distances(embedding=embedding, entity_ids=ids, partition_value=partition_value),
            parents=parents, limit=limit, max_distance=max_distance, batch_size=2048,
        )

    async def distances(
        self, *, embedding: EmbeddingResult, entity_ids: list[str], partition_value: str | None,
    ) -> list[VectorSearchHit]:
        """Score a bounded list of allowed IDs without truncating to vec0's global K."""
        if not entity_ids:
            return []
        host = cast(Any, self)
        await host.initialize()
        model = host._embedding_model_key(embedding)
        table = host._vec_table_name(model, embedding.dimension)
        params: list[Any] = [
            json.dumps(entity_ids), model, embedding.dimension, table,
            sqlite_vec.serialize_float32(embedding.vector),
        ]
        partition = ""
        if partition_value is not None and host._partition_key_column:
            partition = f"WHERE v.{host._partition_key_column} = ?"
            params.append(partition_value)
        async with host._db_lock:
            db = host._require_db()
            if not await host._table_exists(db, table):
                return []
            # Point reads in physical order avoid scanning the whole vector
            # table for each narrow date window and keep vector blobs in SQL.
            rows = await db.execute_fetchall(
                f"""WITH wanted AS MATERIALIZED (
                        SELECT r.{host._entity_column} AS entity_id, r.vec_rowid
                        FROM json_each(?) AS ids
                        CROSS JOIN {host._registry_table} AS r ON r.{host._entity_column} = ids.value
                        WHERE r.embedding_model = ? AND r.embedding_dim = ? AND r.vec_table = ?
                        ORDER BY r.vec_rowid
                    )
                    SELECT wanted.entity_id, vec_distance_l2(v.embedding, ?)
                    FROM wanted CROSS JOIN "{table}" AS v ON v.rowid = wanted.vec_rowid
                    {partition}""",
                tuple(params),
            )
        return [VectorSearchHit(entity_id=key, distance=float(distance)) for key, distance in rows]

    async def get_local_vectors(
        self, *, entity_ids: list[str], model_key: str, dimension: int
    ) -> dict[str, LocalVector]:
        """Read selected chunks as immutable float32 views, never Python float lists."""
        if not entity_ids:
            return {}
        host = cast(Any, self)
        await host.initialize()
        table = host._vec_table_name(model_key, dimension)
        async with host._db_lock:
            db = host._require_db()
            if not await host._table_exists(db, table):
                return {}
            # vec0 scans the index for rowid IN (...). Drive point lookups from the
            # authorized IDs, grouped by physical row for locality within this batch.
            rows = await db.execute_fetchall(
                f"""WITH wanted AS MATERIALIZED (
                        SELECT r.{host._entity_column} AS entity_id, r.vec_rowid
                        FROM json_each(?) AS ids
                        CROSS JOIN {host._registry_table} AS r ON r.{host._entity_column} = ids.value
                        WHERE r.embedding_model = ? AND r.embedding_dim = ? AND r.vec_table = ?
                        ORDER BY r.vec_rowid
                    )
                    SELECT wanted.entity_id, v.embedding
                    FROM wanted CROSS JOIN "{table}" AS v ON v.rowid = wanted.vec_rowid""",
                (json.dumps(entity_ids), model_key, dimension, table),
            )
        return {key: np.frombuffer(blob, dtype="<f4") for key, blob in rows}

    async def get_vectors(
        self,
        *,
        entity_ids: list[str],
        model_key: str | None = None,
        dimension: int | None = None,
    ) -> dict[str, list[float]]:
        """Return raw vectors from one embedding identity.

        Callers that compare vectors should always provide ``model_key``. When
        it is omitted, this method only returns vectors if all matching rows
        belong to one unambiguous model-and-dimension identity.
        """
        if not entity_ids:
            return {}
        if dimension is not None and model_key is None:
            raise ValueError("model_key is required when dimension is specified")
        host = cast(Any, self)
        await host.initialize()
        async with host._db_lock:
            db = host._require_db()
            ph = ", ".join("?" for _ in entity_ids)
            clauses = [f"{host._entity_column} IN ({ph})"]
            params: list[Any] = list(entity_ids)
            if model_key is not None:
                clauses.append("embedding_model = ?")
                params.append(str(model_key))
            if dimension is not None:
                clauses.append("embedding_dim = ?")
                params.append(int(dimension))
            async with db.execute(
                f"SELECT {host._entity_column}, vec_rowid, vec_table, "
                f"embedding_model, embedding_dim FROM {host._registry_table} "
                f"WHERE {' AND '.join(clauses)} "
                f"ORDER BY embedding_model, embedding_dim, {host._entity_column}",
                tuple(params),
            ) as cursor:
                registry_rows = await cursor.fetchall()

            if not registry_rows:
                return {}

            identities = {
                (str(row["embedding_model"]), int(row["embedding_dim"])) for row in registry_rows
            }
            if len(identities) != 1:
                return {}

            results: dict[str, list[float]] = {}
            table_groups: dict[str, list[tuple[str, int]]] = {}
            for row in registry_rows:
                table_name = str(row["vec_table"])
                entity_id = str(row[host._entity_column])
                rowid = int(row["vec_rowid"])
                table_groups.setdefault(table_name, []).append((entity_id, rowid))

            for table_name, entries in table_groups.items():
                if not await host._table_exists(db, table_name):
                    continue
                rowids = [rowid for _, rowid in entries]
                rid_ph = ", ".join("?" for _ in rowids)
                async with db.execute(
                    f'SELECT rowid, embedding FROM "{table_name}" WHERE rowid IN ({rid_ph})',
                    tuple(rowids),
                ) as cursor:
                    vec_rows = {int(r["rowid"]): r["embedding"] for r in await cursor.fetchall()}

                for entity_id, rowid in entries:
                    raw = vec_rows.get(rowid)
                    if raw is not None:
                        results[entity_id] = _deserialize_float32_blob(raw)
        return results


__all__ = ["SqliteVecSearchMixin"]
