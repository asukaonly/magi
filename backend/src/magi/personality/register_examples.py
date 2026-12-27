"""The shared cue and reply format for optional persona examples."""

from __future__ import annotations

import re


_EXAMPLE = re.compile(r"\s*\[User:(.*?)\][ \t]*\r?\n(.*)", re.DOTALL)
_NEXT_TURN = re.compile(r"^\s*\[User:", re.MULTILINE)


def parse_register_example(value: str) -> tuple[str, str] | None:
    """Return one explicit user cue and its reply without inferring missing turns."""
    match = _EXAMPLE.fullmatch(value)
    if not match:
        return None
    cue, reply = (part.strip() for part in match.groups())
    if not cue or not reply or _NEXT_TURN.search(reply):
        return None
    return cue, reply
