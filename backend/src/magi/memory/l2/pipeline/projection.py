"""Claim, bind, renew and finalize durable L2 projection attempts."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from ....core.logger import get_logger
from ....events.events import EventTypes
from ....runtime_trace.memory_projection import notify_chat_memory_projected
from ...l1.event_store import L1EventStore
from ..entities.identity_repository import EntityIdentityUnavailableError
from ..llm_json_client import L2LLMBudgetExceededError, L2LLMJsonError
from ..models import L2BatchJob
from ..projection.chat_schedule import LIVE_OWNER_PREFIX
from ..projection.errors import ProjectionInputsChangedError
from ..projection.models import TerminalClaimFailureContext
from ..projection.jobs import ProjectionJobs
from .projection_batches import ProjectionBatchBuilder

logger = get_logger("magi.memory.l2.pipeline")


class ProjectionJobConsumer:
    """Own one runtime consumer's durable transitions and lease fencing."""

    def __init__(
        self,
        repository: ProjectionJobs | None,
        l1_store: L1EventStore | None,
        batches: ProjectionBatchBuilder,
        *,
        enqueue: Callable[[L2BatchJob], Awaitable[None]],
        drain_links: Callable[[], Awaitable[int]],
        claim_limit: int,
        stale_queued_timeout: float,
        stale_running_timeout: float,
        heartbeat_interval_seconds: float,
    ) -> None:
        self.name = f"l2-pipeline:{uuid.uuid4().hex[:8]}"
        self._repository = repository
        self._l1_store = l1_store
        self.batches = batches
        self._enqueue = enqueue
        self._drain_links = drain_links
        self._claim_limit = claim_limit
        self._next_stale_scan = 0.0
        self.next_claim_at: float | None = None
        self._stale_queued_timeout = stale_queued_timeout
        self._stale_running_timeout = stale_running_timeout
        self.heartbeat_interval_seconds = heartbeat_interval_seconds

    async def recover_foreign_attempts(self) -> int:
        if self._repository is None:
            return 0
        recovered: int = await self._repository.recover_foreign_projection_jobs(consumer_name=self.name)
        return recovered

    async def claim(
        self,
        *,
        limit: int | None = None,
        force: bool = False,
    ) -> int:
        """Bind eligible leases to canonical batches before admitting them to extraction."""
        if self._repository is None or self._l1_store is None:
            return 0

        if time.monotonic() >= self._next_stale_scan:
            await self._repository.requeue_stale_projection_jobs(
                queued_timeout_seconds=self._stale_queued_timeout,
                running_timeout_seconds=self._stale_running_timeout,
            )
            self._next_stale_scan = time.monotonic() + min(60, self._stale_running_timeout)
        await self._drain_links()
        claim_limit = max(1, int(limit or self._claim_limit))
        if force:
            claimed_rows = await self._repository.claim_projection_jobs(
                consumer_name=self.name,
                limit=claim_limit,
            )
        else:
            self.next_claim_at = None
            claimed_rows = await self._repository.claim_ready_projection_jobs(
                consumer_name=self.name,
                limit=claim_limit,
                on_deferred_until=self._record_claim_deadline,
            )
        if not claimed_rows:
            return 0

        claimed_rows = sorted(
            claimed_rows,
            key=lambda item: (
                float(item.get("created_at", 0.0) or 0.0),
                str(item.get("event_id", "")),
            ),
        )
        jobs, missing_leases = await self.batches.build(claimed_rows, self._l1_store)
        if missing_leases:
            for lease in missing_leases:
                bound = await self._repository.bind_projection_job_batch(
                    [lease],
                    consumer_name=self.name,
                )
                if bound != 1:
                    logger.warning(
                        "L2 missing-event projection attempt could not be bound",
                        event_id=lease.event_id,
                    )
                    continue
                await self._repository.fail_projection_jobs(
                    [lease],
                    error_text="l1_event_not_found",
                    requeue=False,
                )
            await self._drain_links()
            logger.warning(
                "L2 projection jobs referenced missing L1 events",
                event_ids=[lease.event_id for lease in missing_leases],
            )

        live_ids = {
            str(row["event_id"]) for row in claimed_rows
            if str(row.get("batch_owner") or "").startswith(LIVE_OWNER_PREFIX)
        }
        for job in jobs:
            job.interactive = bool(live_ids) and all(key in live_ids for key in job.event_ids)
        jobs.sort(key=lambda job: not job.interactive)
        enqueued = 0
        for job in jobs:
            bound = await self._repository.bind_projection_job_batch(
                job.projection_leases,
                consumer_name=self.name,
                attempt_key=job.attempt_key,
            )
            if bound != len(job.projection_leases):
                logger.warning(
                    "L2 projection batch descriptor could not be bound",
                    job_id=job.job_id,
                    event_ids=job.event_ids,
                )
                continue
            await self._enqueue(job)
            enqueued += 1
        return enqueued

    def _record_claim_deadline(self, due_at: float) -> None:
        if self.next_claim_at is None or due_at < self.next_claim_at:
            self.next_claim_at = due_at

    async def execute(
        self,
        job: L2BatchJob,
        *,
        extract: Callable[[L2BatchJob], Awaitable[dict[str, Any]]],
        finish: Callable[[L2BatchJob, dict[str, Any]], Awaitable[None]],
    ) -> dict[str, Any] | None:
        """Run only a live attempt and commit only after all governed writeback."""
        if not await self.mark_running(job):
            return None
        lease_lost = asyncio.Event()
        heartbeat_task = None
        if job.projection_leases and self._repository is not None:
            heartbeat_task = asyncio.create_task(self._run_projection_heartbeat(job, lease_lost))
        try:
            result = self._validate_extract_result(await extract(job))
            if lease_lost.is_set():
                raise RuntimeError("projection_attempt_fenced_during_extraction")
            await finish(job, result)
        finally:
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                # A cancelled heartbeat is expected. Cancellation of this worker must propagate.
                await asyncio.gather(heartbeat_task, return_exceptions=True)
                if not heartbeat_task.cancelled():
                    heartbeat_task.result()

        if lease_lost.is_set():
            raise RuntimeError("projection_attempt_fenced_before_completion")
        if job.projection_leases and self._repository is not None:
            completed = await self._repository.complete_projection_jobs(job.projection_leases)
            if completed != len(job.projection_leases):
                raise RuntimeError("projection_attempt_fenced_before_completion")
            if job.interactive:
                for event in job.events:
                    if event.get("source") == "chat" and event.get("event_type") == EventTypes.USER_MESSAGE:
                        await notify_chat_memory_projected(
                            user_id=str(event.get("user_id") or ""),
                            session_id=str(event.get("session_id") or ""),
                            message_id=str(event.get("idempotency_key") or ""),
                        )
            await self._drain_links()
        return result

    async def mark_running(self, job: L2BatchJob) -> bool:
        if not job.event_ids or self._repository is None:
            return True
        if not job.projection_leases:
            logger.warning(
                "L2 extract skipped without a durable projection lease",
                job_id=job.job_id,
                event_ids=job.event_ids,
            )
            return False

        transitioned = await self._repository.mark_projection_jobs_running(
            job.projection_leases,
            consumer_name=self.name,
        )
        if transitioned == len(job.projection_leases):
            return True

        logger.info(
            "L2 extract skipped (stale batch)",
            job_id=job.job_id,
            event_ids=job.event_ids,
        )
        return False

    async def _run_projection_heartbeat(
        self,
        job: L2BatchJob,
        lease_lost: asyncio.Event,
    ) -> None:
        """Keep a running projection batch live until its final fenced write."""

        interval_seconds = max(0.001, float(self.heartbeat_interval_seconds))
        while True:
            await asyncio.sleep(interval_seconds)
            if self._repository is None:
                lease_lost.set()
                return
            try:
                touched = await self._repository.touch_running_projection_jobs(
                    job.projection_leases
                )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.warning(
                    "L2 projection heartbeat failed",
                    job_id=job.job_id,
                    event_ids=job.event_ids,
                    exc_info=True,
                )
                continue
            if touched == len(job.projection_leases):
                continue
            lease_lost.set()
            logger.warning(
                "L2 projection heartbeat lost its lease",
                job_id=job.job_id,
                event_ids=job.event_ids,
                expected_count=len(job.projection_leases),
                touched_count=touched,
            )
            return

    @staticmethod
    def _validate_extract_result(result: Any) -> dict[str, Any]:
        """Normalize completion metrics before any durable completion side effect."""

        if not isinstance(result, dict):
            raise TypeError("L2 extraction result must be a mapping")
        normalized = dict(result)
        for key in (
            "relation_count",
            "assertion_count",
            "mention_count",
            "graph_candidate_count",
            "materialization_count",
            "rejected_graph_candidate_count",
            "contradiction_hint_count",
        ):
            try:
                count = int(normalized.get(key, 0) or 0)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"L2 extraction result has an invalid {key}") from exc
            if count < 0:
                raise ValueError(f"L2 extraction result has a negative {key}")
            normalized[key] = count
        for key in ("touched_entity_ids", "snapshot_refresh_entity_ids"):
            value = normalized.get(key, [])
            if not isinstance(value, list):
                raise TypeError(f"L2 extraction result {key} must be a list")
            normalized[key] = value
        return normalized

    async def fail(self, job: L2BatchJob, exc: Exception) -> Literal["deferred", "failed"]:
        if self._repository is not None and job.projection_leases:
            if isinstance(exc, L2LLMBudgetExceededError):
                await self._repository.defer_projection_jobs(
                    job.projection_leases, until=exc.decision.reset_at,
                    reason="daily_background_token_budget_exceeded",
                )
                return "deferred"
            if isinstance(exc, ProjectionInputsChangedError):
                await self._repository.defer_projection_jobs(
                    job.projection_leases, until=time.time(), reason="projection_inputs_changed",
                )
                return "deferred"
            requeue = (
                exc.retryable if isinstance(exc, L2LLMJsonError)
                else not isinstance(exc, EntityIdentityUnavailableError)
            )
            await self._repository.fail_projection_jobs(
                job.projection_leases,
                error_text=str(exc),
                requeue=requeue,
                terminal_claim_failure=TerminalClaimFailureContext(
                    attempt_key=job.attempt_key,
                    target_id=job.job_id,
                    error_type=type(exc).__name__,
                    reason_code=(
                        "pipeline_retry_budget_exhausted"
                        if requeue
                        else "pipeline_non_retryable_failure"
                    ),
                ),
            )
            await self._drain_links()
        return "failed"
