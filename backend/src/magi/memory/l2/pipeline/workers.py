"""Queue worker loops for the L2 cognition pipeline."""

from __future__ import annotations

import asyncio
import time
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any
from weakref import WeakValueDictionary

from magi.memory.l2.pipeline.extraction import BatchExtractor
from magi.memory.l2.pipeline.model_window import projection_write_scope
from magi.memory.l2.pipeline.queueing import ProjectionQueues
from magi.memory.l2.pipeline.state import PipelineState
from magi.memory.l2.pipeline.utils import ProjectionValues

from ....core.logger import get_logger
from ....events.first_context import FIRST_CONTEXT_STORY_INTERACTION_KIND
from ..episode_formation import assign_events_to_episode, episode_type_for_event
from ..llm_json_client import L2LLMCallError
from ..models import (
    EpisodeCandidateJob,
    L2BatchJob,
    L2ProjectionLease,
    ReconciledTraitOutcome,
)

logger = get_logger("magi.memory.l2.pipeline")


def _normalized_ids(raw: Any) -> list[str]:
    if not isinstance(raw, list):
        return []
    seen: set[str] = set()
    result: list[str] = []
    for value in raw:
        text = str(value or "").strip()
        if text and text not in seen:
            seen.add(text)
            result.append(text)
    return result


def _normalized_event_entity_map(raw: Any) -> dict[str, list[str]]:
    if not isinstance(raw, dict):
        return {}
    normalized: dict[str, list[str]] = {}
    for event_id, entity_ids in raw.items():
        key = str(event_id or "").strip()
        values = _normalized_ids(entity_ids)
        if key and values:
            normalized[key] = values
    return normalized


