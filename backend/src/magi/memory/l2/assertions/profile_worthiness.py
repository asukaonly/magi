"""Check the declared source role of the exact object behind a behavior edge."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ..entities.identity import entity_hint_id
from ..entities.source_roles import CONTENT_ROLES, PRESENTATION_ROLES, source_roles

_NON_CONTENT_PAGES = frozenset({"home", "homepage", "feed", "search", "search_results", "login", "settings", "navigation", "index"})


def profile_evidence_reason(event: Mapping[str, Any], *, object_id: str) -> str | None:
    """Account for an object's own source declarations, never a namesake's."""
    metadata = event.get("metadata_json") or {}
    if metadata.get("profile_eligible") is False:
        return "source_excludes_profile"
    roles = {str(metadata.get("object_role") or "").casefold()}
    hints = metadata.get("structured_entity_hints")
    if isinstance(hints, list):
        for ordinal, hint in enumerate(hints):
            if not isinstance(hint, dict) or entity_hint_id(
                hint,
                source=str(event.get("source") or ""),
                event_id=str(event.get("event_id") or ""),
                source_ordinal=ordinal,
            ) != object_id:
                continue
            if hint.get("profile_eligible") is False:
                return "source_excludes_profile"
            roles.update(source_roles(hint))
    if roles & PRESENTATION_ROLES:
        return "non_profile_object_role"
    if roles.isdisjoint(CONTENT_ROLES) and str(metadata.get("page_kind") or "").casefold() in _NON_CONTENT_PAGES:
        return "non_content_page"
    return None
