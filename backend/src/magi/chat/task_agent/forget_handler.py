"""Withdraw a named personal memory on a verified user command."""

from __future__ import annotations

from magi.agent.task_agents.common import (
    ExecutionMode,
    ExecutionRequest,
    ExecutionResult,
)
from magi.chat.memory_commands import committed_memory_command
from magi.chat.memory_withdrawal import withdraw_chat_memory
from magi.chat.ports import ChatRepository
from magi.core.logger import get_logger
from magi.events.explicit_memory import explicit_forget_topic
from magi.i18n import t
from magi.memory.unified_store import UnifiedMemoryStore

logger = get_logger(__name__)


class ForgetHandler:
    mode = ExecutionMode.FORGET

    def __init__(self, chat: ChatRepository | None, memory: UnifiedMemoryStore | None) -> None:
        self._chat = chat
        self._memory = memory

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        ctx = request.context
        payload = ctx.latest_payload
        result = ExecutionResult(
            mode=self.mode,
            root_user_message=ctx.latest_user_message,
            turn_id=getattr(payload, "turn_id", None),
            response_text=t("chat.forget.unconfirmed"),
        )
        topic = explicit_forget_topic(ctx.latest_user_message)
        if self._memory is None or topic is None:
            return result
        try:
            message = await committed_memory_command(self._chat, request)
            if message is None:
                return result
            outcome = await withdraw_chat_memory(
                self._memory,
                user_id=message.user_id,
                topic=topic,
                before=message.created_at_ms / 1000.0,
            )
        except Exception:
            logger.warning(
                "Chat memory withdrawal could not be verified",
                turn_id=result.turn_id,
                exc_info=True,
            )
            return result
        if outcome.status == "withdrawn" and outcome.event_ids:
            result.response_text = t("chat.forget.withdrawn", count=len(outcome.event_ids))
        elif outcome.status in {"not_found", "ambiguous"}:
            result.response_text = t(f"chat.forget.{outcome.status}")
        return result
