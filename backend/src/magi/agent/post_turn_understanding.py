"""Runtime-scoped admission and recovery for accepted conversation outcomes."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from contextlib import asynccontextmanager
from typing import Any

from magi.config import get_config
from magi.core.logger import get_logger
from magi.memory.chat_turn_links import ExchangeVerifier
from magi.memory.l0.attention_update_scheduler import (
    AcceptedL0AttentionTurn,
    AttentionBatch,
    L0AttentionUpdateScheduler,
    should_update_attention_immediately,
)
from magi.memory.post_turn_contracts import PostTurnOutbox

from .post_turn_attention import PostTurnAttention
from .post_turn_batch import PostTurnBatchProcessor
from .post_turn_outcomes import (
    AcceptedBackgroundAttempt,
    AcceptedBackgroundCompletion,
    AcceptedConversationOutcome,
    finite_positive_timestamp,
    normalize_background_attempt,
    normalize_completion,
    normalize_outcome,
)

logger = get_logger(__name__)

_PROCESSED_OUTCOME_DEDUPE_LIMIT = 8192
_TERMINAL_TASK_BARRIER_LIMIT = 4096
_REVOKED_SOURCE_CUTOFF_LIMIT = 8192


class PostTurnUnderstandingService:
    """Own one runtime-wide scheduler for accepted conversation outcomes."""

    def __init__(
        self,
        *,
        unified_memory: Any,
        self_memory: Any,
        chat_store: PostTurnOutbox,
        verify_exchange: ExchangeVerifier | None = None,
    ) -> None:
        if chat_store is None:
            raise ValueError("Post-turn understanding requires the durable chat store")
        self._unified_memory = unified_memory
        self._self_memory = self_memory
        self._outbox = chat_store
        self._recovery_task: asyncio.Task[None] | None = None
        self._committed = asyncio.Event()
        self._outcomes: dict[str, AcceptedConversationOutcome] = {}
        self._processed_outcome_ids: set[str] = set()
        self._processed_outcome_order: deque[str] = deque()
        self._pending_direct_ids: set[str] = set()
        self._terminal_task_keys: set[tuple[str, str, int]] = set()
        self._terminal_task_order: deque[tuple[str, str, int]] = deque()
        self._latest_task_attempts: dict[tuple[str, str], int] = {}
        self._latest_task_order: deque[tuple[str, str]] = deque()
        self._revoked_source_cutoffs: dict[tuple[str, str], float] = {}
        self._revoked_source_order: deque[tuple[str, str]] = deque()
        self._session_locks: dict[str, asyncio.Lock] = {}
        self._session_lock_users: dict[str, int] = {}
        self._session_registry_lock = asyncio.Lock()
        self._admission_lock = asyncio.Lock()
        self._attention = PostTurnAttention(
            unified_memory=unified_memory,
            latest_task_attempts=self._latest_task_attempts,
            terminal_task_keys=self._terminal_task_keys,
            session_guard=self._session_guard,
            memory_epoch_matches=self._memory_epoch_matches,
        )
        self._batches = PostTurnBatchProcessor(
            unified_memory=unified_memory,
            self_memory=self_memory,
            outbox=chat_store,
            outcomes=self._outcomes,
            session_guard=self._session_guard,
            memory_epoch_matches=self._memory_epoch_matches,
            outcome_is_revoked=self._outcome_is_revoked,
            attention=self._attention,
            verify_exchange=verify_exchange,
        )
        self._scheduler = self._build_scheduler()

    async def start(self) -> None:
        """Recover chat-owned intents without reconstructing a second transcript."""
        if self._recovery_task is not None:
            return
        self._recovery_task = asyncio.create_task(self._recover_outcomes(), name="post-turn-recovery")

    async def recover_ready_once(self) -> int:
        """Admit one bounded page while preserving frozen batch membership."""
        rows = await self._outbox.list_ready_post_turn_outcomes()
        admitted = 0
        for row in rows:
            admitted += int(await self.admit(AcceptedConversationOutcome(
                outcome_id=row["outcome_id"], source_turn_id=row["source_turn_id"],
                user_id=row["user_id"], session_id=row["session_id"],
                user_message=row["user_message"], assistant_response=row["assistant_response"],
                epoch=self._current_memory_epoch(), accepted_at=row["accepted_at_ms"] / 1000,
                persona_id=row["persona_id"] or "", execution_mode=row["execution_mode"],
                incoming_fact_kind="worker_update" if row["task_id"] else "user_message",
                task_id=row["task_id"], task_attempt=row["task_attempt"],
                delivery_attempt_no=row["delivery_attempt_no"], source_message_ids=row["source_message_ids"],
                batch_id=row["batch_id"], immediate=bool(row["batch_id"]) or should_update_attention_immediately(
                    user_message=row["user_message"], incoming_fact_kind="worker_update" if row["task_id"] else "user_message",
                ),
            )))
        return admitted

    async def get_status(self) -> dict[str, Any]:
        """Expose content-free diagnostics for the existing memory processing surface."""
        return await self._outbox.post_turn_status()

    async def retry_failed(self, *, limit: int = 100) -> int:
        """Retry terminal work through the same ownership and forgetting checks."""
        return await self._outbox.retry_failed_post_turn_batches(limit=limit)

    def notify_committed(self) -> None:
        """Wake the sole reader of accepted outcomes without copying transcript data."""
        self._committed.set()

    async def _recover_outcomes(self) -> None:
        while True:
            self._committed.clear()
            try:
                await self.recover_ready_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Post-turn durable recovery failed")
            try:
                await asyncio.wait_for(self._committed.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass

    @property
    def scheduler(self) -> L0AttentionUpdateScheduler | None:
        """Expose the shared scheduler for runtime observability and tests."""

        return self._scheduler

    async def admit(self, outcome: AcceptedConversationOutcome) -> bool:
        """Admit one accepted outcome using its stable outcome identity."""

        normalized = normalize_outcome(outcome)
        if normalized is None or self._scheduler is None:
            return False
        async with self._admission_lock:
            if (
                normalized.outcome_id in self._outcomes
                or normalized.outcome_id in self._processed_outcome_ids
                or self._outcome_is_revoked_locked(normalized)
            ):
                return False
            self._remember_task_attempt_locked(normalized)
            self._outcomes[normalized.outcome_id] = normalized
            queued = await self._scheduler.enqueue(
                AcceptedL0AttentionTurn(
                    user_id=normalized.user_id,
                    session_id=normalized.session_id,
                    turn_id=normalized.outcome_id,
                    user_message=normalized.user_message,
                    assistant_response=normalized.assistant_response,
                    epoch=normalized.epoch,
                    accepted_at=normalized.accepted_at,
                    persona_id=normalized.persona_id,
                    incoming_fact_kind=normalized.incoming_fact_kind,
                    execution_mode=normalized.execution_mode,
                    immediate=normalized.immediate,
                    batch_id=normalized.batch_id,
                )
            )
            if not queued:
                self._outcomes.pop(normalized.outcome_id, None)
            return queued

    async def admit_background_completion(
        self,
        completion: AcceptedBackgroundCompletion,
    ) -> bool:
        """Close task-linked L0 attention after a terminal message is durable."""

        normalized = normalize_completion(completion)
        if normalized is None:
            return False
        expected_epoch = self._current_memory_epoch()

        terminal_key = (
            normalized.session_id,
            normalized.task_id,
            normalized.task_attempt,
        )
        async with self._admission_lock:
            if (
                normalized.outcome_id in self._processed_outcome_ids
                or normalized.outcome_id in self._pending_direct_ids
            ):
                return False
            self._pending_direct_ids.add(normalized.outcome_id)
            self._remember_terminal_task_locked(terminal_key)
            self._remember_latest_task_attempt_locked(
                normalized.session_id,
                normalized.task_id,
                normalized.task_attempt,
            )

        try:
            await self._attention.resolve_terminal(
                normalized,
                expected_epoch=expected_epoch,
            )
        except BaseException:
            async with self._admission_lock:
                self._pending_direct_ids.discard(normalized.outcome_id)
            raise

        async with self._admission_lock:
            self._pending_direct_ids.discard(normalized.outcome_id)
            self._remember_processed_outcome_locked(normalized.outcome_id)
        return True

    async def admit_background_attempt(
        self,
        attempt: AcceptedBackgroundAttempt,
    ) -> bool:
        """Reopen existing task attention for one durably started retry."""

        normalized = normalize_background_attempt(attempt)
        if normalized is None:
            return False
        expected_epoch = self._current_memory_epoch()
        terminal_key = (
            normalized.session_id,
            normalized.task_id,
            normalized.task_attempt,
        )
        async with self._admission_lock:
            if (
                normalized.outcome_id in self._processed_outcome_ids
                or normalized.outcome_id in self._pending_direct_ids
            ):
                return False
            self._pending_direct_ids.add(normalized.outcome_id)
            self._remember_latest_task_attempt_locked(
                normalized.session_id,
                normalized.task_id,
                normalized.task_attempt,
            )
            already_terminal = terminal_key in self._terminal_task_keys

        try:
            if not already_terminal:
                await self._attention.reopen_task(
                    normalized,
                    expected_epoch=expected_epoch,
                )
        except BaseException:
            async with self._admission_lock:
                self._pending_direct_ids.discard(normalized.outcome_id)
            raise

        async with self._admission_lock:
            self._pending_direct_ids.discard(normalized.outcome_id)
            self._remember_processed_outcome_locked(normalized.outcome_id)
        return True

    async def discard_session(self, session_id: str) -> None:
        """Discard queued outcomes for one destructively cleared session."""

        normalized_session_id = str(session_id or "").strip()
        if not normalized_session_id:
            return
        await self._outbox.cancel_post_turn_outcomes(session_id=normalized_session_id)
        async with self._admission_lock:
            scheduler = self._scheduler
            if scheduler is not None:
                await scheduler.discard_session(normalized_session_id)
            for outcome_id, outcome in tuple(self._outcomes.items()):
                if outcome.session_id == normalized_session_id:
                    self._outcomes.pop(outcome_id, None)
            for terminal_key in tuple(self._terminal_task_keys):
                if terminal_key[0] == normalized_session_id:
                    self._terminal_task_keys.discard(terminal_key)
            self._terminal_task_order = deque(
                key
                for key in self._terminal_task_order
                if key[0] != normalized_session_id
            )
            for task_key in tuple(self._latest_task_attempts):
                if task_key[0] == normalized_session_id:
                    self._latest_task_attempts.pop(task_key, None)
            self._latest_task_order = deque(
                key
                for key in self._latest_task_order
                if key[0] != normalized_session_id
            )
            for source_key in tuple(self._revoked_source_cutoffs):
                if source_key[0] == normalized_session_id:
                    self._revoked_source_cutoffs.pop(source_key, None)
            self._revoked_source_order = deque(
                key
                for key in self._revoked_source_order
                if key[0] != normalized_session_id
            )

    async def revoke_source_turns(
        self,
        *,
        session_id: str,
        source_turn_ids: tuple[str, ...] | list[str] | set[str],
        revoked_at: float | None = None,
    ) -> int:
        """Revoke accepted outcomes at or before one exact deletion boundary."""

        normalized_session_id = str(session_id or "").strip()
        normalized_turn_ids = tuple(
            dict.fromkeys(
                normalized
                for value in source_turn_ids
                if (normalized := str(value or "").strip())
            )
        )
        if not normalized_session_id or not normalized_turn_ids:
            return 0
        cutoff = finite_positive_timestamp(revoked_at) or time.time()
        await self._outbox.cancel_post_turn_outcomes(
            session_id=normalized_session_id, turn_ids=normalized_turn_ids, cutoff_at=cutoff,
        )
        async with self._admission_lock:
            for turn_id in normalized_turn_ids:
                self._remember_revoked_source_locked(
                    normalized_session_id,
                    turn_id,
                    cutoff,
                )
            revoked_outcome_ids = {
                outcome_id
                for outcome_id, outcome in self._outcomes.items()
                if outcome.session_id == normalized_session_id
                and outcome.source_turn_id in normalized_turn_ids
                and outcome.accepted_at <= cutoff
            }
            scheduler = self._scheduler
            if scheduler is not None and revoked_outcome_ids:
                await scheduler.discard_turns(
                    normalized_session_id,
                    revoked_outcome_ids,
                )
        async with self._session_guard(normalized_session_id):
            return len(revoked_outcome_ids)

    async def shutdown(
        self,
        *,
        flush: bool = True,
        timeout_seconds: float = 5.0,
    ) -> bool:
        """Flush and close the runtime-wide scheduler."""
        if self._recovery_task is not None:
            self._recovery_task.cancel()
            await asyncio.gather(self._recovery_task, return_exceptions=True)
            self._recovery_task = None
        scheduler = self._scheduler
        if scheduler is None:
            return True
        return await scheduler.shutdown(
            flush=flush,
            timeout_seconds=timeout_seconds,
        )

    def has_pending_work(self, session_id: str | None = None) -> bool:
        """Return whether the shared scheduler still has admitted work."""

        scheduler = self._scheduler
        if scheduler is None:
            return False
        return scheduler.has_pending_work(session_id=session_id)

    def _build_scheduler(self) -> L0AttentionUpdateScheduler | None:
        l0_store = getattr(self._unified_memory, "l0", None)
        if l0_store is None and self._self_memory is None:
            return None
        return L0AttentionUpdateScheduler(
            processor=self._batches.process_batch,
            config_getter=self._attention_update_config,
            finalizer=self._finalize_outcomes,
            max_batch_attempts=1,
        )

    def _attention_update_config(self) -> Any:
        getter = getattr(self._unified_memory, "_memory_config_getter", None)
        if callable(getter):
            return getter()
        return get_config().agent.memory

    def _current_memory_epoch(self) -> int | None:
        if self._unified_memory is None:
            return None
        getter = getattr(self._unified_memory, "memory_operation_epoch", None)
        return int(getter()) if callable(getter) else None

    def _memory_epoch_matches(self, expected_epoch: int) -> bool:
        current_epoch = self._current_memory_epoch()
        return current_epoch is None or current_epoch == int(expected_epoch)

    def _finalize_outcomes(self, batch: AttentionBatch, reason: str) -> None:
        for turn in batch:
            self._outcomes.pop(turn.turn_id, None)
            if reason in {"success", "revoked"}:
                self._remember_processed_outcome_locked(turn.turn_id)

    def _remember_processed_outcome_locked(self, outcome_id: str) -> None:
        if outcome_id in self._processed_outcome_ids:
            return
        self._processed_outcome_ids.add(outcome_id)
        self._processed_outcome_order.append(outcome_id)
        while len(self._processed_outcome_order) > _PROCESSED_OUTCOME_DEDUPE_LIMIT:
            expired = self._processed_outcome_order.popleft()
            self._processed_outcome_ids.discard(expired)

    def _remember_task_attempt_locked(
        self,
        outcome: AcceptedConversationOutcome,
    ) -> None:
        if outcome.task_id is None or outcome.task_attempt is None:
            return
        self._remember_latest_task_attempt_locked(
            outcome.session_id,
            outcome.task_id,
            outcome.task_attempt,
        )

    def _remember_latest_task_attempt_locked(
        self,
        session_id: str,
        task_id: str,
        task_attempt: int,
    ) -> None:
        key = (session_id, task_id)
        current = self._latest_task_attempts.get(key)
        if current is not None and current >= task_attempt:
            return
        self._latest_task_attempts[key] = task_attempt
        if key not in self._latest_task_order:
            self._latest_task_order.append(key)
        while len(self._latest_task_order) > _TERMINAL_TASK_BARRIER_LIMIT:
            expired = self._latest_task_order.popleft()
            self._latest_task_attempts.pop(expired, None)

    def _remember_revoked_source_locked(
        self,
        session_id: str,
        source_turn_id: str,
        cutoff: float,
    ) -> None:
        key = (session_id, source_turn_id)
        current = self._revoked_source_cutoffs.get(key)
        self._revoked_source_cutoffs[key] = max(current or 0.0, cutoff)
        if key not in self._revoked_source_order:
            self._revoked_source_order.append(key)
        while len(self._revoked_source_order) > _REVOKED_SOURCE_CUTOFF_LIMIT:
            expired = self._revoked_source_order.popleft()
            self._revoked_source_cutoffs.pop(expired, None)

    def _outcome_is_revoked_locked(
        self,
        outcome: AcceptedConversationOutcome,
    ) -> bool:
        cutoff = self._revoked_source_cutoffs.get(
            (outcome.session_id, outcome.source_turn_id)
        )
        return cutoff is not None and outcome.accepted_at <= cutoff

    def _outcome_is_revoked(
        self,
        outcome: AcceptedConversationOutcome,
    ) -> bool:
        return self._outcome_is_revoked_locked(outcome)

    def _remember_terminal_task_locked(
        self,
        key: tuple[str, str, int],
    ) -> None:
        if key in self._terminal_task_keys:
            return
        self._terminal_task_keys.add(key)
        self._terminal_task_order.append(key)
        while len(self._terminal_task_order) > _TERMINAL_TASK_BARRIER_LIMIT:
            expired = self._terminal_task_order.popleft()
            self._terminal_task_keys.discard(expired)

    @asynccontextmanager
    async def _session_guard(self, session_id: str):
        async with self._session_registry_lock:
            lock = self._session_locks.get(session_id)
            if lock is None:
                lock = asyncio.Lock()
                self._session_locks[session_id] = lock
            self._session_lock_users[session_id] = (
                self._session_lock_users.get(session_id, 0) + 1
            )
        acquired = False
        try:
            await lock.acquire()
            acquired = True
            yield
        finally:
            if acquired:
                lock.release()
            async with self._session_registry_lock:
                remaining = self._session_lock_users.get(session_id, 1) - 1
                if remaining <= 0:
                    self._session_lock_users.pop(session_id, None)
                    if self._session_locks.get(session_id) is lock:
                        self._session_locks.pop(session_id, None)
                else:
                    self._session_lock_users[session_id] = remaining


__all__ = [
    "AcceptedBackgroundAttempt",
    "AcceptedBackgroundCompletion",
    "AcceptedConversationOutcome",
    "PostTurnUnderstandingService",
]
