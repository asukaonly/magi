"""Relational persistence composition for the chat domain."""

from __future__ import annotations

from collections.abc import Callable

from magi_plugin_sdk.storage_models.chat import ChatAssistantMemoryOutboxRecord, ChatAssistantMemoryProjection

from .host import ChatStorageHost
from magi_chat_storage.relational import ChatDatabase, ChatRow
from magi_chat_storage.statements import ChatSql
from magi_chat_storage.ownership import ChatOwnershipPersistenceMixin
from magi_chat_storage.assistant_memory_outbox import AssistantMemoryOutbox
from magi_chat_storage.attachments import ChatAttachmentPersistenceMixin
from magi_chat_storage.context_summaries import ChatContextSummaryPersistenceMixin
from magi_chat_storage.delivery_failures import ChatDeliveryFailurePersistenceMixin
from magi_chat_storage.delivery_outcomes import ChatDeliveryOutcomePersistenceMixin
from magi_chat_storage.messages import ChatMessagePersistenceMixin
from magi_chat_storage.post_turn_outbox import ChatPostTurnOutboxMixin
from magi_chat_storage.outbound_delivery import ChatOutboundDeliveryMixin
from magi_chat_storage.model_context import ChatModelContextPersistenceMixin
from magi_chat_storage.sessions import ChatSessionPersistenceMixin
from magi_chat_storage.task_execution_budgets import ChatTaskExecutionBudgetPersistenceMixin
from magi_chat_storage.turns import ChatTurnPersistenceMixin
from magi_chat_storage.user_turn_delivery import ChatUserTurnDeliveryPersistenceMixin


class RelationalChatRepository(
    ChatOwnershipPersistenceMixin,
    ChatAttachmentPersistenceMixin,
    ChatContextSummaryPersistenceMixin,
    ChatDeliveryFailurePersistenceMixin,
    ChatDeliveryOutcomePersistenceMixin,
    ChatMessagePersistenceMixin,
    ChatPostTurnOutboxMixin,
    ChatOutboundDeliveryMixin,
    ChatModelContextPersistenceMixin,
    ChatSessionPersistenceMixin,
    ChatTaskExecutionBudgetPersistenceMixin,
    ChatTurnPersistenceMixin,
    ChatUserTurnDeliveryPersistenceMixin,
):
    """Compose chat persistence capabilities and own their lifecycle."""

    def __init__(self, *, database: ChatDatabase, host: ChatStorageHost) -> None:
        self.database = database
        self.host = host
        self._initialized = False
        self.assistant_memory_outbox = AssistantMemoryOutbox(database, self.initialize)

    async def initialize(self) -> None:
        """Open storage owned by the composition root."""
        if not self._initialized:
            await self.database.initialize()
            self._initialized = True

    async def shutdown(self) -> None:
        """Reset the repository without closing a shared database owner."""
        self._initialized = False

    def set_assistant_memory_outbox_waker(
        self,
        waker: Callable[[], None] | None,
    ) -> None:
        """Bind the optional process-local wake hint for durable outbox work."""

        self.assistant_memory_outbox.set_waker(waker)

    async def claim_assistant_memory_projections(
        self, *, limit: int = 10, lease_seconds: float = 60.0, now_ms: int | None = None,
    ) -> list[ChatAssistantMemoryOutboxRecord]:
        return await self.assistant_memory_outbox.claim(
            limit=limit, lease_seconds=lease_seconds, now_ms=now_ms,
        )

    async def complete_assistant_memory_projection(
        self, *, canonical_message_id: str, lease_token: str,
    ) -> bool:
        return await self.assistant_memory_outbox.complete(
            canonical_message_id=canonical_message_id, lease_token=lease_token,
        )

    async def retry_assistant_memory_projection(
        self, *, canonical_message_id: str, lease_token: str, retry_delay_ms: int,
        error: str, now_ms: int | None = None,
    ) -> bool:
        return await self.assistant_memory_outbox.retry(
            canonical_message_id=canonical_message_id, lease_token=lease_token, retry_delay_ms=retry_delay_ms,
            error=error, now_ms=now_ms,
        )

    async def cancel_assistant_memory_projection(self, *, canonical_message_id: str) -> bool:
        return await self.assistant_memory_outbox.cancel(canonical_message_id=canonical_message_id)

    async def cancel_assistant_memory_projections(
        self, *, canonical_message_ids: list[str] | tuple[str, ...] = (), session_id: str | None = None,
    ) -> int:
        return await self.assistant_memory_outbox.cancel_many(
            canonical_message_ids=canonical_message_ids, session_id=session_id,
        )

    async def count_assistant_memory_projections(self) -> int:
        return await self.assistant_memory_outbox.count()

    async def get_assistant_memory_projection(
        self, canonical_message_id: str,
    ) -> ChatAssistantMemoryProjection | None:
        return await self.assistant_memory_outbox.get(canonical_message_id)

    async def is_empty(self) -> bool:
        """Return whether the chat store has any durable rows."""
        await self.initialize()
        async with self.database.session() as db:
            for table in ("chat_sessions", "chat_turns", "chat_messages"):
                cur = await db.execute(f"SELECT COUNT(*) FROM {table}")
                row = await cur.fetchone()
                if row is not None and int(row[0] or 0) > 0:
                    return False
        return True

    async def _fetchone(
        self,
        sql: str | ChatSql,
        params: tuple[object, ...],
    ) -> ChatRow | None:
        await self.initialize()
        async with self.database.session() as db:
            cur = await db.execute(sql, params)
            return await cur.fetchone()
