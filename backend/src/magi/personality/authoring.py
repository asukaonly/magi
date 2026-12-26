"""Minimum content for a usable persona, independent of the authoring surface."""

from __future__ import annotations

from typing import Any


class IncompletePersonaError(ValueError):
    """An authored persona lacks required content."""

    code = "PERSONA_INCOMPLETE_DRAFT"

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__("Missing persona fields: " + ", ".join(fields))


def require_persona_minimum(payload: dict[str, Any]) -> None:
    """Check user-visible content before generated defaults can supply it."""
    def text(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def values(value: object) -> bool:
        return isinstance(value, list) and any(text(item) for item in value)

    def section(value: object) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    identity = section(payload.get("identity_core"))
    chat = section(section(payload.get("registers")).get("chat"))
    checks = {
        "name": text(payload.get("name")),
        "identity_statement": text(identity.get("identity_statement")),
        "values_loved": values(identity.get("values_loved")),
        "values_rejected": values(identity.get("values_rejected")),
        "sentence_style": text(section(payload.get("idiolect")).get("sentence_style")),
        "chat_register": text(chat.get("behavior")),
    }
    missing = [key for key, valid in checks.items() if not valid]
    if missing:
        raise IncompletePersonaError(missing)
