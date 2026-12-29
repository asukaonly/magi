"""Gather governed diary evidence, wait for the model and publish one linked result."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from ...memory.l2.projection.errors import ProjectionInputsChangedError
from ...memory.l3.models import L3Candidate, SummaryCategory
from ...memory.l3.storage.operations import ForgottenSummarySourceEventError, SummaryWriteGuardRejected
from ...memory.manual_entries.evidence import manual_projection_guard
from ...memory.model_egress import MemoryModelEgress
from ...memory.personal_history import HistoryChanged
from .evidence import DiaryEvidence, read_diary_evidence
from .llm_client import diary_input_fingerprint
from .output_schema import DiaryNarrativeOutput

if TYPE_CHECKING:
    from ...memory.unified_store import UnifiedMemoryStore


class _DiaryLLMClientProtocol(Protocol):
    def bind(self) -> AbstractContextManager[MemoryModelEgress | None]: ...
    def check_recipient(self) -> None: ...

    async def generate(
        self,
        *,
        scale: str,
        period_start: float,
        period_end: float,
        evidence: DiaryEvidence,
        check_sources: Callable[[], Awaitable[None]],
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
        try:
            with self._llm_client.bind() as policy:
                if policy is not None:
                    await self._generate_bound(result, policy, scale, insight_key, force)
        except (ProjectionInputsChangedError, HistoryChanged, ForgottenSummarySourceEventError, SummaryWriteGuardRejected):
            # A withdrawal or reconfiguration cancels the request, including any pending retry.
            result.episode_count = 0
        return result

    async def _generate_bound(
        self, result: OrchestratorResult, policy: MemoryModelEgress,
        scale: SummaryCategory, insight_key: str, force: bool,
    ) -> None:
        start, end = result.period_start, result.period_end

        async def read_input() -> tuple[DiaryEvidence, str]:
            selected = await read_diary_evidence(self._memory, start=start, end=end, policy=policy)
            digest = diary_input_fingerprint(scale=scale, period_start=start, period_end=end, evidence=selected)
            return selected, digest

        async with self._memory.memory_operation_guard():
            epoch = self._memory.memory_operation_epoch()
            store = self._memory.l3
            if store is None:
                return
            evidence, fingerprint = await read_input()
            result.episode_count = len(evidence.episodes)
            if not evidence.episodes or (not force and await store.diary_matches_input(insight_key, fingerprint)):
                return

        async def verify_input() -> None:
            if epoch != self._memory.memory_operation_epoch() or store is not self._memory.l3:
                raise ProjectionInputsChangedError("Diary memory owner changed")
            _, current_fingerprint = await read_input()
            if fingerprint != current_fingerprint or self._memory.memory_clear_in_progress():
                raise ProjectionInputsChangedError("Diary inputs changed")

        async def before_dispatch() -> None:
            # The bridge calls this after admission, including rate-limit and JSON retries.
            if self._memory.memory_clear_in_progress():
                raise ProjectionInputsChangedError("Memory clear pending")
            async with self._memory.memory_operation_guard():
                await verify_input()

        output = await self._llm_client.generate(
            scale=scale, period_start=start, period_end=end, evidence=evidence, check_sources=before_dispatch,
        )
        # Slices share the whole prompt. Never publish them without their provenance owner.
        if not output.essence_prose.strip():
            return

        async with self._memory.memory_operation_guard():
            await verify_input()
            self._llm_client.check_recipient()
            slices = {
                item.episode_id: (item.slice_narrative, item.slice_sensory_detail or "")
                for item in output.slices if item.episode_id in evidence.sources and item.slice_narrative
            }
            saved = await store.upsert_candidate(
                write_guard=manual_projection_guard(evidence.manual_projections),
                candidate=L3Candidate(
                    summary_type="temporal", summary_category=scale, content=output.essence_prose,
                    source_event_ids=evidence.event_ids, insight_key=insight_key,
                    insight_metadata={"diary_input_fingerprint": fingerprint},
                    diary_slices=slices,
                ),
                summary_overrides={
                    "narrative_style": output.narrative_style or "diary_2p",
                    "essence_prose": output.essence_prose,
                    "period_start": start, "period_end": end,
                },
            )
            if saved.get("review_state") != "rejected":
                result.essence_prose_chars = len(output.essence_prose)
                result.slices_written = len(slices)
