"""Shared lexical boundaries for quoted data in owner instructions and replies."""

from __future__ import annotations

import re

QUOTED = re.compile(
    r"""“[^”]*”|‘[^’]*’|「[^」]*」|『[^』]*』|"[^"]*"|(?<![a-zA-Z0-9_])'[^']*'(?![a-zA-Z0-9_])|\x60[^\x60]*\x60"""
)


def mask_quoted(text: str, *, fill: str = "\ufffc") -> str:
    """Keep source offsets while hiding punctuation and commands inside labels."""
    return QUOTED.sub(lambda match: fill * len(match[0]), text)


def instruction_text(text: str) -> str:
    """Exclude quoted utterances from intent matching while retaining a label's position."""
    return QUOTED.sub("…", text).strip()


def has_unquoted_text(text: str) -> bool:
    """A quoted payload alone cannot supply an instruction from its sender."""
    return any(c.isalnum() for c in instruction_text(text))
