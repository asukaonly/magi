"""Chat-owned transcript writes for external API surfaces."""

from __future__ import annotations

import json
import time
import uuid

from magi_plugin_sdk.delivery import DeliveryContent

from ..core.logger import get_logger
from magi.chat.provider import get_chat_message_notifier
from ..runtime_trace.notification_payloads import (
    AGENT_RESPONSE,
    agent_response_payload,
    build_notification_record,
)
from ..runtime_trace.provider import resolve_runtime_trace_store
from .contracts import ChatMessageRecord
from .provider import get_chat_store
from .session_mutations import chat_session_mutation

logger = get_logger(__name__)


class ChatSurfaceWriteService:
    """Owns chat transcript writes initiated by external API surfaces."""

    @staticmethod
    def allocate_message_id() -> str:
        """Reserve a stable identifier before linking a durable task."""
        return f"msg_{uuid.uuid4().hex[:16]}"

    async def create_background_task_pending_message(
        self,
        *,
        message_id: str,
        task_id: str,
        user_id: str,
        session_id: str,
        title: str,
        trigger_type: str,
        skill_name: str,
        invocation_text: str,
    ) -> None:
        chat_store = get_chat_store()
        payload = {
            "background_task_id": task_id,
            "background_task_status": "pending",
            "background_task_title": title,
            "trigger_type": trigger_type,
            "skill_name": skill_name,
            "invocation_text": invocation_text,
        }
        record = ChatMessageRecord(
            message_id=message_id,
            session_id=session_id,
            turn_id=None,
            user_id=user_id,
            role="system",
            message_kind="background_task_pending",
            content_text=f"[Background task] {title}\n(running…)",
            payload_json=json.dumps(payload, ensure_ascii=False),
            is_final=False,
            is_visible=True,
            created_at_ms=int(time.time() * 1000),
            sequence_no=await chat_store.next_sequence_no(session_id=session_id),
            replaces_message_id=None,
            replaced_by_message_id=None,
        )
        await chat_store.append_message(record)
        await chat_store.bump_history_version(session_id)
        await self._broadcast_upsert(user_id=user_id, session_id=session_id, message_id=message_id)

    async def persist_bootstrap_assistant_message(
        self,
        *,
        session_id: str,
        user_id: str,
        turn_id: str,
        content: str,
    ) -> str | None:
        """Commit an opening only if the user has not started the conversation."""
        async with chat_session_mutation(session_id):
            message = await get_chat_store().commit_bootstrap_opening(
                session_id=session_id, user_id=user_id, turn_id=turn_id,
                message_id=self.allocate_message_id(), content=content, created_at_ms=int(time.time() * 1000),
            )
            if message is None:
                return None
            await self._broadcast_upsert(
                user_id=user_id, session_id=session_id, message_id=message.message_id,
            )
            await self._emit_bootstrap_notification(
                user_id=user_id, session_id=session_id, turn_id=turn_id, message_id=message.message_id,
                content=content, created_at_ms=message.created_at_ms,
            )
            return message.message_id

    async def set_message_label(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
        label: dict[str, object],
    ) -> bool:
        message = await get_chat_store().update_message_label(
            session_id=session_id,
            message_id=message_id,
            label=label,
        )
        if message is None:
            return False
        await self._broadcast_upsert(user_id=user_id, session_id=session_id, message_id=message_id)
        return True

    async def hide_message(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> bool:
        chat_store = get_chat_store()
        message = await chat_store.hide_message(
            session_id=session_id,
            message_id=message_id,
        )
        if message is None:
            existing = await chat_store.get_message(message_id)
            if (
                existing is None
                or existing.session_id != session_id
                or existing.user_id != user_id
                or existing.is_visible
            ):
                return False
        await get_chat_message_notifier().broadcast_chat_message_hidden(
            user_id=user_id,
            session_id=session_id,
            message_id=message_id,
        )
        return True

    async def _broadcast_upsert(self, *, user_id: str, session_id: str, message_id: str) -> None:
        await get_chat_message_notifier().broadcast_chat_message_upsert(
            user_id=user_id,
            session_id=session_id,
            message_id=message_id,
        )

    async def _emit_bootstrap_notification(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        message_id: str,
        content: str,
        created_at_ms: int,
    ) -> None:
        try:
            trace_store = resolve_runtime_trace_store()
            await trace_store.append_notification(
                build_notification_record(
                    channel=AGENT_RESPONSE,
                    user_id=user_id,
                    session_id=session_id,
                    turn_id=turn_id,
                    payload=agent_response_payload(
                        user_id=user_id, session_id=session_id, reply=DeliveryContent(
                            text=content, turn_id=turn_id, message_id=message_id, message_kind="assistant_final",
                        ),
                    ),
                    created_at_ms=created_at_ms,
                )
            )
        except Exception as exc:
            logger.warning("Failed to emit bootstrap notification: %s", exc)


__all__ = ["ChatSurfaceWriteService"]
