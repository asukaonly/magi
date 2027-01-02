"""Separate first-hand testimony from the persona's own earlier answers."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass

from ..events.literals import mask_quoted
from ..memory.authorship import HistoryDocumentSpanKind, classify_history_document_spans
from .reflection_feedback import feedback_anchors, feedback_targets
from .reflection_models import ReflectionCitation, ReflectionDraft

MAX_MESSAGE_CHARS = 1_800


def message_order(event: dict) -> tuple[float, bool, str]:
    """Use the same chronology for model prompts and evidence inspection."""
    return event["timestamp"], event["author_type"] != "user", event["event_id"]


def dialogue_window(material: list[dict]) -> dict[str, dict]:
    """Map durable event IDs to ordered messages with request-local references."""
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
    ordered = sorted(originals, key=message_order)
    anchors = feedback_anchors({e["event_id"]: e for e in ordered})
    result: dict[str, dict] = {}
    for event in ordered:
        session = event["session_id"]
        turn = session, event["turn_id"]
        identity = event["event_id"]
        if event["author_type"] == "assistant" and turn not in turns:
            continue
        anchor = anchors.get(identity)
        if identity in anchors and (not anchor or anchor.target_event_id not in result):
            continue
        order = len(result) + 1
        entry = {
            "event_id": f"{event['author_type'][0]}{order}", "author": event["author_type"], "order": order,
            "session": sessions.setdefault(session, len(sessions) + 1),
            "turn": turns.setdefault(turn, len(turns) + 1),
            "content": event["content"],
        }
        if anchor:
            entry["reply_feedback"] = {
                "scope": anchor.scope, "target_event_id": result[anchor.target_event_id]["event_id"], "bubble": anchor.bubble,
            }
        result[identity] = entry
    return result


def _authored_context(text: str, quote: str) -> str | None:
    """Keep every possible match inside one authored span, without joining over omitted text."""
    first = text.find(quote)
    last = text.rfind(quote)
    for span in classify_history_document_spans(text):
        if span.kind is not HistoryDocumentSpanKind.AUTHOR_PROSE or not (
            span.start <= first and last + len(quote) <= span.end
        ):
            continue
        prose = text[span.start:span.end]
        visible = mask_quoted(prose, fill=" ")
        start = first - span.start
        while start >= 0:
            outside = visible[start:start + len(quote)]
            if outside != quote and not any(c.isalnum() for c in outside):
                return None
            start = prose.find(quote, start + 1)
        return prose
    return None


def grounded_contexts(draft: ReflectionDraft, material: Mapping[str, dict]) -> list[str] | None:
    """Validate the same literal evidence on publication, read and reuse."""
    targets = feedback_targets(draft, material)
    if targets is None:
        return None
    authors = set()
    contexts = []
    for citation in draft.citations:
        event = material.get(citation.event_id)
        if not event or event.get("source") != "chat" or event.get("author_type") not in {"user", "assistant"}:
            return None
        author = event["author_type"]
        text = event["content"]
        if len(text) > MAX_MESSAGE_CHARS or not citation.quote.strip():
            return None
        if author == "user":
            context = _authored_context(text, citation.quote)
        else:
            context = targets.get(citation.event_id, text)
        if not context or citation.quote not in context:
            return None
        authors.add(author)
        contexts.append(context)
    required = "assistant" if draft.kind == "self_review" else "user"
    return contexts if required in authors else None


@dataclass(frozen=True, slots=True)
class GroundedThought:
    draft: ReflectionDraft
    contexts: list[str]


def ground_proposals(
    proposals: list[ReflectionDraft], window: Mapping[str, dict], material: Mapping[str, dict],
) -> list[GroundedThought]:
    """Resolve only references issued for this generation, independently for each proposal."""
    originals = {item["event_id"]: key for key, item in window.items()}
    result = []
    for proposal in proposals:
        if any(c.event_id not in originals for c in proposal.citations):
            continue
        draft = proposal.model_copy(update={"citations": [
            ReflectionCitation(event_id=originals[c.event_id], quote=c.quote) for c in proposal.citations
        ]})
        contexts = grounded_contexts(draft, material)
        if contexts is not None:
            result.append(GroundedThought(draft, contexts))
    return result


def _attribution_context(citations: list[dict], window: Mapping[str, dict], cited_turns: set[int]) -> list[dict]:
    """Frame isolated user testimony without extending a dialogue already in the request."""
    if any("reply_feedback" in citation for citation in citations):
        return []
    messages = window.values()
    targets = {m["reply_feedback"]["target_event_id"] for m in messages if "reply_feedback" in m}
    restricted = {m["turn"] for m in messages if "reply_feedback" in m or m["event_id"] in targets}
    include: set[tuple[int, str]] = set()
    for citation in citations:
        if citation["author"] != "user":
            continue
        turns = [m["turn"] for m in messages if m["session"] == citation["session"] and m["author"] == "user"]
        index = turns.index(citation["turn"])
        previous = turns[index - 1] if index else None
        following = turns[index + 1] if index + 1 < len(turns) else None
        if previous in cited_turns or following in cited_turns:
            continue
        # A setup or question can change the speaker. The next user can retract the statement.
        if previous is not None:
            include.update(((previous, "user"), (previous, "assistant")))
        if following is not None:
            include.add((following, "user"))
    return [
        {key: m[key] for key in ("author", "order", "session", "turn", "content")}
        for m in messages
        if m["turn"] not in restricted and (m["turn"], m["author"]) in include
        and all(span.kind is HistoryDocumentSpanKind.AUTHOR_PROSE for span in classify_history_document_spans(m["content"]))
    ]


def review_payload(thoughts: list[GroundedThought], window: Mapping[str, dict]) -> str:
    """Keep uncited framing separate from the excerpts that can establish a fact."""
    cited_turns = {window[ref.event_id]["turn"] for thought in thoughts for ref in thought.draft.citations}
    records = []
    for thought in thoughts:
        citations = []
        for ref, context in zip(thought.draft.citations, thought.contexts, strict=True):
            item = window[ref.event_id]
            citation = {
                "event_id": item["event_id"], "quote": ref.quote, "source": "chat",
                **{key: item[key] for key in ("author", "order", "session", "turn")},
            }
            if anchor := item.get("reply_feedback"):
                citation["reply_feedback"] = {
                    "scope": anchor["scope"], "target_event_id": anchor["target_event_id"],
                }
            if context != ref.quote:
                citation["context"] = context
            citations.append(citation)
        record = {**thought.draft.model_dump(exclude={"citations"}), "citations": citations}
        if framing := _attribution_context(citations, window, cited_turns):
            record["attribution_context"] = framing
        records.append(record)
    return json.dumps({"thoughts": records}, ensure_ascii=False)
