"""Separate historical dialogue from evidence of personal facts."""

from __future__ import annotations

from typing import Any, Literal

from .classifier import _detect_user_intent, asserted_evidence_clauses
from .models import L1RetrievalScope
from .policy import is_profile_audit_source, recall_scope

AMBIGUOUS_PERSON_REFERENCE = "ambiguous_person_reference"
PERSON_CHECK_INCOMPLETE = "person_check_incomplete"

CONVERSATION_SOURCES = frozenset({"chat", "chat_projector", "chat_message", "conversation"})


def _user_message(event: dict[str, Any]) -> bool:
    if event.get("author_type") != "user":
        return False
    return event.get("source") in CONVERSATION_SOURCES or str(event.get("event_type", "")).lower() in {
        "history_import.chat", "usermessage", "user_message",
    }


def is_conversation_only(event: dict[str, Any]) -> bool:
    """Exclude dialogue and unasserted premises before extracting factual clauses."""
    if recall_scope(event) == L1RetrievalScope.CONVERSATION_ONLY:
        return True
    if not _user_message(event):
        return False
    metadata = event.get("metadata") or event.get("metadata_json")
    if isinstance(metadata, dict) and metadata.get("explicit_memory") is True:
        return False
    return bool(_detect_user_intent(str(event.get("content") or "")))


def select_evidence(events: list[dict[str, Any]], *, include_conversation: bool) -> list[dict[str, Any]]:
    """Keep questions as originals for dialogue recall, and only factual clauses for fact recall."""
    if include_conversation:
        return events
    selected = []
    for event in events:
        if is_conversation_only(event):
            continue
        text = str(event.get("content") or "")
        if _user_message(event) and text.rstrip().endswith(("?", "？")):
            clauses = asserted_evidence_clauses(text)
            if clauses:
                event = {**event, "content": " ".join(clauses).rstrip("，,；;")}
        selected.append(event)
    return selected


def event_role(
    event: dict[str, Any], *, historical: bool, include_conversation: bool,
) -> Literal["fact", "history"] | None:
    """Determine the use of an already visible original without inferring from wording."""
    scope = recall_scope(event)
    if is_profile_audit_source(event.get("source")) or scope == L1RetrievalScope.AUDIT_ONLY:
        return None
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
    """Return *True* when *finding* is a conversation echo of *query*.

    A conversation echo is an L1 event whose statement is essentially the
    query text itself (recorded by the event pipeline) or the assistant's
    previous answer to that same query.
    """
    if finding.get("kind") != "event":
        return False
    if finding.get("source_layer") != "L1" or recall_scope(finding) != L1RetrievalScope.CONVERSATION_ONLY:
        return False

    statement = str(finding.get("statement") or "").strip()
    query_normalized = query.strip()
    if not statement or not query_normalized:
        return False

    if statement == query_normalized:
        return True

    shorter, longer = (
        (query_normalized, statement)
        if len(query_normalized) <= len(statement)
        else (statement, query_normalized)
    )
    if len(shorter) >= 4 and shorter in longer:
        ratio = len(shorter) / len(longer)
        if ratio > 0.85:
            return True

    return False
