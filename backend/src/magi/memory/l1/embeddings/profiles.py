"""Embedding text and profile persistence helpers for L1 events."""

from __future__ import annotations

from typing import cast

from ...embedding.embedding_service import EmbeddingProfile, EmbeddingResult
from ...embedding.embedding_text_builders import build_l1_embedding_text
from ...embedding.ports import LocalVectorReader
from ...event_contracts import MemoryEvent
from .common import (
    EMBEDDING_TEXT_BUILDER_VERSION,
    L1EventEmbeddingHostProtocol,
)


class L1EventEmbeddingProfileMixin:
    """Own embedding text construction and embedding profile rows."""

    def get_embedding_text(self, event: MemoryEvent) -> str:
        return cast(str, build_l1_embedding_text(event))

    async def get_active_embedding_profile_id(self) -> str | None:
        host = cast(L1EventEmbeddingHostProtocol, self)
        profile_id, _ = await host._resolve_active_embedding_profile_id()
        return profile_id

    async def retained_vector_identity(self) -> tuple[str, int] | None:
        """Resolve native search capability without selecting an external adapter."""
        host = cast(L1EventEmbeddingHostProtocol, self)
        service, index = host._embedding_service, host._vector_index
        if (
            not host._vectors_enabled() or service is None
            or not isinstance(index, LocalVectorReader) or index.local_vector_reads is not True
        ):
            return None
        profile = await service.get_active_profile(text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
        if profile is None or profile.identity_kind != "local" or not profile.dimension:
            return None
        return profile.profile_id, profile.dimension

    def _profile_from_embedding_result(self, embedding: EmbeddingResult) -> EmbeddingProfile:
        service = cast(L1EventEmbeddingHostProtocol, self)._embedding_service
        if service is None:
            raise RuntimeError("An embedding result requires its originating service")
        return service.profile_from_result(embedding, text_builder_version=EMBEDDING_TEXT_BUILDER_VERSION)
