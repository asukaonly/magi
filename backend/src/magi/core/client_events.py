"""Public event schemas; runtime notifications are projected before transport."""

from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, JsonValue, RootModel, StrictBool, field_validator, model_validator
from typing_extensions import Self
from magi_plugin_sdk.storage_models.chat_client import ProductTextPreview

from .chat_read_models import ChatDisplayMessage, ChatSessionSummary
from .client_models import ClientModel


class EventIdentity(ClientModel):
    contract_version: Literal[1]
    server_id: UUID
    epoch: UUID
    sequence: int = Field(ge=0, le=9_007_199_254_740_991)
    event_id: str = Field(min_length=1, max_length=100)


ProductIdentity = Annotated[str, Field(min_length=1, pattern=r"\S")]


class ProductMessageIdentity(ClientModel):
    user_id: ProductIdentity
    session_id: ProductIdentity
    message_id: ProductIdentity


class _ProductMessageChange(ProductMessageIdentity):
    session_summary: ChatSessionSummary | None = None

    @model_validator(mode="after")
    def check_session(self) -> Self:
        if self.session_summary is not None and self.session_summary.session_id != self.session_id:
            raise ValueError("A message change must describe its own session")
        return self


class ProductMessageUpsert(_ProductMessageChange):
    message: ChatDisplayMessage

    @model_validator(mode="after")
    def check_message(self) -> Self:
        if self.message.message_id != self.message_id:
            raise ValueError("A message change must describe its own message")
        return self


class ProductMessageHidden(_ProductMessageChange):
    """Invalidate the named message without attaching its former content."""


class ProductTurnIdentity(ClientModel):
    user_id: ProductIdentity
    session_id: ProductIdentity
    turn_id: ProductIdentity


class ProductTurnControl(ProductTurnIdentity):
    run_id: str | None = None
    state: ProductIdentity
    can_cancel: bool
    label: str | None = None
    timestamp: float


class ProductTurnPresentation(ProductTurnIdentity):
    ux_plan: dict[str, JsonValue]
    timestamp: float

    @model_validator(mode="after")
    def check_presentation(self) -> Self:
        mode = self.ux_plan.get("assistant_surface_mode")
        if mode == "none":
            return self
        emoji = self.ux_plan.get("reaction_emoji")
        if mode != "reaction_only" or not isinstance(emoji, str) or not emoji.strip():
            raise ValueError("A non-message presentation requires silence or a reaction")
        return self


class ProductResponsePreview(ProductTurnIdentity):
    event: ProductTextPreview
    is_final: StrictBool
    seq: int = Field(ge=0, strict=True)
    timestamp: float
    persona_id: str | None = None

    @model_validator(mode="after")
    def check_end(self) -> Self:
        if self.is_final != (self.event.kind == "done"):
            raise ValueError("Only a completed preview can end a stream")
        return self


class ProductResponseDisplay(ProductTurnIdentity):
    content: str
    is_final: Literal[True]
    timestamp: float
    message_id: ProductIdentity
    message_kind: Literal["assistant_final", "assistant_rhythm_segment"]
    persona_id: str | None = None
    message_payload: dict[str, JsonValue] | None = None
    attachments: list[dict[str, JsonValue]] = Field(default_factory=list)
    reply_to_message_id: str | None = None
    ux_plan: dict[str, JsonValue] | None = None
    trace_available: bool = False

    @field_validator("is_final", mode="before")
    @classmethod
    def check_final(cls, value: object) -> Literal[True]:
        if value is not True:
            raise ValueError("A response must be final")
        return True

    @model_validator(mode="after")
    def check_surface(self) -> Self:
        if self.ux_plan and self.ux_plan.get("assistant_surface_mode", "final_only") != "final_only":
            raise ValueError("A response cannot also be a non-message presentation")
        return self


class ProductContextUsage(ProductTurnIdentity):
    used_tokens: int
    window_size: int
    input_capacity: int
    threshold: float
    measurement: str | None = None
    model_provider: str | None = None
    model_id: str | None = None
    updated_at_ms: int | None = None
    timestamp: float


class ProductInteractionPointer(ClientModel):
    session_id: str
    user_id: str | None = None
    request_id: str | None = None
    run_id: str | None = None


class ProductResourceChange(ClientModel):
    resource: str


class ProductResyncRequired(ClientModel):
    reason: str


class ProductNotificationCount(ClientModel):
    unread_count: int = Field(ge=0)


class MessageUpsertEvent(EventIdentity):
    event_type: Literal["chat_message_upserted"]
    data: ProductMessageUpsert


class MessageHiddenEvent(EventIdentity):
    event_type: Literal["chat_message_hidden"]
    data: ProductMessageHidden


class ChatMemoryProjectedEvent(EventIdentity):
    event_type: Literal["chat_memory_projected"]
    data: ProductMessageIdentity


class TurnControlEvent(EventIdentity):
    event_type: Literal["turn_execution_control"]
    data: ProductTurnControl


class TurnPresentationEvent(EventIdentity):
    event_type: Literal["turn_ux_plan"]
    data: ProductTurnPresentation


class ResponsePreviewEvent(EventIdentity):
    event_type: Literal["agent_response_chunk"]
    data: ProductResponsePreview


class ResponseDisplayEvent(EventIdentity):
    event_type: Literal["agent_response"]
    data: ProductResponseDisplay


class ContextUsageEvent(EventIdentity):
    event_type: Literal["context_usage"]
    data: ProductContextUsage


class InteractionEvent(EventIdentity):
    event_type: Literal["control.ask.requested", "control.ask.answered", "control.permission.requested", "control.permission.resolved", "control.plan.updated", "control.background.suspended", "control.background.resumed"]
    data: ProductInteractionPointer


class ResourceChangeEvent(EventIdentity):
    event_type: Literal["state.changed"]
    data: ProductResourceChange


class ResyncEvent(EventIdentity):
    event_type: Literal["resync_required"]
    data: ProductResyncRequired


class NotificationEvent(EventIdentity):
    event_type: Literal["user_notification_added"]
    data: ProductNotificationCount


class ProductEvent(RootModel[Annotated[
    MessageUpsertEvent | MessageHiddenEvent | TurnControlEvent | TurnPresentationEvent
    | ResponsePreviewEvent | ResponseDisplayEvent | ContextUsageEvent | InteractionEvent
    | ResourceChangeEvent | ResyncEvent | NotificationEvent | ChatMemoryProjectedEvent,
    Field(discriminator="event_type"),
]]):
    pass
