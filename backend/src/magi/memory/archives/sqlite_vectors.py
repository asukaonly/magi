"""Typed local vector projections for retained, authorized originals."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..embedding.ports import LocalVector
from .catalogue import _open
from .vectors import RetainedVectors


def batch_day(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).strftime("%Y-%m-%d")


def read_local(
    root: Path, versions: Mapping[str, float], profile_id: str, dimension: int,
) -> dict[str, list[LocalVector]]:
    """Read complete blocks for exact revisions. Missing projections are rebuildable."""
    if not versions or dimension <= 0:
        return {}
    groups: dict[str, list[str]] = defaultdict(list)
    for key, timestamp in versions.items():
        groups[batch_day(timestamp)].append(key)
    result: dict[str, list[LocalVector]] = {}
    for day, ids in groups.items():
        with closing(_open(root / f"{day}.db")) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='retained_vectors'").fetchone():
                continue
            for start in range(0, len(ids), 256):
                batch = ids[start:start + 256]
                sql = f"""SELECT v.event_id,e.archived_at,v.chunks,v.embedding
                    FROM retained_vectors v JOIN archived_l1_events e USING(event_id)
                    WHERE v.event_id IN ({','.join('?' for _ in batch)})
                      AND profile_id=? AND dimension=? AND chunks>0
                      AND length(embedding)=4*chunks*dimension AND length(embedding)<=?"""
                for key, revision, count, blob in db.execute(sql, (*batch, profile_id, dimension, MAX_BLOCK_BYTES)):
                    if revision != versions[key] or not isinstance(blob, bytes):
                        continue
                    matrix = np.frombuffer(blob, dtype="<f4").reshape(count, dimension)
                    if np.isfinite(matrix).all() and np.all(np.linalg.norm(matrix, axis=1) > 0):
                        result[key] = list(matrix)
    return result


MAX_BLOCK_BYTES = 16 * 1024 * 1024


def encode_blocks(vectors: RetainedVectors) -> list[tuple[str, str, int, int, bytes]]:
    rows = []
    for key, chunks in vectors.documents.items():
        if not chunks or len(chunks) * vectors.dimension * 4 > MAX_BLOCK_BYTES:
            continue
        matrix = np.asarray(chunks, dtype="<f4")
        if matrix.shape != (len(chunks), vectors.dimension) or not np.isfinite(matrix).all():
            continue
        rows.append((key, vectors.profile_id, vectors.dimension, len(chunks), matrix.tobytes()))
    return rows
