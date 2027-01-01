"""Separate historical dialogue from evidence of personal facts."""

from __future__ import annotations

from typing import Any, Literal

from .models import L1RetrievalScope
from .policy import is_profile_audit_source, recall_scope

AMBIGUOUS_PERSON_REFERENCE = "ambiguous_person_reference"
PERSON_CHECK_INCOMPLETE = "person_check_incomplete"

CONVERSATION_SOURCES = frozenset({"chat", "chat_projector", "chat_message", "conversation"})


def is_conversation_only(event: dict[str, Any]) -> bool:
    """Respect protocol-level restrictions without interpreting message text."""
    return recall_scope(event) == L1RetrievalScope.CONVERSATION_ONLY


def select_evidence(events: list[dict[str, Any]], *, include_conversation: bool) -> list[dict[str, Any]]:
    """Leave the complete original available to semantic review."""
    return events if include_conversation else [row for row in events if not is_conversation_only(row)]


def event_role(
    event: dict[str, Any], *, historical: bool, include_conversation: bool,
) -> Literal["fact", "candidate", "history"] | None:
    """Determine the use of an already visible original without inferring from wording."""
    scope = recall_scope(event)
    if is_profile_audit_source(event.get("source")) or scope == L1RetrievalScope.AUDIT_ONLY:
        return None
    if scope == L1RetrievalScope.REVIEW_REQUIRED:
        return "history" if historical or include_conversation else "candidate"
    if scope == L1RetrievalScope.FACT_AUTHORITATIVE:
        return "history" if historical else "fact"
    if scope == L1RetrievalScope.CONVERSATION_ONLY:
        return "history" if include_conversation or historical else None
    if (
        historical and event.get("evidence_semantics") == "historical_record"
        and event.get("l1_retrieval_scope") in ("none", "source_backlink_only")
    ):
        return "history"
    return None


def is_echo_finding(finding: dict[str, Any], query: str) -> bool:
    """Exclude a repeated query without erasing a near-identical answer or correction."""
    return bool(
        finding.get("kind") == "event" and finding.get("source_layer") == "L1"
        and recall_scope(finding) in {L1RetrievalScope.CONVERSATION_ONLY, L1RetrievalScope.REVIEW_REQUIRED}
        and query.strip() and str(finding.get("statement") or "").strip() == query.strip()
    )
