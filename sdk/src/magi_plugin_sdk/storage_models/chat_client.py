"""Shared chat persistence contracts and value codecs."""

from typing import Literal
from pydantic import BaseModel, ConfigDict


class ClientModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


TurnState = Literal[
    "queued", "running", "cancelling", "detaching", "completed", "failed", "cancelled",
    "blocked", "partial", "uncertain", "interrupted", "merged", "discarded", "superseded",
]


class TurnSnapshot(ClientModel):
    session_id: str
    turn_id: str
    acceptance: Literal["accepted", "absent", "retired"]
    state: TurnState | None
    terminal: bool
    response_complete: bool
    presentation_ends_at_ms: int | None
    can_resubmit: bool
    revision: str


# Public previews exclude internal model events and tool arguments.
class ProductTextPreview(ClientModel):
    model_config = ConfigDict(frozen=True, strict=True)

    kind: Literal["text_delta", "text_flush", "text_reset", "status_update", "error", "done"]
    text: str | None = None
    error_kind: str | None = None
    error_message: str | None = None
    step_label: str | None = None
