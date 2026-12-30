"""Project and confirm the same accepted user message on every delivery path."""

from __future__ import annotations

from dataclasses import dataclass

from ...events.recall_feedback import RECALL_FEEDBACK_INTERACTION_KIND, RecallFeedbackRequest
from ..first_context_projection import extract_chat_projection_metadata, wait_for_chat_memory_projection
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
            standalone_text=not (envelope.attachments or envelope.metadata.get("skill_invocation")),
            metadata=extract_chat_projection_metadata(envelope.metadata),
        )
