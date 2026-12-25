"""Separate first-hand testimony from the persona's own earlier answers."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping

from .reflection_models import ReflectionDraft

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


def validate_citations(draft: ReflectionDraft, by_id: Mapping[str, dict]) -> None:
    """Reject citations outside the precise window shown to the generator."""
    for citation in draft.citations:
        event = by_id.get(citation.event_id)
        if event is None or not citation.quote.strip() or citation.quote not in event["content"][:1800]:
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


def has_grounded_authorship(draft: ReflectionDraft, by_id: Mapping[str, dict]) -> bool:
    """Apply the same source and authorship checks on publication, read and replay."""
    try:
        validate_citations(draft, by_id)
    except ValueError:
        return False
    authors = {by_id[c.event_id]["author_type"] for c in draft.citations}
    if draft.kind != "self_review" and not authors.intersection({"user", "external", "source"}):
        return False
    user_quotes = [c.quote.casefold() for c in draft.citations if by_id[c.event_id]["author_type"] == "user"]
    replies = [event["content"][:1800].casefold() for event in by_id.values() if event["author_type"] == "assistant"]
    return all(_reported_words_supported(text, user_quotes, replies)
               for text in (draft.topic, draft.content, draft.applicability))


def review_payload(thoughts: list[ReflectionDraft], by_id: Mapping[str, dict]) -> str:
    """Give the independent reviewer only each thought's own attributed excerpts."""
    records = []
    for draft in thoughts:
        citations = [
            {**c.model_dump(), "author": by_id[c.event_id]["author_type"], "source": by_id[c.event_id]["source"]}
            for c in draft.citations
        ]
        records.append({**draft.model_dump(exclude={"citations"}), "citations": citations})
    return json.dumps({"thoughts": records}, ensure_ascii=False)
