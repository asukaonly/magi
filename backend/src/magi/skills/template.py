"""Expand only the documented, host-owned skill template vocabulary."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence

from ..utils.runtime import get_default_chat_workspace_path
from .loader import MAX_SKILL_BODY_BYTES

_TOKEN = re.compile(
    r"(?<!\$)\$(ARGUMENTS(?![A-Za-z0-9_])|@|#|[0-9]+|\{(?:user_id|session_id|PWD)\})"
)


class SkillTemplateError(ValueError):
    """The expanded instructions cannot be safely materialized."""


def skill_workspace(workspace: str | None) -> str:
    """Do not interpolate process environment variables from a workspace string."""
    path = (workspace or "").strip() or get_default_chat_workspace_path()
    return os.path.realpath(os.path.expanduser(path))


def render_skill_template(
    template: str,
    arguments: Sequence[str],
    *,
    user_id: str,
    session_id: str,
    workspace: str | None,
) -> str:
    """Expand tokens in the source exactly once. Unknown tokens remain literal."""
    joined = " ".join(arguments)
    named = {
        "@": joined, "ARGUMENTS": joined, "#": str(len(arguments)),
        "{user_id}": user_id, "{session_id}": session_id, "{PWD}": skill_workspace(workspace),
    }
    remaining = MAX_SKILL_BODY_BYTES
    parts: list[str] = []

    def append(part: str) -> None:
        nonlocal remaining
        remaining -= len(part.encode("utf-8"))
        if remaining < 0:
            raise SkillTemplateError("Expanded skill exceeds the UTF-8 document budget")
        parts.append(part)

    cursor = 0
    for match in _TOKEN.finditer(template):
        append(template[cursor:match.start()])
        token = match[1]
        value = named.get(token)
        if value is None and len(token) <= len(str(len(arguments))):
            index = int(token)
            if index < len(arguments):
                value = arguments[index]
        append(match[0] if value is None else value)
        cursor = match.end()
    append(template[cursor:])
    return "".join(parts)
