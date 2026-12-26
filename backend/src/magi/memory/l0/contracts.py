"""Contracts for prompt-facing L0 projections."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


def belongs_to_persona(item: dict[str, Any], persona_id: str | None) -> bool:
    """Only a turn accepted for this actor can carry subjective attention across messages."""
    metadata = item.get("metadata", {})
    return isinstance(metadata, dict) and metadata.get("persona_id") == persona_id


@dataclass(frozen=True, slots=True, repr=False)
class AttentionExchange:
    """Transient excerpts from one already-visible exchange in the same session."""

    turn_id: str
    user_text: str
    reply_text: str


@dataclass(slots=True)
class L0PromptWorkbenchProjection:
    """Prompt-facing session attention payload."""

    session: dict[str, Any] | None
    attention_items: list[Any] = field(default_factory=list)

    def to_payload(self) -> dict[str, Any]:
        """Return a JSON-serializable payload for retrieval and prompt assembly."""
        return asdict(self)

    def to_retrieval_entry(self) -> dict[str, Any]:
        """Return the retrieval-facing L0 workbench entry shape."""
        payload = self.to_payload()
        return {
            "session": payload.get("session"),
            "attention_items": payload.get("attention_items", []),
        }
