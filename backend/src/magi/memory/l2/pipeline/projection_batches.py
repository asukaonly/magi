"""Build extraction batches from durably claimed L2 rows and their original events."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

from ...event_contracts import MemoryEvent
from ...l1.event_store import L1EventStore
from ..batching_policy import (
    DEFAULT_L2_MAX_ESTIMATED_TOKENS_PER_BATCH,
    DEFAULT_L2_MAX_EVENTS_PER_BATCH,
    BatchingPolicy,
    BucketState,
    decide_flush,
)
from ..projection.chat_schedule import LIVE_OWNER_PREFIX
from ..models import L2BatchJob, L2PendingBatchBucket, L2ProjectionLease, build_l2_batch_bucket_key


@dataclass
class _ProjectionBatchBuildState:
    jobs: list[L2BatchJob] = field(default_factory=list)
    missing_leases: list[L2ProjectionLease] = field(default_factory=list)
    buckets: dict[str, L2PendingBatchBucket] = field(default_factory=dict)


class ProjectionBatchBuilder:
    """Apply owner grouping, per-source limits and durable single-record retries."""

    def __init__(self, flush_interval_seconds: int, record_flush: Callable[[L2BatchJob], None]) -> None:
        self.flush_interval_seconds = flush_interval_seconds
        self._record_flush = record_flush

    async def build(
        self,
        rows: list[dict[str, Any]],
        l1_store: L1EventStore,
    ) -> tuple[list[L2BatchJob], list[L2ProjectionLease]]:
        state = _ProjectionBatchBuildState()

        events = await l1_store.get_active_memory_events([str(row["event_id"]) for row in rows])
        for row in rows:
            event_id = str(row.get("event_id", "")).strip()
            if not event_id:
                continue
            event = events.get(event_id)
            if event is None:
                state.missing_leases.append(_projection_lease(row))
                continue
            self._add_projection_event_to_batch_state(state, row=row, event=event)

        self._flush_remaining_projection_buckets(state)
        return state.jobs, state.missing_leases

    def _add_projection_event_to_batch_state(
        self,
        state: _ProjectionBatchBuildState,
        *,
        row: dict[str, Any],
        event: MemoryEvent,
    ) -> None:
        # Durable single-record recovery must not inherit source or catch-up batching.
        if row.get("max_events") == 1:
            state.jobs.append(self._build_direct_projection_job(event, row=row))
            return
        max_events, max_estimated_tokens = self._resolve_batch_limits(event)
        normalized_owner_key = _projection_owner_key(row, event)
        bucket_key = build_l2_batch_bucket_key(
            session_id=event.session_id,
            user_id=event.user_id,
            owner_key=normalized_owner_key,
        )
        if normalized_owner_key and normalized_owner_key.startswith(LIVE_OWNER_PREFIX):
            bucket_key = normalized_owner_key
        if bucket_key is None:
            state.jobs.append(self._build_direct_projection_job(event, row=row))
            return

        bucket = state.buckets.get(bucket_key)
        if bucket is None:
            bucket = L2PendingBatchBucket.for_owner(
                session_id=event.session_id,
                user_id=event.user_id,
                owner_key=normalized_owner_key,
                max_events=max_events,
                max_estimated_tokens=max_estimated_tokens,
            )
            state.buckets[bucket_key] = bucket
        bucket.add_event(
            self._serialize_event_for_batch(event),
            estimated_tokens=self._estimate_event_tokens(event.content),
            max_events=max_events,
            max_estimated_tokens=max_estimated_tokens,
            projection_lease=_projection_lease(row),
        )
        flush_reason = self.flush_reason(bucket)
        if flush_reason is None:
            return
        state.jobs.append(self._build_projection_bucket_job(bucket, flush_reason=flush_reason))
        state.buckets.pop(bucket_key, None)

    def _build_direct_projection_job(
        self,
        event: MemoryEvent,
        *,
        row: dict[str, Any],
    ) -> L2BatchJob:
        job = L2BatchJob(
            job_id=f"projection:{event.event_id}",
            bucket_key=f"event:{event.event_id}",
            events=[self._serialize_event_for_batch(event)],
            flush_reason="projection_direct",
            estimated_tokens=self._estimate_event_tokens(event.content),
            session_id=event.session_id,
            user_id=event.user_id,
            projection_leases=[_projection_lease(row)],
        )
        self._record_flush(job)
        return job

    def _flush_remaining_projection_buckets(self, state: _ProjectionBatchBuildState) -> None:
        for bucket in state.buckets.values():
            state.jobs.append(
                self._build_projection_bucket_job(bucket, flush_reason="projection_ready")
            )
        state.buckets.clear()

    def _build_projection_bucket_job(
        self,
        bucket: L2PendingBatchBucket,
        *,
        flush_reason: str,
    ) -> L2BatchJob:
        job = bucket.build_job(
            flush_reason=flush_reason,
            job_id=f"projection:{bucket.bucket_key}:{int(bucket.newest_event_timestamp * 1000)}",
        )
        self._record_flush(job)
        return job

    def flush_reason(self, bucket: L2PendingBatchBucket) -> str | None:
        policy = BatchingPolicy(
            max_events=bucket.max_events or DEFAULT_L2_MAX_EVENTS_PER_BATCH,
            max_estimated_tokens=(
                bucket.max_estimated_tokens or DEFAULT_L2_MAX_ESTIMATED_TOKENS_PER_BATCH
            ),
            max_wait_seconds=float(max(0, self.flush_interval_seconds)),
        )
        state = BucketState(
            event_count=len(bucket.events),
            estimated_tokens=bucket.estimated_tokens,
            oldest_age_seconds=time.time() - bucket.created_at,
        )
        reason = decide_flush(
            state,
            policy,
            batching_enabled=self.flush_interval_seconds > 0,
        )
        return reason.value if reason is not None else None

    @staticmethod
    def _serialize_event_for_batch(event: MemoryEvent) -> dict[str, Any]:
        payload = cast(dict[str, Any], event.to_dict())
        payload["memory_domain"] = event.memory_domain.label
        payload["ingest_target"] = event.ingest_target.label
        payload["tom_depth"] = event.tom_depth.label
        payload["retention_class"] = event.retention_class.label
        return payload

    @staticmethod
    def _estimate_event_tokens(text: str) -> int:
        normalized = str(text or "").strip()
        return max(1, len(normalized) // 4) if normalized else 1

    @staticmethod
    def _resolve_batch_limits(event: MemoryEvent) -> tuple[int | None, int | None]:
        if not isinstance(event.metadata_json, dict):
            return (None, None)
        max_events = event.metadata_json.get("l2_batch_max_events")
        max_estimated_tokens = event.metadata_json.get("l2_batch_max_estimated_tokens")
        resolved_max_events = max(1, int(max_events)) if max_events is not None else None
        resolved_max_tokens = (
            max(1, int(max_estimated_tokens)) if max_estimated_tokens is not None else None
        )
        return (resolved_max_events, resolved_max_tokens)


def _projection_owner_key(row: dict[str, Any], event: MemoryEvent) -> str | None:
    owner_key = row.get("effective_batch_owner")
    if owner_key is None:
        owner_key = row.get("batch_owner")
    if owner_key is None and isinstance(event.metadata_json, dict):
        owner_key = event.metadata_json.get("l2_batch_owner")
    return str(owner_key) if owner_key is not None else None


def _projection_lease(row: dict[str, Any]) -> L2ProjectionLease:
    return L2ProjectionLease(
        event_id=str(row.get("event_id") or ""),
        lease_token=str(row.get("lease_token") or ""),
        attempt_count=int(row.get("attempt_count") or 0),
    )
