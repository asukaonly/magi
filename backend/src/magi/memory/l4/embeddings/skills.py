"""Embedding helper functions for L4 procedural memory."""

from __future__ import annotations

from typing import Any, cast

import aiosqlite

from ....core.sqlite import sqlite_connection_async
from ...embedding.chunking import ChunkedText, chunk_text
from ...embedding.embedding_text_builders import build_l4_embedding_text
from ...embedding.ports import VectorSearchHit
from ..source_event_governance import workflow_predicate
from ..table_names import SKILL_CHUNKS_TABLE


def build_skill_embedding_text(
    *,
    skill_name: str,
    skill_category: str,
) -> str:
    return cast(
        str,
        build_l4_embedding_text(
            skill_name=skill_name,
            skill_category=skill_category,
        ),
    )


def chunk_id_for_skill(skill_id: str, chunk_index: int) -> str:
    return f"{skill_id}::chunk-{chunk_index}"


def build_skill_embedding_chunks(*, skill_id: str, text: str) -> list[ChunkedText]:
    chunks = chunk_text(text)
    return [
        ChunkedText(
            chunk_id=chunk_id_for_skill(skill_id, chunk.chunk_index),
            text=chunk.text,
            chunk_index=chunk.chunk_index,
            char_start=chunk.char_start,
            char_end=chunk.char_end,
            token_estimate=chunk.token_estimate,
        )
        for chunk in chunks
    ]


def fold_skill_chunk_hits(
    *,
    hits: list[VectorSearchHit],
    chunk_rows: list[aiosqlite.Row],
) -> tuple[list[str], dict[str, list[dict[str, Any]]]]:
    chunk_by_id = {str(row["chunk_id"]): row for row in chunk_rows}
    skill_ids: list[str] = []
    matched_chunks: dict[str, list[dict[str, Any]]] = {}
    for hit in hits:
        row = chunk_by_id.get(hit.entity_id)
        if row is None:
            continue
        skill_id = str(row["skill_id"])
        if skill_id not in matched_chunks:
            skill_ids.append(skill_id)
            matched_chunks[skill_id] = []
        matched_chunks[skill_id].append(
            {
                "chunk_id": str(row["chunk_id"]),
                "chunk_index": int(row["chunk_index"]),
                "text": str(row["chunk_text"]),
                "char_start": int(row["char_start"]),
                "char_end": int(row["char_end"]),
                "distance": float(hit.distance),
            }
        )
    return skill_ids, matched_chunks


async def fetch_skill_chunk_rows_by_ids(
    *, db_path: str, chunk_ids: list[str]
) -> list[aiosqlite.Row]:
    if not chunk_ids:
        return []
    placeholders = ", ".join("?" for _ in chunk_ids)
    async with sqlite_connection_async(db_path) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            f"""
            SELECT chunks.chunk_id, chunks.skill_id, chunks.chunk_index,
                   chunks.chunk_text, chunks.char_start, chunks.char_end
            FROM {SKILL_CHUNKS_TABLE} AS chunks
            JOIN procedural_skills AS skills ON skills.skill_id = chunks.skill_id
            WHERE chunks.chunk_id IN ({placeholders})
              AND {workflow_predicate("skills")}
              AND skills.embedding_status = 'ready'
            """,
            tuple(chunk_ids),
        ) as cursor:
            return cast(list[aiosqlite.Row], await cursor.fetchall())
