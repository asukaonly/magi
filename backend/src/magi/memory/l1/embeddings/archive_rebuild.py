"""Repair missing local archive projections as part of an L1 rebuild."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import aclosing

from ....config.embedding_coordination import get_embedding_execution_generation, get_embedding_publication_lock
from ...archives.vectors import RetainedSource, RetainedVectorMaintenance, RetainedVectors
from ...embedding.ports import EmbeddingRebuildIdentityChangedError, LocalVectorReader
from ...event_contracts import MemoryDomain
from ...operation_barrier import optional_operation_guard
from .common import L1EventEmbeddingHostProtocol
from .history import local_profile
from .retained import retained_text, retained_vectors


async def _unshadowed(
    host: L1EventEmbeddingHostProtocol, rows: list[RetainedSource],
) -> list[RetainedSource]:
    if not rows:
        return []
    active = await host.event_repository.get_raw_event_source_identities([row.key for row in rows])
    return [row for row in rows if row.key not in active or not active[row.key]["was_active"]]


async def rebuild_retained(
    host: L1EventEmbeddingHostProtocol, processed: int, progress: Callable[[int], Awaitable[None]] | None,
) -> int:
    """Reuse complete same-profile blocks and encode only native, eligible originals."""
    owner, index = host._retained_vectors, host._vector_index
    if (
        not isinstance(owner, RetainedVectorMaintenance)
        or not isinstance(index, LocalVectorReader) or index.local_vector_reads is not True
        or not callable(getattr(host._embedding_service, "embed_local_documents", None))
    ):
        return processed
    generation = host._embedding_generation, get_embedding_execution_generation()
    profile = await local_profile(host)
    if profile is None or not profile.dimension:
        return processed
    async with aclosing(owner.projection_batches()) as batches:
        async for page in batches:
            sources = await _unshadowed(host, [
                row for row in page
                if MemoryDomain.from_value(row.event["memory_domain"])
                not in {MemoryDomain.RUNTIME_TELEMETRY, MemoryDomain.SYSTEM_CONTROL}
                and retained_text(row.event)
            ])
            existing = await owner.read_vectors(
                {row.key: row.archived_at for row in sources},
                profile_id=profile.profile_id, dimension=profile.dimension,
            )
            missing = [row for row in sources if row.key not in existing]
            if missing:
                vectors = await retained_vectors(host, [row.event for row in missing], profile=profile)
                if vectors.keys() != {row.key for row in missing}:
                    raise RuntimeError("Incomplete retained vector rebuild")
                async with (
                    optional_operation_guard(host._operation_guard_factory),
                    host.embedding_mutation_guard(),
                    get_embedding_publication_lock(),
                ):
                    current = await local_profile(host)
                    if (
                        generation != (host._embedding_generation, get_embedding_execution_generation())
                        or current is None or current.profile_id != profile.profile_id
                        or current.dimension != profile.dimension
                    ):
                        raise EmbeddingRebuildIdentityChangedError("Retained vector profile changed")
                    if len(await _unshadowed(host, missing)) != len(missing):
                        raise RuntimeError("Retained original became active during rebuild")
                    await owner.publish_retained_vectors(
                        missing, RetainedVectors(profile.profile_id, profile.dimension, vectors),
                    )
            processed += len(sources)
            if progress is not None:
                await progress(processed)
    return processed
