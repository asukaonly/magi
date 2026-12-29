"""Runtime queue scheduling for durable chat user-turn attempts."""

from __future__ import annotations

import asyncio
import time

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt

from ...events.contracts import UserMessageCommand
from ...events.runtime_queue import UserMessageScheduleOutcome
from ..contracts import (
    CHAT_DELIVERY_STATE_ADMITTED,
    CHAT_DELIVERY_STATE_QUEUED,
    CHAT_DELIVERY_STATE_READY,
    CHAT_DELIVERY_STATE_TERMINAL,
    ChatUserTurnDeliveryRecord,
)
from .contracts import (
    RuntimeUserMessageQueuePort,
    UserTurnDeliveryLedgerPort,
    UserTurnDeliveryScheduleFailure,
    UserTurnDeliveryScheduleResult,
)
from .envelope import UserTurnRuntimeEnvelope, parse_user_turn_runtime_envelope


class StaleUserTurnDeliveryError(RuntimeError):
    """Raised when the runtime queue is newer than the chat delivery ledger."""


class ChatUserTurnDeliveryScheduler:
    """Attach durable chat delivery attempts to the runtime command queue."""

    def __init__(
        self,
        *,
        chat_store: UserTurnDeliveryLedgerPort,
        runtime_command_queue: RuntimeUserMessageQueuePort,
    ) -> None:
        self._chat_store = chat_store
        self._runtime_command_queue = runtime_command_queue

    async def schedule_record(
        self,
        record: ChatUserTurnDeliveryRecord,
    ) -> UserTurnDeliveryScheduleResult:
        """Schedule one ready attempt, preserving faster admission progress."""

        if record.delivery_state == CHAT_DELIVERY_STATE_TERMINAL:
            return UserTurnDeliveryScheduleResult(
                command_id=record.current_command_id,
                delivery_state=CHAT_DELIVERY_STATE_TERMINAL,
            )
        if record.delivery_state in {
            CHAT_DELIVERY_STATE_QUEUED,
            CHAT_DELIVERY_STATE_ADMITTED,
        }:
            if record.current_command_id is None:
                raise RuntimeError("Scheduled user-turn delivery has no runtime command ID")
            return UserTurnDeliveryScheduleResult(
                command_id=record.current_command_id,
                delivery_state=record.delivery_state,
            )
        if record.delivery_state != CHAT_DELIVERY_STATE_READY:
            raise RuntimeError(f"Unsupported user-turn delivery state: {record.delivery_state}")

        attempt = await self.schedule_command(
            parse_user_turn_runtime_envelope(record), message_id=record.message_id,
            created_at_ms=record.created_at_ms, delivery_attempt_no=record.delivery_attempt_no,
        )
        return await self.attach_command(attempt)

    async def schedule_command(
        self, envelope: UserTurnRuntimeEnvelope, *, message_id: str, created_at_ms: int,
        delivery_attempt_no: int,
    ) -> ChatInputAttempt:
        """Issue one immutable command for a validated input and delivery attempt."""
        result = await self._runtime_command_queue.schedule_user_message(
            UserMessageCommand(
                source=envelope.source, user_id=envelope.user_id, session_id=envelope.session_id,
                turn_id=envelope.turn_id, message=envelope.message, attachments=envelope.attachments,
                workspace_path=envelope.workspace_path, runtime_namespace=envelope.runtime_namespace,
                metadata=envelope.metadata, created_at=created_at_ms / 1000.0,
                correlation_id=f"user_message:{message_id}", delivery_attempt_no=delivery_attempt_no,
            )
        )
        if result.outcome is UserMessageScheduleOutcome.STALE or result.current_attempt_no != delivery_attempt_no:
            raise StaleUserTurnDeliveryError("The queue does not hold the requested chat delivery attempt")
        if result.command_id is None:
            raise ValueError("User-turn scheduling did not return a command ID")
        return ChatInputAttempt(envelope.turn_id, result.current_attempt_no, result.command_id)

    async def attach_command(self, attempt: ChatInputAttempt) -> UserTurnDeliveryScheduleResult:
        """Accept a faster admission or a lost acknowledgement only for the same command."""
        try:
            changed = await self._chat_store.mark_user_turn_delivery_queued(
                turn_id=attempt.turn_id, delivery_attempt_no=attempt.delivery_attempt_no,
                command_id=attempt.runtime_command_id, updated_at_ms=int(time.time() * 1000),
            )
        except Exception as exc:
            # The database might have committed before the caller lost its reply.
            return await self._confirm_command(attempt, cause=exc)
        if not changed:
            return await self._confirm_command(attempt)
        return UserTurnDeliveryScheduleResult(
            command_id=attempt.runtime_command_id, delivery_state=CHAT_DELIVERY_STATE_QUEUED,
        )

    async def _confirm_command(
        self, attempt: ChatInputAttempt, *, cause: Exception | None = None,
    ) -> UserTurnDeliveryScheduleResult:
        current = await self._chat_store.get_user_turn_delivery(turn_id=attempt.turn_id)
        if (
            current is not None and current.turn_id == attempt.turn_id
            and current.delivery_attempt_no == attempt.delivery_attempt_no
            and current.current_command_id == attempt.runtime_command_id
            and current.delivery_state in {
                CHAT_DELIVERY_STATE_QUEUED, CHAT_DELIVERY_STATE_ADMITTED, CHAT_DELIVERY_STATE_TERMINAL,
            }
        ):
            return UserTurnDeliveryScheduleResult(
                command_id=attempt.runtime_command_id, delivery_state=current.delivery_state,
            )
        raise RuntimeError("User-turn runtime command could not be attached to its delivery attempt") from cause

    async def schedule_records(
        self,
        records: list[ChatUserTurnDeliveryRecord],
    ) -> list[UserTurnDeliveryScheduleFailure]:
        """Schedule records in chat order and retain failures as ready work."""

        failures: list[UserTurnDeliveryScheduleFailure] = []
        for record in records:
            try:
                await self.schedule_record(record)
            except BaseException as exc:
                if isinstance(exc, asyncio.CancelledError):
                    raise
                failures.append(UserTurnDeliveryScheduleFailure(record=record, error=exc))
        return failures


__all__ = ["ChatUserTurnDeliveryScheduler", "StaleUserTurnDeliveryError"]
