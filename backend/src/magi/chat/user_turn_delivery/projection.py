"""Project and confirm the same accepted user message on every delivery path."""

from __future__ import annotations

from dataclasses import dataclass

from ...agent.task_agents.common import UserMessagePayload
from ...events.recall_feedback import RECALL_FEEDBACK_INTERACTION_KIND, RecallFeedbackRequest
from ..first_context_projection import extract_chat_projection_metadata, wait_for_chat_memory_projection
from ..memory_commands import standalone_owner_message
from .contracts import UserMessageProjectorPort
from .envelope import UserTurnRuntimeEnvelope


@dataclass(frozen=True, slots=True)
class UserTurnProjection:
    envelope: UserTurnRuntimeEnvelope
    message_id: str
    created_at_ms: int

    @property
    def required(self) -> bool:
        return bool(self.envelope.message.strip()) and self.envelope.metadata.get("quarantined") is not True

    @property
    def standalone_text(self) -> bool:
        envelope = self.envelope
        if envelope.attachments or envelope.interaction_kind:
            return False
        payload = UserMessagePayload.from_dict({
            "source": envelope.source, "session_id": envelope.session_id, "turn_id": envelope.turn_id,
            "content": envelope.message, "metadata": envelope.metadata,
            "reply_to_message_id": envelope.reply_to_message_id,
        }, fallback_user_id=envelope.user_id)
        return standalone_owner_message(payload) and payload.record_selection is None

    async def confirmed(self, *, timeout_seconds: float | None = 0.0) -> bool:
        return await wait_for_chat_memory_projection(
            message_id=self.message_id,
            user_id=self.envelope.user_id,
            session_id=self.envelope.session_id,
            turn_id=self.envelope.turn_id,
            accepted_at=self.created_at_ms / 1000.0,
            timeout_seconds=timeout_seconds,
        )

    async def publish(self, projector: UserMessageProjectorPort) -> None:
        envelope = self.envelope
        feedback = RecallFeedbackRequest.from_value(envelope.metadata.get("recall_feedback"))
        await projector.project_user_message(
            message_id=self.message_id,
            user_id=envelope.user_id,
            session_id=envelope.session_id,
            turn_id=envelope.turn_id,
            content=envelope.message,
            created_at_ms=self.created_at_ms,
            interaction_kind=(
                RECALL_FEEDBACK_INTERACTION_KIND if feedback is not None else envelope.interaction_kind
            ),
            standalone_text=self.standalone_text,
            metadata=extract_chat_projection_metadata(envelope.metadata),
        )
