"""Deterministic structural guards for untrusted passive-source structured hints.

These checks apply strictly to plugin-emitted structured hints on passive
external-activity events (such as browser history page titles). They never
filter user-authored text or grounded Phase 1 LLM outputs.
"""

from __future__ import annotations

import re

from ....event_contracts import MemoryDomain, MemoryEvent
from ...entities.source_roles import CONTENT_ROLES, PRESENTATION_ROLES
from ...entity_names import valid_entity_name
from ...models import L2BatchEvent

_LEADING_BADGE_RE = re.compile(r"^(?:\(\s*\d+[^)]{0,16}\)|\[\s*\d+[^\]]{0,16}\])\s*")
_URL_SCHEME_RE = re.compile(
    r"^(?:https?|chrome|edge|safari|about|file|view-source)://|^about:", re.IGNORECASE
)
_QUERY_STRING_RE = re.compile(r"\?[^?\s]*=[^&\s]*")


def is_passive_external_activity(event: MemoryEvent | L2BatchEvent) -> bool:
    """Return True when an event is passive external telemetry without user authorship."""
    domain = event.memory_domain
    return (
        domain in (MemoryDomain.EXTERNAL_ACTIVITY, MemoryDomain.EXTERNAL_ACTIVITY.label)
        and event.author_type.strip().casefold() == "external"
    )


def is_admissible_passive_structured_hint(text: str, *, roles: frozenset[str] = frozenset()) -> bool:
    """Reject navigation metadata and transport artifacts on passive hints."""
    candidate = text.strip()
    if not valid_entity_name(candidate) or roles & PRESENTATION_ROLES:
        return False
    if _URL_SCHEME_RE.match(candidate) or _QUERY_STRING_RE.search(candidate):
        return False
    # Raw window titles may contain an unread counter. A declared work can
    # legitimately start with a number in brackets.
    return bool(roles & CONTENT_ROLES) or not _LEADING_BADGE_RE.match(candidate)
