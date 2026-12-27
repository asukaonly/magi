"""Minimum content for a usable persona, independent of the authoring surface."""

from __future__ import annotations

from typing import Any


FREEFORM_PROMPT_MAX_LENGTH = 12_000
_FREEFORM_REGISTER_NAMES = {"chat", "analysis", "task", "emotional", "crisis"}


class IncompletePersonaError(ValueError):
    """An authored persona lacks required content."""

    code = "PERSONA_INCOMPLETE_DRAFT"

    def __init__(self, fields: list[str]) -> None:
        self.fields = fields
        super().__init__("Missing persona fields: " + ", ".join(fields))


def validate_prompt_mode(payload: dict[str, Any]) -> None:
    """Validate explicit modes before coercing or persisting a raw resource."""
    identity = payload.get("identity_core")
    if isinstance(identity, dict) and "prompt_mode" in identity:
        require_persona_minimum(payload)


def _empty_behavior(payload: dict[str, Any], identity: dict[str, Any]) -> bool:
    """Allow the editor's empty scaffolding without enabling a second voice."""
    def defaults(section: object, **expected: object) -> bool:
        return isinstance(section, dict) and all(section.get(key, value) == value for key, value in expected.items())

    registers = payload.get("registers", {})
    return (
        defaults(identity, values_loved=[], values_rejected=[], attention_biases=[])
        and defaults(
            payload.get("idiolect", {}), sentence_style="", vocab_available=[], vocab_avoided=[],
            structural_quirks=[], chattiness=0.5,
        )
        and isinstance(registers, dict)
        and registers.keys() <= _FREEFORM_REGISTER_NAMES
        and all(defaults(item, description="", behavior="", examples=[]) for item in registers.values())
        and payload.get("situational_shifts", []) == []
        and defaults(payload.get("closeness_growth", {}), familiar="", close="", turning_point="")
        and payload.get("interim_lines", {}) == {}
        and payload.get("bootstrap") is None
    )


def require_persona_minimum(payload: dict[str, Any]) -> None:
    """Check user-visible content before generated defaults can supply it."""
    def text(value: object) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def values(value: object) -> bool:
        return isinstance(value, list) and any(text(item) for item in value)

    def section(value: object) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    identity = section(payload.get("identity_core"))
    statement = identity.get("identity_statement")
    checks = {
        "name": text(payload.get("name")),
        "identity_statement": text(statement),
    }
    if "prompt_mode" in identity:
        checks["prompt_mode"] = identity["prompt_mode"] == "freeform" and _empty_behavior(payload, identity)
        if isinstance(statement, str) and len(statement) > FREEFORM_PROMPT_MAX_LENGTH:
            checks["identity_statement"] = False
    else:
        chat = section(section(payload.get("registers")).get("chat"))
        checks.update(
            values_loved=values(identity.get("values_loved")),
            values_rejected=values(identity.get("values_rejected")),
            sentence_style=text(section(payload.get("idiolect")).get("sentence_style")),
            chat_register=text(chat.get("behavior")),
        )
    missing = [key for key, valid in checks.items() if not valid]
    if missing:
        raise IncompletePersonaError(missing)
