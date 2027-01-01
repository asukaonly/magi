"""Producer-declared roles for an individual structured object."""

from __future__ import annotations

from collections.abc import Mapping

PRESENTATION_ROLES = frozenset({"navigation", "menu", "page_title", "task_instruction", "search_query", "ui_label"})
CONTENT_ROLES = frozenset({"topic", "creator", "work", "product", "organization", "person"})


def source_roles(hint: Mapping[str, object]) -> frozenset[str]:
    return frozenset(str(hint[key]).casefold() for key in ("semantic_role", "object_role") if hint.get(key))
