"""Chronological excerpts of governed L1 records for navigation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .answerability import extract_query_phrases, extract_query_tokens
from .explicit_intent import quoted_literals


@dataclass(frozen=True)
class _Entry:
    event_id: str
    session_id: str
    group: str | int
    event: dict[str, Any]
    content: str
    quotes: tuple[str, ...]
    overlap: int

    @property
    def rank(self) -> tuple[int, bool, bool, int]:
        return len(self.quotes), bool(self.overlap), self.event.get("author_type") == "user", self.overlap


def build_timeline_summary(
    *,
    question: str,
    evidence_bundles: list[dict[str, Any]],
    max_items: int = 8,
) -> list[dict[str, Any]]:
    """Cover literal references, then sample distinct sessions in lexical rank order."""
    if not evidence_bundles or max_items <= 0:
        return []
    quotes = quoted_literals(question)
    tokens = extract_query_tokens(question, stem_latin=False)
    words = set(tokens)
    entries = []
    for index, bundle in enumerate(evidence_bundles):
        for event in bundle.get("events") or []:
            event_id = str(event.get("event_id") or "").strip()
            content = str(event.get("content") or "").strip()
            if not event_id or not content:
                continue
            session_id = str(event.get("session_id") or bundle.get("session_id") or "").strip()
            entries.append(_Entry(
                event_id=event_id,
                session_id=session_id,
                group=session_id or index,
                event=event,
                content=content,
                quotes=tuple(quote for quote in quotes if quote in content),
                overlap=len(words.intersection(extract_query_tokens(content, stem_latin=False))),
            ))
    entries.sort(key=lambda entry: entry.rank, reverse=True)
    selected: dict[str, _Entry] = {}
    covered: set[str] = set()
    for quote in quotes:
        if len(selected) == max_items:
            break
        if quote in covered:
            continue
        match = next((item for item in entries if quote in item.quotes), None)
        if match:
            selected[match.event_id] = match
            covered.update(match.quotes)

    groups = {item.group for item in selected.values()}
    for item in entries:
        if len(selected) == max_items:
            break
        if item.event_id in selected or item.group in groups:
            continue
        selected[item.event_id] = item
        groups.add(item.group)

    phrases = extract_query_phrases(tokens)
    summaries = [_summarize(item, phrases, tokens) for item in selected.values()]
    return sorted(summaries, key=lambda row: row["timestamp"])


def _summarize(item: _Entry, phrases: list[str], tokens: list[str]) -> dict[str, Any]:
    event = item.event
    author = str(event.get("author_type") or "unknown")
    phrase = next((value for value in phrases if value in item.content), "")
    reasons = []
    if item.quotes:
        reasons.append("quoted_span_match")
    if phrase:
        reasons.append("phrase_match")
    if author == "user":
        reasons.append("user_message")
    anchor = item.quotes[0] if item.quotes else phrase
    if not anchor:
        anchor = max((token for token in tokens if token in item.content), key=len, default="")
    return {
        "timestamp": float(event.get("timestamp") or 0.0),
        "session_id": item.session_id,
        "turn_id": str(event.get("turn_id") or "").strip(),
        "author_type": author,
        "summary": _excerpt(item.content, anchor),
        "supporting_event_ids": [item.event_id],
        "reason_codes": reasons,
    }


def _excerpt(content: str, anchor: str, limit: int = 220) -> str:
    """Keep short originals intact and slice long ones at original character offsets."""
    if len(content) <= limit:
        return content
    position = content.index(anchor)
    padding = max(0, (limit - len(anchor)) // 2)
    start = min(max(0, position - padding), len(content) - limit)
    end = start + limit
    return ("…" if start else "") + content[start:end] + ("…" if end < len(content) else "")
