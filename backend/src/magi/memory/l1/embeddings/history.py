"""Bind local history scoring to the event owner's authorized chunk mapping."""
from __future__ import annotations

from collections import Counter
from collections.abc import AsyncIterator
from dataclasses import dataclass
import math
from typing import Any, cast

import numpy as np
from magi_plugin_sdk.storage_models.embedding_profile import EmbeddingProfile

from ...embedding.ports import LocalVector, LocalVectorScorer, OrderedLocalVectorScorer
from ...retrieval_budget import DEFAULT_BUDGET
from .common import EMBEDDING_TEXT_BUILDER_VERSION, L1EventEmbeddingHostProtocol

_HISTORY_CHUNKS = 500
Scores = tuple[dict[str, float], str]


@dataclass(slots=True)
class HistoryVectorSession:
    """Share a single query encoding and local index identity within a scan."""

    query: str
    identity: tuple[str, int] | None = None
    encoded: list[float] | None = None
    archive_seconds: float = DEFAULT_BUDGET.encode_seconds
    archive_incomplete: bool = False


async def local_profile(
    host: L1EventEmbeddingHostProtocol, session: HistoryVectorSession | None = None,
) -> EmbeddingProfile | None:
    """Bind one encoder space for both raw and storage-side scoring paths."""
    service = host._embedding_service
    if not host._vectors_enabled() or service is None:
        return None
    profile: EmbeddingProfile | None = await service.get_active_profile(
        text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
    )
    if profile is None or profile.identity_kind != "local" or not profile.dimension:
        return None
    if session is None:
        return profile
    identity = (profile.profile_id, profile.dimension)
    if session.identity is not None and session.identity != identity:
        return None
    session.identity = identity
    if session.query and session.encoded is None:
        result = await service.embed_local_query(session.query)
        if result is None or service.result_for_index(
            result, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION,
        ).index_identity != profile.profile_id:
            return None
        session.encoded = result.vector
    return profile


async def visible_chunks(
    host: L1EventEmbeddingHostProtocol, events: list[dict[str, Any]],
) -> AsyncIterator[dict[str, str]]:
    """Discard unrequested and invisible children before exposing IDs to any index."""
    chunks: dict[str, str] = {}
    for event in events:
        if event.get("archived"):
            continue
        parent = event["event_id"]
        for i in range(event.get("embedding_chunk_count") or 0):
            chunks[host._chunk_id_for_event(parent, i)] = parent
            if len(chunks) == _HISTORY_CHUNKS:
                yield await _visible(host, chunks)
                chunks.clear()
    if chunks:
        yield await _visible(host, chunks)


async def _visible(
    host: L1EventEmbeddingHostProtocol, chunks: dict[str, str],
) -> dict[str, str]:
    visible = await host.event_repository.visible_embedding_chunk_ids(list(chunks))
    return {key: parent for key, parent in chunks.items() if key in visible}


def _scorer(host: L1EventEmbeddingHostProtocol) -> LocalVectorScorer | None:
    index = host._vector_index
    if isinstance(index, LocalVectorScorer) and index.local_vector_reads is True:
        return index
    return None


async def _groups(
    host: L1EventEmbeddingHostProtocol, events: list[dict[str, Any]],
) -> AsyncIterator[dict[str, str]]:
    """Combine visibility pages, but bound IDs even for a single very long document."""
    group: dict[str, str] = {}
    async for chunks in visible_chunks(host, events):
        if len(group) + len(chunks) > 2048:
            yield group
            group = {}
        group.update(chunks)
    if group:
        yield group


async def _authorized(parents: dict[str, str]) -> AsyncIterator[dict[str, str]]:
    if parents:
        yield parents


async def _score(
    host: L1EventEmbeddingHostProtocol, session: HistoryVectorSession,
    groups: AsyncIterator[dict[str, str]], expected: dict[str, int],
) -> Scores | None:
    index = _scorer(host)
    if index is None or not (session.query or session.encoded):
        return None
    profile = await local_profile(host, session)
    if profile is None or not profile.dimension or not session.encoded:
        return {}, "unavailable"
    scores: dict[str, float] = {}
    counts: dict[str, int] = {}
    async for parents in groups:
        result = await index.score_local_vectors(
            parents=parents, model_key=profile.profile_id, dimension=profile.dimension,
            query=session.encoded,
        )
        if (result.scores.keys() != result.counts.keys()
                or not result.scores.keys() <= set(parents.values())):
            raise ValueError("Inconsistent local scoring coverage")
        if not scores:
            scores, counts = result.scores, result.counts
            continue
        for key, value in result.scores.items():
            counts[key] = counts.get(key, 0) + result.counts[key]
            if key not in scores or math.isnan(value) or value >= scores[key]:
                scores[key] = value
    if not scores:
        return {}, "unavailable"
    if any(not 0 < count <= expected.get(key, 0) for key, count in counts.items()):
        raise ValueError("Unexpected local scoring parent or count")
    return scores, "available" if counts == expected else "partial"


class HistoryScoringMixin:
    """Local-only scoring. Pre-encoded local probes and text queries share storage scoring."""

    async def history_vector_revision(self) -> tuple[object, ...] | None:
        host = cast(L1EventEmbeddingHostProtocol, self)
        index = _scorer(host)
        if index is None:
            return None
        profile = await local_profile(host)
        if profile is None:
            return None
        revision = await index.local_vector_revision()
        if revision is None:
            return None
        return profile.profile_id, profile.dimension, revision

    async def score_visible_history_chunks(
        self, parents: dict[str, str], *, session: HistoryVectorSession,
    ) -> Scores | None:
        """Score a pre-authorized batch. Coverage is relative to these children."""
        return await _score(
            cast(L1EventEmbeddingHostProtocol, self), session, _authorized(parents),
            dict(Counter(parents.values())),
        )

    async def score_visible_history_singles(
        self, keys: tuple[str, ...], *, session: HistoryVectorSession,
    ) -> tuple[LocalVector, str] | None:
        """Use compact positions for originals with exactly one verified child each."""
        host = cast(L1EventEmbeddingHostProtocol, self)
        index = host._vector_index
        if (not (session.query or session.encoded) or not isinstance(index, OrderedLocalVectorScorer)
                or index.local_vector_reads is not True):
            return None
        profile = await local_profile(host, session)
        if profile is None or not profile.dimension or not session.encoded:
            return np.full(len(keys), np.nan, dtype=np.float32), "unavailable"
        values, count = await index.score_ordered_vectors(
            entity_ids=[host._chunk_id_for_event(key, 0) for key in keys],
            model_key=profile.profile_id, dimension=profile.dimension, query=session.encoded,
        )
        if values.shape != (len(keys),) or not 0 <= count <= len(keys):
            raise ValueError("Invalid ordered local scores")
        if not count:
            return values, "unavailable"
        return values, "available" if count == len(keys) else "partial"

    async def score_history_batch(
        self, events: list[dict[str, Any]], *, session: HistoryVectorSession,
    ) -> Scores | None:
        """Return None when the complete batch needs the raw comparison path."""
        host = cast(L1EventEmbeddingHostProtocol, self)
        if any(row.get("archived") for row in events):
            return None
        counts = {row["event_id"]: row.get("embedding_chunk_count") or 0 for row in events}
        return await _score(host, session, _groups(host, events), counts)
