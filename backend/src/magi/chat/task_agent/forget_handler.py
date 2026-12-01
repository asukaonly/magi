"""Withdraw a named personal memory on a verified user command."""

from __future__ import annotations

from magi.agent.task_agents.common import (
    ExecutionMode,
    ExecutionRequest,
    ExecutionResult,
    UserMessagePayload,
)
from magi.chat.memory_withdrawal import withdraw_chat_memory
from magi.chat.ports import ChatRepository
from magi.core.logger import get_logger
from magi.events.explicit_memory import explicit_forget_topic
from magi.i18n import t
from magi.memory.unified_store import UnifiedMemoryStore

from .remember_handler import committed_memory_command

logger = get_logger(__name__)


class ForgetHandler:
    mode = ExecutionMode.FORGET

    def __init__(self, chat: ChatRepository | None, memory: UnifiedMemoryStore | None) -> None:
        self._chat = chat
        self._memory = memory

    def supports(self, mode: ExecutionMode) -> bool:
        return mode == self.mode

    async def build_request(self, request: ExecutionRequest) -> ExecutionRequest:
        return request

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        ctx = request.context
        payload = ctx.latest_payload
        result = ExecutionResult(
            mode=self.mode,
            root_user_message=ctx.latest_user_message,
            turn_id=getattr(payload, "turn_id", None),
            response_text=t("chat.forget.unconfirmed"),
        )
        if (
            self._memory is None
            or self._chat is None
            or not isinstance(payload, UserMessagePayload)
            or not payload.turn_id
            or not ctx.user_id
            or not ctx.session_id
            or (payload.user_id, payload.session_id) != (ctx.user_id, ctx.session_id)
            or payload.content != ctx.latest_user_message
            or any(
                (
                    payload.attachments,
                    payload.skill_invocation,
                    payload.interaction_kind,
                    payload.recall_feedback,
                )
            )
        ):
            return result
        topic = explicit_forget_topic(payload.content)
        if topic is None:
            return result
        try:
            message = await committed_memory_command(
                self._chat,
                user_id=ctx.user_id,
                session_id=ctx.session_id,
                turn_id=payload.turn_id,
                text=payload.content,
            )
            if message is None:
                return result
            outcome = await withdraw_chat_memory(
                self._memory,
                user_id=ctx.user_id,
                topic=topic,
                before=message.created_at_ms / 1000.0,
            )
        except Exception:
            logger.warning(
                "Chat memory withdrawal could not be verified",
                turn_id=payload.turn_id,
                exc_info=True,
            )
            return result
        if outcome.status == "withdrawn" and outcome.event_ids:
            result.response_text = t("chat.forget.withdrawn", count=len(outcome.event_ids))
        elif outcome.status in {"not_found", "ambiguous"}:
            result.response_text = t(f"chat.forget.{outcome.status}")
        return result
