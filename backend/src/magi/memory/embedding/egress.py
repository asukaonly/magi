"""Recipient-bound checks shared by incremental and rebuild embedding jobs."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

from ...llm.embeddings import EmbeddingAdapter
from ..event_contracts import MemoryEvent
from ..model_egress import MemoryModelEgress
from ..privacy_filter import is_local_llm_endpoint, resolve_privacy_filter_settings

ChunkFilter = Callable[[list[int]], Awaitable[list[int]]]
SourceReader = Callable[[list[str]], Awaitable[list[MemoryEvent]]]
EvidenceReader = Callable[[list[str]], Awaitable[dict[str, list[str]]]]


@dataclass(frozen=True, slots=True)
class EmbeddingRecipient:
    """The selected adapter and all recipients of the resulting vector."""

    native: bool
    adapter: EmbeddingAdapter | None
    policy: MemoryModelEgress

    @classmethod
    def resolve(cls, *, native: bool, adapter: EmbeddingAdapter | None, remote_storage: bool) -> EmbeddingRecipient:
        local = native or is_local_llm_endpoint(getattr(adapter, "base_url", None))
        return cls(native, adapter, MemoryModelEgress(
            is_local=local and not remote_storage, settings=resolve_privacy_filter_settings(),
        ))

    def allows_source(self, event: MemoryEvent) -> bool:
        return self.policy.allows({
            "source": event.source,
            "content": event.content,
            "metadata_json": event.metadata_json,
        })

    def allows_text(self, text: str) -> bool:
        # A changed string would embed a different source from the indexed original.
        return self.policy.prepare_text(text) == text

    async def approved_sources(self, reader: SourceReader | None, ids: Iterable[str]) -> dict[str, MemoryEvent]:
        if reader is None:
            return {}
        keys = list(dict.fromkeys(ids))
        approved: dict[str, MemoryEvent] = {}
        for start in range(0, len(keys), 100):
            sources = await reader(keys[start:start + 100])
            approved.update((event.event_id, event) for event in sources if self.allows_source(event))
        return approved
