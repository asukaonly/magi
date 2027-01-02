"""Surface executors: desktop transcript (B keeps chat-store write) and
external channel (DeliveryRouter)."""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from magi_plugin_sdk.channels import ChannelTarget
from magi_plugin_sdk.delivery import DeliveryContent, DeliveryReceipt

from ..chat.errors import ChatMessageConflictError
from ..chat.task_agent.postprocess.background import persist_completion_message
from magi_plugin_sdk.deadline import Deadline
from ..core.delivery_policy import SEND_TIMEOUT_SECONDS
from ..core.logger import get_logger
from ..delivery.contracts import DeliveryFanoutResult
from .contracts import (
    OutreachIntent,
    OutreachIntentConflictError,
    OutreachKind,
)
from .identity import intent_fingerprint, stable_desktop_message_id

logger = get_logger(__name__)


class ExternalChannelDeliveryError(RuntimeError):
    """Raised when one outreach target does not confirm delivery."""

    def __init__(
        self,
        *,
        target: ChannelTarget,
        result: DeliveryFanoutResult,
    ) -> None:
        self.target = target
        self.result = result
        self.delivery_attempted = (
            bool(result.receipts)
            or not result.failures
            or any(failure.delivery_attempted for failure in result.failures)
        )
        failure_details = "; ".join(str(failure.error) for failure in result.failures)
        detail = failure_details or (
            "Expected one matching external delivery receipt"
        )
        super().__init__(
            f"Outreach delivery failed for channel {target.channel_type!r}: {detail}"
        )


def _role_and_kind(kind: OutreachKind) -> tuple[str, str]:
    if kind in {OutreachKind.TASK_COMPLETED, OutreachKind.PERSONAL_TASK_REMINDER}:
        return "assistant", "assistant_final"
    return "system", "background_task_completion"


class DesktopTranscriptExecutor:
    """Writes the personified body into the originating session transcript,
    reusing the exact existing persistence semantics (approach B). Swapping
    this for a chat_sse ChannelTarget is the future approach-A migration."""

    def __init__(
        self,
        *,
        chat_store: Any,
        notify_upsert: Callable[..., Awaitable[None]] | None = None,
    ) -> None:
        self._chat_store = chat_store
        self._notify_upsert = notify_upsert

    async def write(self, intent: OutreachIntent, body: str):
        role, message_kind = _role_and_kind(intent.kind)
        try:
            result = await persist_completion_message(
                self._chat_store,
                session_id=intent.origin_session_id or "",
                user_id=intent.user_id,
                role=role,
                message_kind=message_kind,
                body=body,
                payload=intent.payload,
                turn_id=intent.origin_turn_id,
                pending_message_id=intent.pending_message_id,
                created_at_ms=intent.completed_at_ms,
                message_id=stable_desktop_message_id(intent.correlation_id),
                correlation_id=intent.correlation_id,
                identity_fingerprint=intent_fingerprint(intent),
            )
        except ChatMessageConflictError as exc:
            raise OutreachIntentConflictError(
                "Outreach correlation ID was reused with different desktop content"
            ) from exc
        if result.created and result.record is not None and self._notify_upsert is not None:
            await self._notify_upsert(
                user_id=result.record.user_id,
                session_id=result.record.session_id,
                message_id=result.record.message_id,
            )
        return result


class ExternalChannelExecutor:
    def __init__(
        self,
        *,
        delivery_router: Any,
        receipts_store: Any | None,
    ) -> None:
        self._router = delivery_router
        self._receipts_store = receipts_store

    async def push(self, intent: OutreachIntent, body: str, *, target: ChannelTarget) -> list[DeliveryReceipt]:
        delivery_id = f"outreach:{intent_fingerprint(intent)}"
        content = DeliveryContent(text=body, delivery_id=delivery_id)
        result = await Deadline.after(SEND_TIMEOUT_SECONDS, source="outreach_delivery").run(
            lambda: self._router.fanout_deliver(content=content, targets=[target]),
        )
        receipt = result.receipts[0] if len(result.receipts) == 1 else None
        if (
            result.failures or result.pending or not isinstance(receipt, DeliveryReceipt)
            or not receipt.confirms(
                channel_id=target.channel_type, delivery_id=delivery_id, session_id=intent.origin_session_id or "",
            )
            or not isinstance(receipt.external_message_id, str) or not receipt.external_message_id.strip()
        ):
            raise ExternalChannelDeliveryError(target=target, result=result)
        receipts = [receipt]
        if self._receipts_store is not None:
            try:
                await self._receipts_store.save_receipts(
                    session_id=intent.origin_session_id or "",
                    run_id=f"outreach:{intent.correlation_id}",
                    revision=0,
                    receipts=receipts,
                )
            except Exception:
                logger.warning("outreach: save_receipts failed", exc_info=True)
        return receipts


__all__ = [
    "DesktopTranscriptExecutor",
    "ExternalChannelDeliveryError",
    "ExternalChannelExecutor",
]
