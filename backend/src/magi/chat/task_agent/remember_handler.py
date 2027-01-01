"""Issue chat memory receipts only for the caller's durable, recallable original."""

from __future__ import annotations

from magi.agent.task_agents.common import ExecutionMode, ExecutionRequest, ExecutionResult
from magi.chat.memory_commands import committed_memory_command
from magi.chat.ports import ChatRepository
from magi.core.logger import get_logger
from magi.events.events import EventTypes
from magi.events.explicit_memory import explicit_memory_request
from magi.i18n import t
from magi.memory.hybrid_retrieval.models import RetrievalQuery
from magi.memory.privacy_filter import is_active_chat_llm_local, should_exclude_event_from_llm
from magi.memory.recall_events import read_recall_event
from magi.memory.unified_store import UnifiedMemoryStore

logger = get_logger(__name__)


class RememberHandler:
    mode = ExecutionMode.REMEMBER

    def __init__(self, chat: ChatRepository | None, memory: UnifiedMemoryStore | None) -> None:
        self._chat = chat
        self._memory = memory

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        ctx = request.context
        turn_id = getattr(ctx.latest_payload, "turn_id", None)
        command = explicit_memory_request(ctx.latest_user_message)
        result = ExecutionResult(
            mode=self.mode, root_user_message=ctx.latest_user_message, turn_id=turn_id
        )
        if command is None or not command.statement:
            result.response_text = t("chat.remember.clarify")
            return result
        try:
            receipt = await self._confirm_source(request)
        except Exception:
            logger.warning(
                "Explicit chat memory could not be verified", turn_id=turn_id, exc_info=True
            )
            receipt = None
        if receipt is None:
            result.response_text = t("chat.remember.unconfirmed")
            return result
        event_id, local_only = receipt
        result.response_text = t(
            "chat.remember.local_only" if local_only else "chat.remember.saved"
        )
        result.message_payload["recalled_memories"] = [
            {
                "kind": "event",
                "source_layer": "L1",
                "statement": t("chat.remember.source"),
                "source": "chat",
                "record_ref": {"kind": "event", "id": event_id},
                "evidence_event_ids": [event_id],
            }
        ]
        return result

    async def _confirm_source(self, request: ExecutionRequest) -> tuple[str, bool] | None:
        if self._memory is None or self._memory.l1 is None:
            return None
        message = await committed_memory_command(self._chat, request)
        if message is None:
            return None
        event_id = await self._memory.l1.find_event_id_by_idempotency(
            source="chat",
            event_type=EventTypes.USER_MESSAGE,
            idempotency_key=message.message_id,
        )
        if event_id is None:
            return None
        evidence = await read_recall_event(
            self._memory,
            RetrievalQuery(
                query="",
                read_event_id=event_id,
                user_id=message.user_id,
                session_id=message.session_id,
                query_mode="exact_fact",
                source_filters=["chat"],
                is_local_llm=True,
            ),
        )
        for item in evidence.l1_events:
            if (
                item.get("event_id") == event_id
                and item.get("turn_id") == message.turn_id
                and item.get("content") == (message.content_text or "").strip()
                and item.get("source_item_id") == message.message_id
                and (item.get("metadata_json") or {}).get("explicit_memory") is True
            ):
                local_only = should_exclude_event_from_llm(
                    item, is_local_provider=is_active_chat_llm_local()
                )
                return event_id, local_only
        return None
