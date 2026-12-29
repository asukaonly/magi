"""Typed contracts for the batch orchestrator manifest.

task-agnostic: no field here knows about "movies". ``input`` and
``result`` are opaque JSON blobs owned by the task handler.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from magi_plugin_sdk.run_trigger import RunTrigger

if TYPE_CHECKING:
    from ..background.contracts import BackgroundTask


@dataclass(frozen=True, slots=True)
class BatchRunIdentity:
    """Persisted job and lease ownership for one background batch run."""

    job_id: str
    lease_owner: str

    @classmethod
    def from_trigger(cls, trigger: RunTrigger) -> BatchRunIdentity | None:
        if trigger.trigger_type != "batch":
            return None
        if len(trigger.correlation) != 1:
            raise ValueError("Batch trigger must identify exactly one job")
        job_id = trigger.correlation[0]
        lease_owner = trigger.payload.get("lease_owner")
        if not isinstance(job_id, str) or not job_id.strip():
            raise ValueError("Batch trigger must contain a job ID")
        if not isinstance(lease_owner, str) or not lease_owner.strip():
            raise ValueError("Batch trigger must contain a lease owner")
        return cls(job_id=job_id, lease_owner=lease_owner)

    def owns(self, task: BackgroundTask, job: BatchJob) -> bool:
        """Use one origin check for dispatch, recovery, settlement and reporting."""
        spec = task.spec
        return (
            task.task_id == self.lease_owner and self.job_id == job.job_id
            and spec.user_id == job.owner and spec.session_id == job.origin_session_id
            and spec.origin_turn_id == job.origin_turn_id
            and spec.workspace_path == job.seed_spec.get("root")
            and spec.execution_preset == "batch" and not spec.allow_memory_lookup
            and spec.budget_root is None and spec.agent_run_checkpoint is None
            and spec.origin_matches and spec.trigger.requester == job.owner
        )


class BatchJobStatus(str, Enum):
    PLANNING = "planning"
    RUNNING = "running"
    PAUSED = "paused"
    RECONCILING = "reconciling"
    PARTIAL = "partial"
    DONE = "done"
    FAILED = "failed"


class BatchItemStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    NEEDS_REVIEW = "needs_review"
    SKIPPED = "skipped"


TERMINAL_ITEM_STATUSES: frozenset[BatchItemStatus] = frozenset(
    {BatchItemStatus.DONE, BatchItemStatus.FAILED, BatchItemStatus.SKIPPED}
)


@dataclass(frozen=True, slots=True)
class BatchJob:
    job_id: str
    title: str
    owner: str
    origin_session_id: str
    origin_turn_id: str
    handler_config: dict[str, Any]
    seed_spec: dict[str, Any]
    status: BatchJobStatus
    batch_size: int
    concurrency: int
    max_attempts: int
    created_at_ms: int
    updated_at_ms: int
    max_llm_calls: int | None = None
    llm_calls: int = 0

    def concurrency_limit(self, pool_size: int) -> int:
        """Bound leases for this job and leave one shared slot when possible."""
        return min(self.concurrency, max(1, pool_size - 1))


@dataclass(frozen=True, slots=True)
class BatchItem:
    job_id: str
    item_id: str
    input: dict[str, Any]
    status: BatchItemStatus
    attempts: int
    result: dict[str, Any] | None
    error: str | None
    review_reason: str | None
    review_decision: dict[str, Any] | None
    lease_owner: str | None
    updated_at_ms: int


class ItemOutcome(BaseModel):
    """A typed item report. Lease control and scheduling state belong to the host."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    item_id: str = Field(min_length=1)
    status: Literal[BatchItemStatus.DONE, BatchItemStatus.FAILED, BatchItemStatus.SKIPPED, BatchItemStatus.NEEDS_REVIEW]
    result: dict[str, Any] | None = None
    review_reason: str | None = None
    error: str | None = None

    @field_validator("result")
    @classmethod
    def _valid_key(cls, result: dict[str, Any] | None) -> dict[str, Any] | None:
        if result and "dedup_key" in result and (
            not isinstance(result["dedup_key"], str) or not result["dedup_key"].strip()
        ):
            raise ValueError("A deduplication key must be a non-empty string")
        return result


@dataclass(frozen=True, slots=True)
class ReconcileReport:
    job_id: str
    counts: dict[str, int]
    total: int
    conflicts: list[tuple[str, str]]
    complete: bool
