"""Separate first-hand testimony from the persona's own earlier answers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from ..events.literals import mask_quoted
from ..memory.authorship import HistoryDocumentSpanKind, classify_history_document_spans
from .reflection_feedback import feedback_anchors, grounded_feedback
from .reflection_models import ReflectionDraft

MAX_MESSAGE_CHARS = 1_800

# This is a narrow check on reported words, not a semantic entailment test.
# An exact user citation elsewhere in the thought does not support a new quote.
_REPORT = re.compile(
    r"(?:(?P<speaker>[\u4e00-\u9fff]{1,14}?)(?:说(?!成|到|明|话|得)(?:了|过)?|提到|交代)"
    r"|\b(?P<english>[a-z]+)\s+(?:said|says|wrote|replied|told me)\b)"
    r"[：:，,\s]*(?:[「『“‘\"'](?P<quoted>[^」』”’\"'\n]+)[」』”’\"']"
    r"|(?P<plain>[^。？，、,.!?！；;：:\n]+))",
    re.IGNORECASE,
)
_OWN_VOICE = re.compile(r"(?:我|助手|助理)(?:自己|当时|之前|刚才|先前|曾经|曾|先)?$")


def dialogue_window(material: list[dict]) -> list[dict]:
    """Expose chronology and speaker pairings without exposing durable session or turn IDs."""
    groups: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for event in material:
        session, turn, role = event.get("session_id"), event.get("turn_id"), event.get("author_type")
        if session and turn and role in {"user", "assistant"}:
            group = groups.setdefault((session, turn), {"user": [], "assistant": []})
            group[role].append(event)

    originals = []
    for group in groups.values():
        # A clipped window or a withdrawal can leave a response without its user.
        # No other turn can supply the missing premise.
        if len(group["user"]) != 1:
            continue
        user = group["user"][0]
        originals.append(user)
        answers = group["assistant"]
        if len(answers) == 1 and answers[0]["timestamp"] >= user["timestamp"]:
            originals.append(answers[0])

    sessions: dict[str, int] = {}
    turns: dict[tuple[str, str], int] = {}
    ordered = sorted(originals, key=lambda e: (e["timestamp"], e["author_type"] != "user", e["event_id"]))
    anchors = feedback_anchors({e["event_id"]: e for e in ordered})
    shown: set[str] = set()
    result: list[dict] = []
    for event in ordered:
        session = event["session_id"]
        turn = session, event["turn_id"]
        identity = event["event_id"]
        if event["author_type"] == "assistant" and turn not in turns:
            continue
        anchor = anchors.get(identity)
        if identity in anchors and (not anchor or anchor.target_event_id not in shown):
            continue
        entry = {
            "event_id": identity, "author": event["author_type"], "order": len(result) + 1,
            "session": sessions.setdefault(session, len(sessions) + 1),
            "turn": turns.setdefault(turn, len(turns) + 1),
            "content": event["content"],
        }
        if anchor:
            entry["reply_feedback"] = {
                "scope": anchor.scope, "target_event_id": anchor.target_event_id, "bubble": anchor.bubble,
            }
        result.append(entry)
        shown.add(identity)
    return result


def validate_citations(draft: ReflectionDraft, by_id: Mapping[str, dict]) -> None:
    """Reject citations outside the precise window shown to the generator."""
    for citation in draft.citations:
        event = by_id.get(citation.event_id)
        if (
            event is None or event.get("source") != "chat"
            or event.get("author_type") not in {"user", "assistant"}
            or len(event["content"]) > MAX_MESSAGE_CHARS
            or not citation.quote.strip() or citation.quote not in event["content"]
        ):
            raise ValueError("Reflection citation is not grounded")
    if draft.kind == "self_review" and not any(
        by_id[c.event_id]["author_type"] == "assistant" for c in draft.citations
    ):
        raise ValueError("Self-review requires the persona's own response")


def _reported_words_supported(text: str, user_quotes: list[str], replies: list[str]) -> bool:
    for report in _REPORT.finditer(text):
        speaker = report["speaker"] or ""
        if _OWN_VOICE.search(speaker) or (report["english"] or "").casefold() == "i":
            continue
        if speaker.endswith(("没", "不", "别", "未")):
            continue
        words = (report["quoted"] or report["plain"]).strip().casefold()
        if any(words in quote for quote in user_quotes):
            continue
        # A direct quote needs positive evidence. An unquoted paraphrase
        # copied verbatim only from an earlier reply is also unsafe. Other
        # paraphrases still require independent semantic review.
        if not user_quotes or report["quoted"] or (len(words) >= 2 and any(words in reply for reply in replies)):
            return False
    return True


def _authored_excerpt(text: str, quote: str) -> bool:
    """Without offsets, every occurrence must be attributable to the sender."""
    start = text.find(quote)
    if start < 0 or not quote:
        return False
    for span in classify_history_document_spans(text):
        if span.kind is not HistoryDocumentSpanKind.AUTHOR_PROSE or span.end <= start:
            continue
        visible = mask_quoted(text[span.start:span.end], fill=" ")
        while start < span.end:
            if start < span.start or start + len(quote) > span.end:
                return False
            offset = start - span.start
            outside = visible[offset:offset + len(quote)]
            if outside != quote and not any(c.isalnum() for c in outside):
                return False
            start = text.find(quote, start + 1)
            if start < 0:
                return True
    return False


def has_grounded_authorship(draft: ReflectionDraft, by_id: Mapping[str, dict]) -> bool:
    """Apply the same source and authorship checks on publication, read and replay."""
    try:
        validate_citations(draft, by_id)
    except ValueError:
        return False
    if not grounded_feedback(draft, by_id):
        return False
    user_quotes = []
    for citation in draft.citations:
        event = by_id[citation.event_id]
        if event["author_type"] == "user":
            if not _authored_excerpt(event["content"], citation.quote):
                return False
            user_quotes.append(citation.quote.casefold())
    if draft.kind != "self_review" and not user_quotes:
        return False
    replies = [event["content"].casefold() for event in by_id.values() if event["author_type"] == "assistant"]
    return all(_reported_words_supported(text, user_quotes, replies)
               for text in (draft.topic, draft.content, draft.applicability))


def review_payload(thoughts: list[ReflectionDraft], window: list[dict]) -> str:
    """Give the independent reviewer only each thought's own attributed excerpts."""
    provenance = {item["event_id"]: {key: item[key] for key in ("author", "order", "session", "turn")}
                  for item in window}
    for item in window:
        if anchor := item.get("reply_feedback"):
            provenance[item["event_id"]]["reply_feedback"] = {
                "scope": anchor["scope"], "target_event_id": anchor["target_event_id"],
            }
    records = []
    for draft in thoughts:
        citations = [
            {**c.model_dump(), "source": "chat", **provenance[c.event_id]}
            for c in draft.citations
        ]
        records.append({**draft.model_dump(exclude={"citations"}), "citations": citations})
    return json.dumps({"thoughts": records}, ensure_ascii=False)