@dataclass(eq=False)
class ProjectionWorkers:
    """Own the extract, reconcile, snapshot, and callback worker loops."""

    extraction: BatchExtractor
    queues: ProjectionQueues
    state: PipelineState
    values: ProjectionValues
    _chat_locks: WeakValueDictionary[tuple[str | None, str | None], asyncio.Lock] = field(
        default_factory=WeakValueDictionary, init=False,
    )
    active_attempts: dict[str, tuple[L2ProjectionLease, ...]] = field(default_factory=dict, init=False)

    async def _load_evidence_timestamps(self, entity_id: str) -> dict[str, float]:
        """Load durable L1 timestamps used by deterministic reconciliation."""
        l1_store = self.state.l1_store
        if l1_store is None or self.state.cognition_store is None:
            return {}
        assertions = await self.state.cognition_store.list_tom_assertions(
            entity_id=entity_id,
            entity_type=await self.values.entity_type_from_id(entity_id),
            limit=500,
        )
        event_ids = sorted(
            {
                str(event_id)
                for item in assertions
                for event_id in item.get("evidence_events", [])
                if str(event_id or "").strip()
            }
        )
        timestamps: dict[str, float] = await l1_store.get_event_timestamps(event_ids)
        return timestamps

    async def run_extract_worker(self) -> None:
        if self.state.cognition_store is None:
            return

        while True:
            job = await self.state.extract_queue.get()
            if self.state.extract_queue.qsize() in (0, self.state.extract_queue.maxsize - 1):
                self.state.projection_wakeup.set()
            try:
                if job is None:
                    break
                # One durable prefix may split into multiple token-bounded jobs.
                scope = (job.user_id, job.session_id)
                guard = self._chat_locks.setdefault(scope, asyncio.Lock()) if job.interactive else nullcontext()
                if job.projection_leases:
                    self.active_attempts[job.attempt_key] = tuple(job.projection_leases)
                async with guard:
                    await self._process_extract_job(job)
            finally:
                if job is not None and job.projection_leases:
                    self.active_attempts.pop(job.attempt_key, None)
                self.state.extract_queue.task_done()
                if job is not None and job.interactive:
                    self.state.projection_wakeup.set()

    async def _process_extract_job(self, job: L2BatchJob) -> None:
        if self.state.cognition_store is None:
            await self._process_extract_job_locked(job)
            return
        async with projection_write_scope(
            self.state.cognition_store, job, self.state.memory_operation_guard,
        ):
            await self._process_extract_job_locked(job)

    async def _process_extract_job_locked(self, job: L2BatchJob) -> None:
        self.state.stats.extract_active += 1
        started = time.monotonic()
        try:
            logger.info(
                "L2 extract started",
                job_id=job.job_id,
                batch_key=job.bucket_key,
                event_ids=job.event_ids,
                flush_reason=job.flush_reason,
                queue_size=self.state.extract_queue.qsize(),
            )
            result = await self.state.projection_consumer.execute(
                job, extract=self.extraction.extract_and_persist, finish=self._finish_extract_job,
            )
            if result is None:
                self.state.stats.extract_skipped += 1
            else:
                self._record_extract_job_completion(job, result)
        except Exception as exc:
            await self._fail_extract_job(job, exc)
        finally:
            self.state.stats.extract_duration_seconds += time.monotonic() - started
            self.state.stats.extract_active = max(self.state.stats.extract_active - 1, 0)

    async def _finish_extract_job(
        self,
        job: L2BatchJob,
        result: dict[str, Any],
    ) -> None:
        touched_entity_ids = result.get("touched_entity_ids", [])
        if isinstance(touched_entity_ids, list) and touched_entity_ids:
            await self.queues.accumulate_session_entities(job.session_id, touched_entity_ids)
            await self.queues.enqueue_entities(touched_entity_ids)

        snapshot_refresh_entity_ids = result.get("snapshot_refresh_entity_ids", [])
        if isinstance(snapshot_refresh_entity_ids, list) and snapshot_refresh_entity_ids:
            await self.queues.enqueue_snapshot_refresh(snapshot_refresh_entity_ids)

        if job.event_ids and not result.get("skipped"):
            await self._form_episode_candidates(
                job,
                result=result,
                touched_entity_ids=touched_entity_ids,
            )

    def _record_extract_job_completion(
        self,
        job: L2BatchJob,
        result: dict[str, Any],
    ) -> None:
        self.state.stats.extract_completed += 1
        for action, count in result.get("materialization_by_action", {}).items():
            self.state.stats.materialization_by_action[action] = self.state.stats.materialization_by_action.get(action, 0) + int(count)
        for stage in result.get("degraded_stages", []):
            self.state.stats.degraded_by_stage[stage] = self.state.stats.degraded_by_stage.get(stage, 0) + 1
        self._log_extract_result(job, result)
        self.state.stats.relations_written += int(result["relation_count"])
        self.state.stats.assertions_written += int(result["assertion_count"])

    def _log_extract_result(self, job: L2BatchJob, result: dict[str, Any]) -> None:
        if result.get("skipped"):
            self.state.stats.extract_skipped += 1
            logger.info(
                "L2 extract skipped",
                job_id=job.job_id,
                event_ids=job.event_ids,
                evidence_class=result.get("evidence_class"),
                skip_reason=result.get("skip_reason"),
                queue_size=self.state.extract_queue.qsize(),
            )
            return

        logger.info(
            "L2 extract completed",
            job_id=job.job_id,
            event_ids=job.event_ids,
            evidence_class=result.get("evidence_class"),
            profile_id=result.get("profile_id"),
            mention_count=int(result.get("mention_count", 0)),
            graph_candidate_count=int(result.get("graph_candidate_count", 0)),
            materialization_count=int(result.get("materialization_count", 0)),
            rejected_graph_candidate_count=int(result.get("rejected_graph_candidate_count", 0)),
            relation_count=int(result["relation_count"]),
            assertion_count=int(result["assertion_count"]),
            degraded_stages=result.get("degraded_stages", []),
            touched_entity_count=len(result.get("touched_entity_ids", [])),
            queue_size=self.state.extract_queue.qsize(),
        )

    async def _form_episode_candidates(
        self,
        job: L2BatchJob,
        *,
        result: dict[str, Any],
        touched_entity_ids: Any,
    ) -> None:
        if self.state.cognition_store is None:
            return
        try:
            candidate_jobs = self._build_episode_candidate_jobs(
                job,
                result=result,
                touched_entity_ids=touched_entity_ids,
            )
            if candidate_jobs:
                await assign_events_to_episode(self.state.cognition_store, candidate_jobs)
        except Exception:
            logger.debug("Episode candidate formation failed", exc_info=True)

    def _build_episode_candidate_jobs(
        self,
        job: L2BatchJob,
        *,
        result: dict[str, Any],
        touched_entity_ids: Any,
    ) -> list[EpisodeCandidateJob]:
        batch_entity_ids = _normalized_ids(touched_entity_ids)
        event_entity_map = _normalized_event_entity_map(result.get("event_entity_map"))
        has_per_event_hints = "event_place_map" in result or "event_topic_map" in result
        event_place_map = _normalized_event_entity_map(result.get("event_place_map"))
        event_topic_map = _normalized_event_entity_map(result.get("event_topic_map"))
        fallback_place_ids = result.get("touched_place_ids", []) or []
        fallback_topic_keys = result.get("touched_topic_keys", []) or []
        single_event_batch = len(job.events) == 1
        return [
            EpisodeCandidateJob(
                event_id=eid,
                event_timestamp=float(evt.get("timestamp", 0.0) or 0.0),
                entity_ids=(
                    event_entity_map.get(eid, [])
                    if has_per_event_hints and not single_event_batch
                    else (event_entity_map.get(eid) or batch_entity_ids)
                ),
                place_ids=(
                    event_place_map.get(eid, [])
                    if has_per_event_hints
                    else fallback_place_ids
                ),
                topic_keys=(
                    event_topic_map.get(eid, [])
                    if has_per_event_hints
                    else fallback_topic_keys
                ),
                episode_type_hint=episode_type_for_event(str(evt.get("event_type") or "")),
            )
            for eid, evt in zip(job.event_ids, job.events, strict=True)
            if str(
                (evt.get("metadata_json") or {}).get("interaction_kind")
                if isinstance(evt.get("metadata_json"), dict)
                else ""
            )
            .strip()
            .lower()
            != FIRST_CONTEXT_STORY_INTERACTION_KIND
        ]

    async def _fail_extract_job(self, job: L2BatchJob, exc: Exception) -> None:
        disposition = await self.state.projection_consumer.fail(job, exc)
        self.state.projection_wakeup.set()
        if disposition == "deferred":
            logger.info("L2 extraction deferred", job_id=job.job_id, reason=type(exc).__name__)
            return
        self.state.stats.extract_failed += 1
        logger.error(
            "L2 extract failed",
            job_id=job.job_id,
            event_ids=job.event_ids,
            queue_size=self.state.extract_queue.qsize(),
            error=str(exc),
            exc_info=not isinstance(exc, L2LLMCallError),
        )

    async def run_reconcile_worker(self) -> None:
        while True:
            entity_ids = await self.state.reconcile_queue.get()
            active_counted = False
            try:
                if entity_ids is None:
                    break
                async with self.state.memory_operation_guard():
                    self.state.stats.reconcile_active += 1
                    active_counted = True
                    logger.info(
                        "L2 reconcile started",
                        entity_ids=entity_ids,
                        queue_size=self.state.reconcile_queue.qsize(),
                    )
                    if self.state.cognition_store is not None:
                        async with self.state.cognition_store.memory_correction_job_guard():
                            snapshot_candidates, total_outcomes = await self._reconcile_entities(
                                entity_ids
                            )
                    else:
                        snapshot_candidates, total_outcomes = set(), 0
                    if snapshot_candidates:
                        await self.queues.enqueue_snapshot_refresh(sorted(snapshot_candidates))
                    self.state.stats.reconcile_completed += 1
                    logger.info(
                        "L2 reconcile completed",
                        entity_ids=entity_ids,
                        outcome_count=total_outcomes,
                        snapshot_candidate_count=len(snapshot_candidates),
                        queue_size=self.state.reconcile_queue.qsize(),
                    )
            except Exception:
                self.state.stats.reconcile_failed += 1
                logger.exception(
                    "L2 reconcile failed",
                    entity_ids=entity_ids,
                    queue_size=self.state.reconcile_queue.qsize(),
                )
            finally:
                if active_counted:
                    self.state.stats.reconcile_active = max(self.state.stats.reconcile_active - 1, 0)
                self.state.reconcile_queue.task_done()

    async def _reconcile_entities(
        self,
        entity_ids: list[str],
    ) -> tuple[set[str], int]:
        snapshot_candidates: set[str] = set()
        total_outcomes = 0
        if self.state.cognition_store is None:
            return snapshot_candidates, total_outcomes
        for entity_id in entity_ids:
            outcomes = await self.state.cognition_store.reconcile_entity(
                entity_id=entity_id,
                entity_type=await self.values.entity_type_from_id(entity_id),
                evidence_timestamps=await self._load_evidence_timestamps(entity_id),
            )
            total_outcomes += len(outcomes)
            if outcomes:
                snapshot_candidates.add(entity_id)
                await self._emit_state_change_insight(
                    entity_id=entity_id,
                    entity_type=await self.values.entity_type_from_id(entity_id),
                    outcomes=outcomes,
                )
        return snapshot_candidates, total_outcomes

    async def _emit_state_change_insight(
        self,
        *,
        entity_id: str,
        entity_type: str,
        outcomes: list[ReconciledTraitOutcome],
    ) -> None:
        if self.state.state_change_callback is None or not outcomes:
            return
        try:
            await self.state.state_change_callback(entity_id, entity_type, outcomes)
        except Exception:
            logger.exception(
                "L2 state change insight callback failed",
                entity_id=entity_id,
                entity_type=entity_type,
                outcome_count=len(outcomes),
            )

    async def run_snapshot_worker(self) -> None:
        while True:
            entity_ids = await self.state.snapshot_queue.get()
            active_counted = False
            try:
                if entity_ids is None:
                    break
                async with self.state.memory_operation_guard():
                    self.state.stats.snapshot_active += 1
                    active_counted = True
                    logger.info(
                        "L2 snapshot started",
                        entity_ids=entity_ids,
                        queue_size=self.state.snapshot_queue.qsize(),
                    )
                    if self.state.cognition_store is not None:
                        async with self.state.cognition_store.memory_correction_job_guard():
                            refreshed_count = await self._refresh_snapshots(entity_ids)
                    else:
                        refreshed_count = 0
                    self.state.stats.snapshot_completed += 1
                    logger.info(
                        "L2 snapshot completed",
                        entity_ids=entity_ids,
                        refreshed_count=refreshed_count,
                        queue_size=self.state.snapshot_queue.qsize(),
                    )
            except Exception:
                self.state.stats.snapshot_failed += 1
                logger.exception(
                    "L2 snapshot failed",
                    entity_ids=entity_ids,
                    queue_size=self.state.snapshot_queue.qsize(),
                )
            finally:
                if active_counted:
                    self.state.stats.snapshot_active = max(self.state.stats.snapshot_active - 1, 0)
                self.state.snapshot_queue.task_done()

    async def _refresh_snapshots(self, entity_ids: list[str]) -> int:
        if self.state.cognition_store is None:
            return 0
        refreshed_count = 0
        for entity_id in entity_ids:
            snapshot = await self.state.cognition_store.refresh_entity_snapshot(
                entity_id=entity_id,
                entity_type=await self.values.entity_type_from_id(entity_id),
            )
            if snapshot is not None:
                refreshed_count += 1
        return refreshed_count
