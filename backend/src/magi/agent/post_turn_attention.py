"""Bind conversation evidence to L0 attention items and reconcile task attempts."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from typing import Any

from magi.core.sqlite import sqlite_connection_async
from magi.memory.l0.attention import (
    AttentionActionType,
    AttentionKind,
    AttentionUpdateAction,
)
from magi.memory.l0.working.source_forgetting import (
    forgotten_attention_source_references,
    forgotten_attention_turn_cutoffs,
)
from magi.memory.source_event_governance import (
    chat_session_source_reference,
    latest_post_turn_forget_cutoff,
)

from .post_turn_outcomes import (
    AcceptedBackgroundAttempt,
    AcceptedBackgroundCompletion,
    AcceptedConversationOutcome,
    nonnegative_int,
)


class PostTurnAttention:
    def __init__(
        self,
        *,
        unified_memory: Any,
        latest_task_attempts: dict[tuple[str, str], int],
        terminal_task_keys: set[tuple[str, str, int]],
        session_guard: Callable[[str], AbstractAsyncContextManager[None]],
        memory_epoch_matches: Callable[[int], bool],
    ) -> None:
        self._unified_memory = unified_memory
        self._latest_task_attempts = latest_task_attempts
        self._terminal_task_keys = terminal_task_keys
        self._session_guard = session_guard
        self._memory_epoch_matches = memory_epoch_matches

    def bind_actions(
        self,
        actions: tuple[AttentionUpdateAction, ...],
        *,
        outcome_by_id: dict[str, AcceptedConversationOutcome],
        current_attention: list[dict[str, Any]],
    ) -> tuple[AttentionUpdateAction, ...]:
        current_by_id = {
            str(item.get("item_id") or ""): item
            for item in current_attention
            if str(item.get("item_id") or "")
        }
        bound: list[AttentionUpdateAction] = []
        for action in actions:
            sources = tuple(
                outcome_by_id[outcome_id]
                for outcome_id in action.source_turn_ids
                if outcome_id in outcome_by_id
            )
            source_turn_ids = tuple(
                dict.fromkeys(
                    outcome.source_turn_id
                    for outcome in sources
                    if outcome.source_turn_id
                )
            )
            if not source_turn_ids:
                continue
            source_task_ids = {
                outcome.task_id
                for outcome in sources
                if outcome.task_id
            }
            source_task_attempts = {
                outcome.task_attempt
                for outcome in sources
                if outcome.task_attempt is not None
            }
            target = current_by_id.get(str(action.target_item_id or ""))
            target_task_id = str((target or {}).get("task_id") or "").strip() or None
            target_task_attempt = _item_task_attempt(target)
            source_opens_task_loop = (
                target is None
                and action.action is AttentionActionType.ADD
                and action.kind is AttentionKind.OPEN_LOOP
            )
            task_id = target_task_id
            task_attempt = target_task_attempt
            if source_opens_task_loop:
                task_id = (
                    next(iter(source_task_ids))
                    if len(source_task_ids) == 1
                    else None
                )
                task_attempt = (
                    next(iter(source_task_attempts))
                    if len(source_task_attempts) == 1
                    else None
                )
            outcomes_session = sources[0].session_id if sources else None
            if (
                task_id
                and task_attempt is not None
                and outcomes_session is not None
            ):
                task_attempt = max(
                    task_attempt,
                    self._latest_task_attempts.get(
                        (outcomes_session, task_id),
                        task_attempt,
                    ),
                )
            rebound = replace(
                action,
                source_turn_ids=source_turn_ids,
                source_event_ids=(),
                task_id=task_id,
                task_attempt=task_attempt,
            )
            if (
                task_id
                and task_attempt is not None
                and outcomes_session is not None
                and (
                    (
                        outcomes_session,
                        task_id,
                        task_attempt,
                    ) in self._terminal_task_keys
                    or task_attempt
                    < self._latest_task_attempts.get(
                        (outcomes_session, task_id),
                        task_attempt,
                    )
                )
                and rebound.action is not AttentionActionType.RESOLVE
            ):
                continue
            bound.append(rebound)
        return tuple(bound)

    async def resolve_terminal(
        self,
        completion: AcceptedBackgroundCompletion,
        *,
        expected_epoch: int | None,
    ) -> None:
        l0_store = getattr(self._unified_memory, "l0", None)
        if l0_store is None:
            return
        if self._unified_memory is None:
            async with self._session_guard(completion.session_id):
                if not await self._direct_outcome_is_active(
                    completion,
                    expected_epoch=expected_epoch,
                ):
                    return
                await self._apply_terminal_resolution(l0_store, completion)
                checkpoint = getattr(l0_store, "checkpoint_session", None)
                if callable(checkpoint):
                    await checkpoint(completion.session_id)
        else:
            async with self._unified_memory.memory_operation_guard():
                async with self._session_guard(completion.session_id):
                    if not await self._direct_outcome_is_active(
                        completion,
                        expected_epoch=expected_epoch,
                    ):
                        return
                    await self._apply_terminal_resolution(l0_store, completion)
                    checkpoint = getattr(l0_store, "checkpoint_session", None)
                    if callable(checkpoint):
                        await checkpoint(completion.session_id)

    async def _apply_terminal_resolution(
        self,
        l0_store: Any,
        completion: AcceptedBackgroundCompletion,
    ) -> None:
        for _attempt in range(3):
            snapshot = await l0_store.get_attention_snapshot(completion.session_id)
            actions = _terminal_resolution_actions(completion, snapshot)
            if not actions:
                return
            updated = await l0_store.apply_attention_actions(
                session_id=completion.session_id,
                user_id=completion.user_id,
                actions=actions,
                expected_revision=int(snapshot.get("revision") or 0),
                last_processed_turn_id=(
                    completion.source_turn_id or completion.outcome_id
                ),
                source_texts=(),
                source_turn_accepted_at={},
            )
            if updated is not None:
                return
        raise RuntimeError("L0 background completion conflicted repeatedly")

    async def reopen_task(
        self,
        attempt: AcceptedBackgroundAttempt,
        *,
        expected_epoch: int | None,
    ) -> None:
        l0_store = getattr(self._unified_memory, "l0", None)
        if l0_store is None:
            return
        if self._unified_memory is None:
            async with self._session_guard(attempt.session_id):
                if not await self._attempt_can_reopen(
                    attempt,
                    expected_epoch=expected_epoch,
                ):
                    return
                await self._apply_attempt_reopen(l0_store, attempt)
                checkpoint = getattr(l0_store, "checkpoint_session", None)
                if callable(checkpoint):
                    await checkpoint(attempt.session_id)
        else:
            async with self._unified_memory.memory_operation_guard():
                async with self._session_guard(attempt.session_id):
                    if not await self._attempt_can_reopen(
                        attempt,
                        expected_epoch=expected_epoch,
                    ):
                        return
                    await self._apply_attempt_reopen(l0_store, attempt)
                    checkpoint = getattr(l0_store, "checkpoint_session", None)
                    if callable(checkpoint):
                        await checkpoint(attempt.session_id)

    async def _apply_attempt_reopen(
        self,
        l0_store: Any,
        attempt: AcceptedBackgroundAttempt,
    ) -> None:
        for _attempt in range(3):
            snapshot = await l0_store.get_attention_snapshot(attempt.session_id)
            action = _attempt_reopen_action(attempt, snapshot)
            if action is None:
                return
            updated = await l0_store.apply_attention_actions(
                session_id=attempt.session_id,
                user_id=attempt.user_id,
                actions=(action,),
                expected_revision=int(snapshot.get("revision") or 0),
                last_processed_turn_id=(
                    attempt.source_turn_id or attempt.outcome_id
                ),
                source_texts=(),
                source_turn_accepted_at={},
            )
            if updated is not None:
                return
        raise RuntimeError("L0 background attempt conflicted repeatedly")

    async def _attempt_can_reopen(
        self,
        attempt: AcceptedBackgroundAttempt,
        *,
        expected_epoch: int | None,
    ) -> bool:
        terminal_key = (
            attempt.session_id,
            attempt.task_id,
            attempt.task_attempt,
        )
        if terminal_key in self._terminal_task_keys:
            return False
        return await self._direct_outcome_is_active(
            attempt,
            expected_epoch=expected_epoch,
        )

    async def _direct_outcome_is_active(
        self,
        outcome: AcceptedBackgroundAttempt | AcceptedBackgroundCompletion,
        *,
        expected_epoch: int | None,
    ) -> bool:
        """Check direct task-lifecycle updates at their serialization point."""

        if expected_epoch is not None and not self._memory_epoch_matches(
            expected_epoch
        ):
            return False
        l0_store = getattr(self._unified_memory, "l0", None)
        database_path = str(
            getattr(self._unified_memory, "memory_db_path", "")
            or getattr(l0_store, "checkpoint_db_path", "")
            or ""
        ).strip()
        if not database_path:
            return True
        source_turn_id = str(outcome.source_turn_id or "").strip()
        references = [source_turn_id]
        if outcome.user_id and outcome.session_id:
            references.append(
                chat_session_source_reference(
                    user_id=outcome.user_id,
                    session_id=outcome.session_id,
                )
            )
        async with sqlite_connection_async(database_path) as db:
            permanently_forgotten = await forgotten_attention_source_references(
                db,
                references,
            )
            turn_cutoffs = await forgotten_attention_turn_cutoffs(
                db,
                (source_turn_id,),
            )
            global_forget_cutoff = await latest_post_turn_forget_cutoff(db)
        if expected_epoch is not None and not self._memory_epoch_matches(
            expected_epoch
        ):
            return False
        return bool(
            not permanently_forgotten
            and source_turn_id not in turn_cutoffs
            and outcome.accepted_at > global_forget_cutoff
        )


def _terminal_resolution_actions(
    completion: AcceptedBackgroundCompletion,
    snapshot: dict[str, Any],
) -> tuple[AttentionUpdateAction, ...]:
    items = list(snapshot.get("items") or [])
    targets = [
        item
        for item in items
        if str(item.get("task_id") or "").strip() == completion.task_id
        and _item_task_attempt(item) <= completion.task_attempt
    ]
    return tuple(
        AttentionUpdateAction(
            action=AttentionActionType.RESOLVE,
            target_item_id=str(item.get("item_id") or "").strip(),
            task_id=completion.task_id,
            task_attempt=completion.task_attempt,
        )
        for item in targets
        if str(item.get("item_id") or "").strip()
        and str(item.get("status") or "") in {"active", "background"}
    )


def _attempt_reopen_action(
    attempt: AcceptedBackgroundAttempt,
    snapshot: dict[str, Any],
) -> AttentionUpdateAction | None:
    candidates = [
        item
        for item in snapshot.get("items") or ()
        if str(item.get("task_id") or "").strip() == attempt.task_id
        and _item_task_attempt(item) < attempt.task_attempt
    ]
    if not candidates:
        return None
    target = max(
        candidates,
        key=lambda item: (
            _item_task_attempt(item),
            float(item.get("last_reinforced_at") or 0.0),
        ),
    )
    target_id = str(target.get("item_id") or "").strip()
    if not target_id:
        return None
    return AttentionUpdateAction(
        action=AttentionActionType.REINFORCE,
        target_item_id=target_id,
        task_id=attempt.task_id,
        task_attempt=attempt.task_attempt,
    )


def _item_task_attempt(item: Any) -> int:
    if not isinstance(item, dict):
        return 0
    value = item.get("task_attempt")
    if value is None:
        metadata = item.get("metadata")
        if isinstance(metadata, dict):
            value = metadata.get("task_attempt")
    normalized = nonnegative_int(value)
    return normalized if normalized is not None else 0
