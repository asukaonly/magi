"""Separate historical dialogue from evidence of personal facts."""

from __future__ import annotations

import re
from typing import Any, Literal

from .classifier import _detect_user_intent, asserted_evidence_clauses
from .models import L1RetrievalScope
from .policy import is_profile_audit_source, recall_scope

AMBIGUOUS_PERSON_REFERENCE = "ambiguous_person_reference"
PERSON_CHECK_INCOMPLETE = "person_check_incomplete"

_PAST_REPLY = re.compile(
    r"你(?:曾经|曾|当时|那次|那会儿|上次|之前|那时|后来|刚才|以前)?(?:是)?"
    r"(?:(?:怎么|怎样|如何)(?:回(?:复)?|答(?:复)?|回答)(?:我的?|的|了我)(?=$|[啊呢呀嘛吗？?。，,！!\s])"
    r"|(?:回(?:复)?|回答|答复)(?:了我|我了?|了|过)(?:什么|哪句|哪句话|啥))"
    r"|\b(?:how|what) (?:did|have) you (?:originally |previously )?(?:reply|answer|respond|replied|answered|responded)\b",
    re.I,
)


def missing_reply_anchor(query: str) -> bool:
    """A bare question about a reply cannot identify a particular recorded conversation."""
    return bool(_PAST_REPLY.fullmatch(query.strip().rstrip(" ?？!！。啊呢呀嘛吗")))


def requests_prior_reply(query: str, *, personal_anchor: bool = False) -> bool:
    """Recognize a request for the responder's words, excluding quoted or rejected requests."""
    from ..hybrid_retrieval.explicit_intent import visible_request

    active = visible_request(query[:1024])
    match = _PAST_REPLY.search(active)
    if not match or not personal_anchor:
        return match is not None
    # A possessive inside "how did you reply to me" does not identify an earlier topic.
    context = active[:match.start()] + " " + active[match.end():]
    return bool(re.search(r"我|\b(?:i|my|we|our)\b", context, re.I))


_HISTORY = re.compile(
    r"(?:我|你)(?:曾经|曾|当时|上次|之前|刚才|以前|过去|原来|那时)?(?:是)?(?:怎么|怎样|如何)(?:提问|问|提的问|回答|回复)"
    r"|我(?:曾经|曾|当时|上次|之前|刚才|以前|过去|原来)(?:都)?(?:提问|问|提过)(?:过|了)?(?:什么|哪些|哪)"
    r"|(?:查找|搜一下|搜索|回看|翻出|查看|找出|看看)(?:一下)?(?:我|我的)?(?:之前|以前|历史|过去|上次)?(?:的)?(?:提问|问过的问题|聊天记录|对话原文)"
    r"|\b(?:how|what) (?:did|have) (?:I|you) (?:previously |originally )?(?:ask(?:ed)?|phrase|reply|answer|respond|word)\b"
    r"|\b(?:my|our) (?:previous|earlier|prior|original|past) (?:questions?|conversation|chat messages?)\b",
    re.I,
)
CONVERSATION_SOURCES = frozenset({"chat", "chat_projector", "chat_message", "conversation"})


def requests_conversation(query: str) -> bool:
    """True only for a question about the exchange itself."""
    from ..hybrid_retrieval.explicit_intent import visible_request

    visible = visible_request(query[:1024])
    return bool(_HISTORY.search(visible) or _PAST_REPLY.search(visible))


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


def select_evidence(events: list[dict[str, Any]], query: str, *, include_conversation: bool) -> list[dict[str, Any]]:
    """Keep questions as originals for dialogue recall, and only factual clauses for fact recall."""
    if requests_conversation(query):
        return sorted(events, key=lambda item: not is_conversation_only(item))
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
