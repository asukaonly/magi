"""Restart and retry recovery for durable chat user-turn delivery."""

from __future__ import annotations

import time

from ...core.logger import get_logger
from ...events.first_context import FIRST_CONTEXT_STORY_INTERACTION_KIND
from ...i18n import t
from ..contracts import (
    CHAT_DELIVERY_STATE_READY,
    CHAT_DELIVERY_STATE_TERMINAL,
    ChatUserTurnDeliveryRecord,
)
from ..memory_projection_clear import (
    ChatMemoryProjectionAdmission,
    ChatMemoryProjectionClearBoundaryCrossed,
    ChatMemoryProjectionClearLifecycle,
)
from .contracts import (
    RecoverableUserTurnReadPort,
    UserMessageProjectorPort,
    UserTurnDeliveryRecoveryStats,
    UserTurnDeliveryRecoveryStorePort,
)
from .envelope import (
    InvalidUserTurnDeliveryEnvelopeError,
    parse_user_turn_runtime_envelope,
)
from .projection import UserTurnProjection
from .scheduler import ChatUserTurnDeliveryScheduler

logger = get_logger(__name__)


class ChatUserTurnDeliveryRecoveryService:
    """Recover accepted user turns across process interruption boundaries."""

    def __init__(
        self,
        *,
        chat_store: UserTurnDeliveryRecoveryStorePort,
        chat_read_service: RecoverableUserTurnReadPort,
        chat_projector: UserMessageProjectorPort,
        delivery_scheduler: ChatUserTurnDeliveryScheduler,
        clear_lifecycle: ChatMemoryProjectionClearLifecycle,
        page_size: int = 250,
    ) -> None:
        self._chat_store = chat_store
        self._chat_read_service = chat_read_service
        self._chat_projector = chat_projector
        self._delivery_scheduler = delivery_scheduler
        self._clear_lifecycle = clear_lifecycle
        self._page_size = max(1, min(int(page_size), 5000))

    async def recover_startup(self) -> UserTurnDeliveryRecoveryStats:
        """Invalidate pre-restart attempts, then replay unfinished turns."""

        stats = UserTurnDeliveryRecoveryStats()
        async with self._clear_lifecycle.operation() as admission:
            try:
                await self._recover_startup(stats, admission)
            except ChatMemoryProjectionClearBoundaryCrossed:
                pass
        return stats

    async def _recover_startup(
        self,
        stats: UserTurnDeliveryRecoveryStats,
        admission: ChatMemoryProjectionAdmission,
    ) -> None:
        after: ChatUserTurnDeliveryRecord | None = None
        while True:
            await self._clear_lifecycle.ensure_current(admission)
            page = await self._chat_read_service.alist_recoverable_user_turn_deliveries(
                limit=self._page_size,
                after=after,
            )
            await self._clear_lifecycle.ensure_current(admission)
            if not page:
                return
            for record in page:
                await self._clear_lifecycle.ensure_current(admission)
                stats.found += 1
                if await self._mark_terminal_surface(record, admission):
                    stats.terminal += 1
                    await self._recover_projection(record, admission, stats)
                    continue

                try:
                    parse_user_turn_runtime_envelope(record)
                except InvalidUserTurnDeliveryEnvelopeError as exc:
                    await self._quarantine_invalid_delivery(
                        record,
                        error=exc,
                        admission=admission,
                    )
                    stats.quarantined += 1
                    continue
                await self._clear_lifecycle.ensure_current(admission)
                prepared = await self._chat_store.prepare_user_turn_delivery_attempt(
                    turn_id=record.turn_id,
                    expected_attempt_no=record.delivery_attempt_no,
                    updated_at_ms=int(time.time() * 1000),
                )
                await self._clear_lifecycle.ensure_current(admission)
                if prepared is None:
                    current = await self._chat_store.get_user_turn_delivery(
                        turn_id=record.turn_id,
                    )
                    await self._clear_lifecycle.ensure_current(admission)
                    if current is None or current.delivery_state == CHAT_DELIVERY_STATE_TERMINAL:
                        continue
                    if current.delivery_state != CHAT_DELIVERY_STATE_READY:
                        continue
                    prepared = current
                stats.prepared += 1
                try:
                    prepared = await self._recover_projection(prepared, admission, stats)
                    if prepared is None:
                        continue
                    await self._clear_lifecycle.ensure_current(admission)
                    await self._delivery_scheduler.schedule_record(prepared)
                    await self._clear_lifecycle.ensure_current(admission)
                    stats.scheduled += 1
                except ChatMemoryProjectionClearBoundaryCrossed:
                    raise
                except InvalidUserTurnDeliveryEnvelopeError:
                    raise
                except Exception:
                    stats.failed += 1
                    logger.exception(
                        "Failed to recover accepted user turn",
                        turn_id=record.turn_id,
                        delivery_attempt_no=record.delivery_attempt_no,
                    )
            after = page[-1]

    async def retry_ready(self) -> UserTurnDeliveryRecoveryStats:
        """Retry ready attempts left by transient projection or queue failures."""

        stats = UserTurnDeliveryRecoveryStats()
        async with self._clear_lifecycle.operation() as admission:
            try:
                await self._retry_ready(stats, admission)
            except ChatMemoryProjectionClearBoundaryCrossed:
                pass
        return stats

    async def _retry_ready(
        self,
        stats: UserTurnDeliveryRecoveryStats,
        admission: ChatMemoryProjectionAdmission,
    ) -> None:
        after: ChatUserTurnDeliveryRecord | None = None
        while True:
            await self._clear_lifecycle.ensure_current(admission)
            page = await self._chat_read_service.alist_recoverable_user_turn_deliveries(
                limit=self._page_size,
                after=after,
            )
            await self._clear_lifecycle.ensure_current(admission)
            if not page:
                return
            for record in page:
                try:
                    await self._clear_lifecycle.ensure_current(admission)
                    if await self._mark_terminal_surface(record, admission):
                        stats.found += 1
                        stats.terminal += 1
                        await self._recover_projection(record, admission, stats)
                        continue
                    if record.delivery_state != CHAT_DELIVERY_STATE_READY:
                        if not record.projection_completed:
                            stats.found += 1
                            await self._recover_projection(record, admission, stats)
                        continue
                    stats.found += 1
                    try:
                        parse_user_turn_runtime_envelope(record)
                    except InvalidUserTurnDeliveryEnvelopeError as exc:
                        await self._quarantine_invalid_delivery(
                            record,
                            error=exc,
                            admission=admission,
                        )
                        stats.quarantined += 1
                        continue
                    projected_record = await self._recover_projection(record, admission, stats)
                    if projected_record is None:
                        continue
                    await self._clear_lifecycle.ensure_current(admission)
                    await self._delivery_scheduler.schedule_record(projected_record)
                    await self._clear_lifecycle.ensure_current(admission)
                    stats.scheduled += 1
                except ChatMemoryProjectionClearBoundaryCrossed:
                    raise
                except Exception:
                    stats.failed += 1
                    logger.exception(
                        "Failed to retry ready user turn",
                        turn_id=record.turn_id,
                        delivery_attempt_no=record.delivery_attempt_no,
                    )
            after = page[-1]

    async def _quarantine_invalid_delivery(
        self,
        record: ChatUserTurnDeliveryRecord,
        *,
        error: InvalidUserTurnDeliveryEnvelopeError,
        admission: ChatMemoryProjectionAdmission,
    ) -> None:
        """Close one corrupt replay record without blocking unrelated chat."""

        now_ms = int(time.time() * 1000)
        await self._clear_lifecycle.ensure_current(admission)
        changed = await self._chat_store.quarantine_invalid_user_turn_delivery(
            turn_id=record.turn_id,
            expected_attempt_no=record.delivery_attempt_no,
            user_message=t("chat.delivery.recovery_failed"),
            updated_at_ms=now_ms,
        )
        await self._clear_lifecycle.ensure_current(admission)
        if not changed:
            current = await self._chat_store.get_user_turn_delivery(
                turn_id=record.turn_id,
            )
            await self._clear_lifecycle.ensure_current(admission)
            if current is None or current.delivery_state != CHAT_DELIVERY_STATE_TERMINAL:
                raise RuntimeError("Invalid user-turn delivery could not be quarantined")
        logger.error(
            "Quarantined invalid user-turn delivery envelope",
            turn_id=record.turn_id,
            delivery_attempt_no=record.delivery_attempt_no,
            error=str(error),
        )

    async def _recover_projection(
        self,
        record: ChatUserTurnDeliveryRecord,
        admission: ChatMemoryProjectionAdmission,
        stats: UserTurnDeliveryRecoveryStats,
    ) -> ChatUserTurnDeliveryRecord | None:
        """Retry memory independently of already accepted chat execution."""
        if record.projection_completed:
            return record
        try:
            current = await self._ensure_projection(record, admission)
            stats.projected += 1
            return current
        except ChatMemoryProjectionClearBoundaryCrossed:
            raise
        except InvalidUserTurnDeliveryEnvelopeError as exc:
            await self._quarantine_invalid_delivery(record, error=exc, admission=admission)
            stats.quarantined += 1
            return None
        except Exception:
            stats.failed += 1
            logger.exception("User memory projection retained for retry", turn_id=record.turn_id)
            envelope = parse_user_turn_runtime_envelope(record)
            if envelope.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND:
                return None
            return record

    async def _ensure_projection(
        self,
        record: ChatUserTurnDeliveryRecord,
        admission: ChatMemoryProjectionAdmission,
    ) -> ChatUserTurnDeliveryRecord:
        await self._clear_lifecycle.ensure_current(admission)
        if record.projection_completed:
            return record
        envelope = parse_user_turn_runtime_envelope(record)
        projection = UserTurnProjection(envelope, record.message_id, record.created_at_ms)
        # The subscriber may have committed after the ingress receipt probe.
        if projection.required and not await projection.confirmed():
            await self._clear_lifecycle.ensure_current(admission)
            await projection.publish(self._chat_projector)
            await self._clear_lifecycle.ensure_current(admission)
            guided = envelope.interaction_kind == FIRST_CONTEXT_STORY_INTERACTION_KIND
            if not await projection.confirmed(timeout_seconds=1.0 if guided else 0.0):
                raise RuntimeError("Chat memory projection was not durably confirmed")
        await self._clear_lifecycle.ensure_current(admission)
        await self._chat_store.mark_user_turn_projection_completed(
            turn_id=record.turn_id,
            updated_at_ms=int(time.time() * 1000),
        )
        await self._clear_lifecycle.ensure_current(admission)
        current = await self._chat_store.get_user_turn_delivery(
            turn_id=record.turn_id,
        )
        await self._clear_lifecycle.ensure_current(admission)
        if current is None:
            raise RuntimeError("Projected user turn lost its delivery state")
        return current

    async def _mark_terminal_surface(
        self,
        record: ChatUserTurnDeliveryRecord,
        admission: ChatMemoryProjectionAdmission,
    ) -> bool:
        await self._clear_lifecycle.ensure_current(admission)
        changed = await self._chat_store.reconcile_user_turn_terminal_surface(
            turn_id=record.turn_id,
            expected_attempt_no=record.delivery_attempt_no,
            updated_at_ms=int(time.time() * 1000),
        )
        await self._clear_lifecycle.ensure_current(admission)
        if changed:
            return True
        current = await self._chat_store.get_user_turn_delivery(
            turn_id=record.turn_id,
        )
        await self._clear_lifecycle.ensure_current(admission)
        return current is not None and current.delivery_state == CHAT_DELIVERY_STATE_TERMINAL


__all__ = ["ChatUserTurnDeliveryRecoveryService"]
