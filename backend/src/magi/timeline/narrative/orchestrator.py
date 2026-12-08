"""DiaryNarrativeOrchestrator — gather period evidence, call LLM, persist results."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Iterable, Protocol

from ...core.logger import get_logger
from ...memory.l3.models import L3Candidate
from .event_excerpts import build_excerpts
from .llm_client import diary_input_fingerprint
from .output_schema import DiaryNarrativeOutput

logger = get_logger("magi.timeline.narrative.orchestrator")


class _DiaryMemoryBoundary(Protocol):
    def memory_operation_guard(self) -> AbstractAsyncContextManager: ...
    def memory_operation_epoch(self) -> int: ...


class _L2EpisodeStoreProtocol(Protocol):
    async def list_episodes(self, **kwargs) -> list[dict]: ...
    async def update_episode(self, *, episode_id: str, **fields) -> bool: ...
    async def get_episode(self, *, episode_id: str) -> dict | None: ...


class _L3SummaryStoreProtocol(Protocol):
    async def diary_matches_input(self, insight_key: str, fingerprint: str) -> bool: ...

    async def upsert_candidate(
        self,
        *,
        candidate: L3Candidate,
        summary_overrides: dict | None = None,
    ) -> dict: ...


class _L1EventStoreProtocol(Protocol):
    async def query_events(self, **kwargs) -> list[dict]: ...


class _DiaryLLMClientProtocol(Protocol):
    async def generate(
        self,
        *,
        scale: str,
        period_start: float,
        period_end: float,
        episodes: Iterable[dict],
        place_hints: Iterable[str] = (),
        excerpts_by_episode: dict[str, list[str]] | None = None,
    ) -> DiaryNarrativeOutput: ...


@dataclass(slots=True)
class OrchestratorResult:
    """Summary of what was generated for a single orchestrator run."""

    period_start: float
    period_end: float
    scale: str
    episode_count: int
    essence_prose_chars: int
    slices_written: int


class DiaryNarrativeOrchestrator:
    """End-to-end diary generation for a single period window.

    Flow:
      1. List active L2 episodes that overlap [period_start, period_end].
      2. If none, return without calling LLM.
      3. Call DiaryNarrativeLLMClient.generate(...).
      4. Recheck the clear epoch and episode evidence before publishing.
      5. Write the L2 narrative slices, then the L3 summary and its fingerprint.
    """

    def __init__(
        self,
        *,
        memory_boundary: _DiaryMemoryBoundary,
        l2_store: _L2EpisodeStoreProtocol,
        l3_store: _L3SummaryStoreProtocol,
        llm_client: _DiaryLLMClientProtocol,
        l1_store: _L1EventStoreProtocol | None = None,
    ) -> None:
        self._boundary = memory_boundary
        self._l2_store = l2_store
        self._l3_store = l3_store
        self._llm_client = llm_client
        # Optional: when set, the orchestrator fetches L1 events inside each
        # episode's time window and feeds short content excerpts to the LLM
        # alongside episode metadata. Without it, the LLM only sees abstract
        # tags (label, topics, entity ids) and tends to write generic prose.
        self._l1_store = l1_store

    async def generate_for_window(
        self,
        *,
        scale: str,
        period_start: float,
        period_end: float,
        insight_key: str,
        place_hints: Iterable[str] = (),
        force: bool = False,
    ) -> OrchestratorResult:
        places = tuple(place_hints)
        async with self._boundary.memory_operation_guard():
            epoch = self._boundary.memory_operation_epoch()
            episodes, excerpts, fingerprint = await self._read_input(scale, period_start, period_end, places)
            if not episodes or (not force and await self._l3_store.diary_matches_input(insight_key, fingerprint)):
                return self._result(
                    period_start=period_start, period_end=period_end,
                    scale=scale, episode_count=len(episodes),
                )
        output = await self._llm_client.generate(
            scale=scale, period_start=period_start, period_end=period_end,
            episodes=episodes, place_hints=places, excerpts_by_episode=excerpts,
        )

        if not output.essence_prose and not output.slices:
            logger.warning(
                "Diary generation produced empty output (LLM unavailable or invalid JSON)",
                scale=scale,
                period_start=period_start,
                period_end=period_end,
                episode_count=len(episodes),
            )
            return self._result(
                period_start=period_start,
                period_end=period_end,
                scale=scale,
                episode_count=len(episodes),
            )

        async with self._boundary.memory_operation_guard():
            if epoch != self._boundary.memory_operation_epoch():
                return self._result(
                    scale=scale, period_start=period_start, period_end=period_end, episode_count=0,
                )
            current_episodes, _, current_fingerprint = await self._read_input(scale, period_start, period_end, places)
            if fingerprint != current_fingerprint:
                return self._result(
                    scale=scale, period_start=period_start, period_end=period_end,
                    episode_count=len(current_episodes),
                )
            slices_written = await self._write_episode_slices(
                episodes=episodes,
                output=output,
            )
            await self._write_period_essence(
                output=output,
                fingerprint=fingerprint,
                scale=scale,
                period_start=period_start,
                period_end=period_end,
                insight_key=insight_key,
            )
        return self._result(
            period_start=period_start,
            period_end=period_end,
            scale=scale,
            episode_count=len(episodes),
            essence_prose_chars=len(output.essence_prose),
            slices_written=slices_written,
        )

    async def _read_input(
        self, scale: str, period_start: float, period_end: float, places: tuple[str, ...],
    ) -> tuple[list[dict], dict[str, list[str]], str]:
        episodes = await self._list_window_episodes(period_start=period_start, period_end=period_end)
        excerpts = await self._collect_excerpts(episodes)
        fingerprint = diary_input_fingerprint(
            scale=scale, period_start=period_start, period_end=period_end,
            episodes=episodes, place_hints=places, excerpts_by_episode=excerpts,
        )
        return episodes, excerpts, fingerprint

    async def _list_window_episodes(
        self,
        *,
        period_start: float,
        period_end: float,
    ) -> list[dict]:
        return await self._l2_store.list_episodes(
            statuses=["active", "candidate"],
            time_start=period_start,
            time_end=period_end,
            limit=200,
        )

    async def _write_period_essence(
        self,
        *,
        output: DiaryNarrativeOutput,
        fingerprint: str,
        scale: str,
        period_start: float,
        period_end: float,
        insight_key: str,
    ) -> None:
        if not output.essence_prose:
            return
        candidate = L3Candidate(
            summary_type="temporal",
            summary_category=scale,
            content=output.essence_prose,
            source_event_ids=[],
            insight_key=insight_key,
            insight_metadata={"diary_input_fingerprint": fingerprint},
        )
        await self._l3_store.upsert_candidate(
            candidate=candidate,
            summary_overrides={
                "narrative_style": output.narrative_style or "diary_2p",
                "essence_prose": output.essence_prose,
                "period_start": period_start,
                "period_end": period_end,
            },
        )

    async def _write_episode_slices(
        self,
        *,
        episodes: list[dict],
        output: DiaryNarrativeOutput,
    ) -> int:
        slices_written = 0
        valid_episode_ids = {ep["episode_id"] for ep in episodes}
        for slice_ in output.slices:
            if slice_.episode_id not in valid_episode_ids:
                logger.warning(
                    "Diary slice references unknown episode_id; skipping",
                    episode_id=slice_.episode_id,
                )
                continue
            if not slice_.slice_narrative:
                continue
            await self._l2_store.update_episode(
                episode_id=slice_.episode_id,
                slice_narrative=slice_.slice_narrative,
                slice_sensory_detail=slice_.slice_sensory_detail or "",
            )
            slices_written += 1
        return slices_written

    @staticmethod
    def _result(
        *,
        period_start: float,
        period_end: float,
        scale: str,
        episode_count: int,
        essence_prose_chars: int = 0,
        slices_written: int = 0,
    ) -> OrchestratorResult:
        return OrchestratorResult(
            period_start=period_start,
            period_end=period_end,
            scale=scale,
            episode_count=episode_count,
            essence_prose_chars=essence_prose_chars,
            slices_written=slices_written,
        )

    async def _collect_excerpts(
        self,
        episodes: list[dict],
    ) -> dict[str, list[str]]:
        """For each episode, fetch L1 events in its window and pack to excerpts.

        Returns ``{episode_id: [excerpt_str, ...]}``. Returns an empty dict
        when no L1 store is configured. A failure on any single episode is
        logged and skipped so one bad query doesn't abort the whole diary.
        """
        if self._l1_store is None:
            return {}

        excerpts_by_episode: dict[str, list[str]] = {}
        for ep in episodes:
            ep_id = str(ep.get("episode_id") or "").strip()
            if not ep_id:
                continue
            try:
                events = await self._l1_store.query_events(
                    start_time=float(ep.get("time_start") or 0.0),
                    end_time=float(ep.get("time_end") or 0.0),
                    # 50 is generous; build_excerpts dedups and caps at 5 anyway.
                    # Order ascending so dedup keeps the first encounter of a tab.
                    limit=50,
                    order_by="timestamp_asc",
                )
            except Exception as exc:  # pragma: no cover — defensive
                logger.warning(
                    "L1 query failed for episode; skipping excerpts",
                    episode_id=ep_id,
                    error=str(exc),
                )
                continue
            excerpts = build_excerpts(events)
            if excerpts:
                excerpts_by_episode[ep_id] = excerpts
        return excerpts_by_episode
