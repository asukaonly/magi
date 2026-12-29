"""Gather governed diary evidence, wait for the model and publish one linked result."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, Protocol

from ...memory.l3.models import L3Candidate, SummaryCategory
from .evidence import DiaryEvidence, read_diary_evidence
from .llm_client import diary_input_fingerprint
from .output_schema import DiaryNarrativeOutput

if TYPE_CHECKING:
    from ...memory.unified_store import UnifiedMemoryStore


class _DiaryLLMClientProtocol(Protocol):
    async def generate(
        self,
        *,
        scale: str,
        period_start: float,
        period_end: float,
        episodes: Iterable[dict],
        excerpts_by_episode: dict[str, list[str]],
    ) -> DiaryNarrativeOutput: ...


@dataclass(slots=True)
class OrchestratorResult:
    """Summary of what was generated for a single orchestrator run."""

    period_start: float
    period_end: float
    scale: str
    episode_count: int = 0
    essence_prose_chars: int = 0
    slices_written: int = 0


class DiaryNarrativeOrchestrator:
    """Keep the evidence, operation guard and summary writer on one memory owner."""

    def __init__(self, *, memory_boundary: UnifiedMemoryStore, llm_client: _DiaryLLMClientProtocol) -> None:
        self._memory = memory_boundary
        self._llm_client = llm_client

    async def generate_for_window(
        self,
        *,
        scale: SummaryCategory,
        period_start: float,
        period_end: float,
        insight_key: str,
        force: bool = False,
    ) -> OrchestratorResult:
        result = OrchestratorResult(period_start, period_end, scale)
        async with self._memory.memory_operation_guard():
            epoch = self._memory.memory_operation_epoch()
            store = self._memory.l3
            if store is None:
                return result
            evidence, fingerprint = await self._read_input(scale, period_start, period_end)
            result.episode_count = len(evidence.episodes)
            if not evidence.episodes or (not force and await store.diary_matches_input(insight_key, fingerprint)):
                return result

        output = await self._llm_client.generate(
            scale=scale, period_start=period_start, period_end=period_end,
            episodes=evidence.episodes, excerpts_by_episode=evidence.excerpts,
        )
        # Slices share the whole prompt. Never publish them without their provenance owner.
        if not output.essence_prose.strip():
            return result

        async with self._memory.memory_operation_guard():
            if epoch != self._memory.memory_operation_epoch() or store is not self._memory.l3:
                result.episode_count = 0
                return result
            current, current_fingerprint = await self._read_input(scale, period_start, period_end)
            if fingerprint != current_fingerprint:
                result.episode_count = len(current.episodes)
                return result
            slices = {
                item.episode_id: (item.slice_narrative, item.slice_sensory_detail or "")
                for item in output.slices if item.episode_id in evidence.sources and item.slice_narrative
            }
            event_ids = evidence.event_ids
            saved = await store.upsert_candidate(
                candidate=L3Candidate(
                    summary_type="temporal", summary_category=scale, content=output.essence_prose,
                    source_event_ids=event_ids, insight_key=insight_key,
                    insight_metadata={"diary_input_fingerprint": fingerprint},
                    diary_slices=slices,
                ),
                summary_overrides={
                    "narrative_style": output.narrative_style or "diary_2p",
                    "essence_prose": output.essence_prose,
                    "period_start": period_start, "period_end": period_end,
                },
            )
            if saved.get("review_state") != "rejected":
                result.essence_prose_chars = len(output.essence_prose)
                result.slices_written = len(slices)
        return result

    async def _read_input(self, scale: str, start: float, end: float) -> tuple[DiaryEvidence, str]:
        evidence = await read_diary_evidence(self._memory, start=start, end=end)
        fingerprint = diary_input_fingerprint(
            scale=scale, period_start=start, period_end=end,
            episodes=evidence.episodes, excerpts_by_episode=evidence.excerpts,
            sources_by_episode=evidence.sources,
        )
        return evidence, fingerprint
