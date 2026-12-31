"""Embedding helper functions for L3 summary storage."""

from __future__ import annotations

from typing import Any, Dict, cast

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...embedding.chunking import ChunkedText, chunk_text
from ...embedding.embedding_text_builders import build_l3_embedding_text
from ...embedding.ports import VectorSearchHit
from ..storage.schema import SUMMARY_CHUNKS_TABLE

EMBEDDING_TEXT_BUILDER_VERSION = "l3_summary_v1"


def get_embedding_text(summary: Dict[str, Any]) -> str:
    return cast(str, build_l3_embedding_text(summary))


def build_summary_embedding_chunks(summary: Dict[str, Any]) -> list[ChunkedText]:
    return cast(list[ChunkedText], chunk_text(get_embedding_text(summary)))


def chunk_id_for_summary(summary_id: str, chunk_index: int) -> str:
    return f"{summary_id}::chunk-{chunk_index}"


def fold_summary_chunk_hits(
    *,
    hits: list[VectorSearchHit],
    chunk_rows: list[aiosqlite.Row],
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    chunk_by_id = {str(row["chunk_id"]): row for row in chunk_rows}
    summary_ids: list[str] = []
    matched_chunks: dict[str, list[dict[str, Any]]] = {}
    for hit in hits:
        row = chunk_by_id.get(hit.entity_id)
        if row is None:
            continue
        summary_id = str(row["summary_id"])
        if summary_id not in matched_chunks:
            summary_ids.append(summary_id)
            matched_chunks[summary_id] = []
        matched_chunks[summary_id].append(
            {
                "chunk_id": str(row["chunk_id"]),
                "chunk_index": int(row["chunk_index"]),
                "text": str(row["chunk_text"]),
                "char_start": int(row["char_start"]),
                "char_end": int(row["char_end"]),
                "distance": float(hit.distance),
            }
        )
    return summary_ids, matched_chunks


async def fetch_summary_chunk_rows_by_ids(
    *, db_path: str, chunk_ids: list[str]
) -> list[aiosqlite.Row]:
    if not chunk_ids:
        return []
    placeholders = ", ".join("?" for _ in chunk_ids)
    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            f"""
            SELECT chunk_id, summary_id, chunk_index, chunk_text, char_start, char_end
            FROM {SUMMARY_CHUNKS_TABLE}
            WHERE chunk_id IN ({placeholders})
            """,
            tuple(chunk_ids),
        ) as cursor:
            return cast(list[aiosqlite.Row], await cursor.fetchall())
