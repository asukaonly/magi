"""Request-local vectors for already authorized retained originals."""
from __future__ import annotations

import asyncio
from collections.abc import Iterator
from itertools import islice
import time
from typing import Any

import numpy as np
from magi_plugin_sdk.storage_models.embedding_profile import EmbeddingProfile
from magi_plugin_sdk.storage_models.event_text import build_l1_projection_text

from ...embedding.chunking import chunk_sentences
from ...embedding.ports import LocalVector, LocalVectorReader
from .common import EMBEDDING_TEXT_BUILDER_VERSION, L1EventEmbeddingHostProtocol

_BATCH_SIZE = 16


def retained_text(event: dict[str, Any]) -> str:
    metadata = event.get("metadata_json")
    projection = metadata.get("projection") if isinstance(metadata, dict) else None
    text: str = build_l1_projection_text(
        event["content"], projection if isinstance(projection, dict) else {},
    )
    return text


def _chunks(events: list[dict[str, Any]]) -> Iterator[tuple[str, str, int]]:
    for event in events:
        chunks = chunk_sentences(retained_text(event))
        for chunk in chunks:
            yield event["event_id"], chunk.text, len(chunks)


async def retained_vectors(
    store: L1EventEmbeddingHostProtocol,
    events: list[dict[str, Any]],
    *,
    profile: EmbeddingProfile,
    deadline: float | None = None,
) -> dict[str, list[LocalVector]]:
    """Encode only complete originals. The caller owns scope checks and final reauthorization."""
    service, index = store._embedding_service, store._vector_index
    if (
        not events or not store._vectors_enabled() or profile.identity_kind != "local"
        or not isinstance(index, LocalVectorReader) or index.local_vector_reads is not True
        or service is None or not callable(getattr(service, "embed_local_documents", None))
    ):
        return {}
    vectors: dict[str, list[LocalVector]] = {}
    # Keep no text or vector cache beyond this authorized request. Never reuse a
    # partial document as if its unchecked chunks had participated in ranking.
    pending: list[LocalVector] = []
    iterator = _chunks(events)
    while deadline is None or time.monotonic() < deadline:
        batch = list(islice(iterator, _BATCH_SIZE))
        if not batch:
            break
        if not store._vectors_enabled():
            return {}
        try:
            remaining = None if deadline is None else deadline - time.monotonic()
            results = await asyncio.wait_for(
                service.embed_local_documents([text for _, text, _ in batch]), timeout=remaining,
            )
        except (asyncio.TimeoutError, OSError, RuntimeError, ValueError):
            break
        if len(results) != len(batch):
            break
        for (key, _, count), result in zip(batch, results, strict=True):
            if result is None:
                return vectors
            indexed = service.result_for_index(result, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
            if indexed.index_identity != profile.profile_id or len(result.vector) != profile.dimension:
                return {}
            vector = np.asarray(result.vector, dtype=np.float32)
            if not np.isfinite(vector).all() or not np.linalg.norm(vector):
                return vectors
            pending.append(vector)
            if len(pending) == count:
                vectors[key] = pending
                pending = []
    return vectors
