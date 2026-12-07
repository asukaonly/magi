"""Deterministic structural guards for untrusted passive-source structured hints.

These checks apply strictly to plugin-emitted structured hints on passive
external-activity events (such as browser history page titles). They never
filter user-authored text or grounded Phase 1 LLM outputs.
"""

from __future__ import annotations

import re

from ....event_contracts import MemoryDomain, MemoryEvent
from ...entity_names import valid_entity_name
from ...models import L2BatchEvent

_LEADING_BADGE_RE = re.compile(r"^(?:\(\s*\d+[^)]{0,16}\)|\[\s*\d+[^\]]{0,16}\])\s*")
_URL_SCHEME_RE = re.compile(
    r"^(?:https?|chrome|edge|safari|about|file|view-source)://|^about:", re.IGNORECASE
)
_QUERY_STRING_RE = re.compile(r"\?[^?\s]*=[^&\s]*")
_SENTENCE_END_RE = re.compile(r"[?？。！]")
_CLAUSE_SEPARATOR_RE = re.compile(r"[，；]|,\s|\s-\s|\s\|\s")

MAX_PASSIVE_HINT_NON_SPACE_CHARS = 60
SENTENCE_END_MAX_NON_SPACE_CHARS = 16
CLAUSE_HEADLINE_MIN_NON_SPACE_CHARS = 32


def is_passive_external_activity(event: MemoryEvent | L2BatchEvent) -> bool:
    """Return True when an event is passive external telemetry without user authorship."""
    domain = event.memory_domain
    return (
        domain in (MemoryDomain.EXTERNAL_ACTIVITY, MemoryDomain.EXTERNAL_ACTIVITY.label)
        and event.author_type.strip().casefold() == "external"
    )


def is_admissible_passive_structured_hint(text: str) -> bool:
    """Reject raw browser/UI chrome and full-sentence page headlines from passive hints."""
    candidate = str(text or "").strip()
    if not valid_entity_name(candidate):
        return False
    if _LEADING_BADGE_RE.match(candidate):
        return False
    if _URL_SCHEME_RE.match(candidate) or _QUERY_STRING_RE.search(candidate):
        return False
    non_space_len = len("".join(candidate.split()))
    if non_space_len > MAX_PASSIVE_HINT_NON_SPACE_CHARS:
        return False
    if _SENTENCE_END_RE.search(candidate) and non_space_len > SENTENCE_END_MAX_NON_SPACE_CHARS:
        return False
    if non_space_len >= CLAUSE_HEADLINE_MIN_NON_SPACE_CHARS and _CLAUSE_SEPARATOR_RE.search(
        candidate
    ):
        return False
    return True
