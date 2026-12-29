"""Separate historical dialogue from evidence of personal facts."""

from __future__ import annotations

import re
from typing import Any

from .classifier import _detect_user_intent, asserted_evidence_clauses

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
_DIALOGUE = {"user_question", "user_request", "assistant_freeform", "assistant_runtime_derivation"}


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
    """Re-evaluate old chat labels without changing authored documents or source observations."""
    if event.get("l1_retrieval_scope") == "conversation_only" or event.get("evidence_class") in _DIALOGUE:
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
