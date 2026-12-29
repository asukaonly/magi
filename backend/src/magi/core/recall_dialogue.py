"""Host-owned dialogue anchors for resolving references during recall."""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True, slots=True)
class ConversationTurn:
    """A single turn from the chat history, used to anchor indexical references."""

    role: Literal["user", "assistant"]
    content: str
    timestamp: float  # unix seconds
