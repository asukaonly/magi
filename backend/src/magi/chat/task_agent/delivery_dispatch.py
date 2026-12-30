"""Delivery dispatch port consumed by the chat task-agent layer."""

from __future__ import annotations

from typing import Protocol

from magi.delivery.contracts import DeliveryFanoutResult
from magi.delivery.routing import DeliveryContext, DeliveryPlan
from magi_plugin_sdk.delivery import DeliveryChunk, DeliveryContent
from magi_plugin_sdk.endpoints import EndpointRef
from magi_plugin_sdk.storage_models.chat_input import ChatRunClaim


class ChatPreviewPort(Protocol):
    """Publish an already projected event to the active chat."""

    async def dispatch_stream_chunk(self, *, session_id: str, user_id: str, chunk: DeliveryChunk) -> None: ...


class ChatReplyPort(Protocol):
    """Plan before commit, notify native chat and observe outbound status afterwards."""

    async def resolve_delivery_plan(self, context: DeliveryContext) -> DeliveryPlan: ...

    async def deliver_final_response(
        self,
        *,
        claim: ChatRunClaim,
        content: DeliveryContent,
        exclude_chat_sse: bool = False,
    ) -> DeliveryFanoutResult:
        """Notify the native channel and read external delivery state from the outbox."""


class ChatDeliveryDispatchPort(ChatPreviewPort, ChatReplyPort, Protocol):
    """Delivery and recipient verification for the chat owner."""

    async def private_target_bindings(
        self, plan: DeliveryPlan, *, origin: EndpointRef | None,
    ) -> tuple[str, ...] | None: ...

    async def retract_run_deliveries(
        self,
        *,
        session_id: str,
        run_id: str,
    ) -> None:
        """Retract messages delivered for one chat run."""


__all__ = ["ChatDeliveryDispatchPort", "ChatPreviewPort", "ChatReplyPort"]
