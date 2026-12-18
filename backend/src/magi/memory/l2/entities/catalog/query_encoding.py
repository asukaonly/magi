"""Source-bound semantic queries during L2 extraction."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace

from magi_plugin_sdk.storage_models.embedding_profile import EmbeddingProfile

from .....config.embedding_coordination import get_embedding_execution_generation
from ....embedding.embedding_service import EmbeddingResult, MemoryEmbeddingService
from ....embedding.usage import embedding_usage
from ....event_contracts import MemoryEvent
from ....model_egress import MemoryModelEgress
from ...batch_models import L2BatchEvent


@dataclass(frozen=True, slots=True, repr=False)
class _Query:
    sources: Sequence[MemoryEvent | L2BatchEvent]
    resolution: bool

    @property
    def event_id(self) -> str | None:
        return self.sources[0].event_id if len(self.sources) == 1 else None

    def allows(self, policy: MemoryModelEgress) -> bool:
        return policy.is_local or (
            bool(self.sources) and all(policy.allows(source.to_dict()) for source in self.sources)
        )


@dataclass(slots=True, repr=False)
class _Encoding:
    service: MemoryEmbeddingService
    adapter: object
    generation: int
    event_id: str
    text: str
    profile: EmbeddingProfile
    policy: str
    result: EmbeddingResult


@dataclass(slots=True, repr=False)
class _Preparation:
    owner: object
    encoding: _Encoding | None = None


_preparation: ContextVar[_Preparation | None] = ContextVar("l2_entity_query_preparation", default=None)
_query: ContextVar[_Query | None] = ContextVar("l2_entity_query", default=None)


@contextmanager
def entity_query_preparation() -> Iterator[None]:
    """Limit reuse to this task and this extraction attempt, even on cancellation."""
    scope = _Preparation(asyncio.current_task())
    token = _preparation.set(scope)
    try:
        yield
    finally:
        scope.encoding = None
        _preparation.reset(token)


@contextmanager
def entity_query_sources(
    sources: Sequence[MemoryEvent | L2BatchEvent], *, resolution: bool = False,
) -> Iterator[None]:
    """Keep original source permissions even when the model receives only a mention."""
    token = _query.set(_Query(sources, resolution))
    try:
        yield
    finally:
        _query.reset(token)


async def encode_entity_query(
    service: MemoryEmbeddingService, query_text: str, *, text_builder_version: str,
) -> EmbeddingResult | None:
    """Share only the vector. Each caller still searches the live index with its own limit."""
    query = _query.get()
    if query is None:
        return await service.embed_text(query_text)
    event_id = query.event_id
    scope = _preparation.get()
    with embedding_usage("entity_resolution" if query.resolution else "entity_query", event_id=event_id):
        if query.resolution or not event_id or scope is None or scope.owner is not asyncio.current_task():
            return await service.embed_text(query_text, authorize=query.allows)
        previous, scope.encoding = scope.encoding, None
        generation = get_embedding_execution_generation()
        profile = await service.get_active_profile(text_builder_version=text_builder_version)
        if profile is None:
            return await service.embed_text(query_text, authorize=query.allows)
        recipient = service.recipient(remote_storage=False)
        policy = recipient.policy.settings.model_dump_json()
        if (
            previous is not None
            and previous.event_id == event_id
            and previous.text == query_text
            and previous.service is service
            and previous.adapter is recipient.adapter
            and previous.profile == profile
            and previous.policy == policy
            and previous.generation == generation == get_embedding_execution_generation()
        ):
            # A hit skips the provider's send-time checks, so perform them here instead.
            if not query.allows(recipient.policy) or not recipient.allows_text(query_text):
                return None
            scope.encoding = previous
            return replace(previous.result, vector=previous.result.vector.copy())

        result = await service.embed_text(query_text, authorize=query.allows)
        if (
            result is not None and result.vector
            and result.dimension == len(result.vector)
            and all(math.isfinite(value) for value in result.vector)
            and profile.dimension in (None, result.dimension)
            and profile.identity_key == (result.model_identity if recipient.native else result.model_name)
            and generation == get_embedding_execution_generation()
        ):
            scope.encoding = _Encoding(
                service, recipient.adapter, generation, event_id, query_text, profile, policy,
                replace(result, vector=result.vector.copy()),
            )
        return result
