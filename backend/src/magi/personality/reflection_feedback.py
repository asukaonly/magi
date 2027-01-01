"""Bind explicit feedback to one authorized bubble inside an earlier L1 exchange."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import hashlib
import json

from ..memory.reflection_evidence import journal_digest
from ..memory.chat_learning import chat_learning_scope
from .reflection_models import ReflectionDraft


@dataclass(frozen=True, slots=True)
class FeedbackAnchor:
    scope: str
    target_event_id: str
    bubble: str


def feedback_anchors(material: Mapping[str, dict]) -> dict[str, FeedbackAnchor | None]:
    """Keep missing targets distinguishable from ordinary messages. Never search by text."""
    replies: dict[tuple[str, str, str], list[dict]] = {}
    for reply in material.values():
        if (reply.get("author_type") == "assistant" and reply.get("user_id")
                and reply.get("session_id") and reply.get("turn_id")):
            key = reply["user_id"], reply["session_id"], reply["turn_id"]
            replies.setdefault(key, []).append(reply)
    anchors: dict[str, FeedbackAnchor | None] = {}
    for identity, event in material.items():
        metadata = event.get("metadata_json") or {}
        scope = chat_learning_scope(metadata)
        if scope is None:
            continue
        anchors[identity] = None
        if scope == "turn" or event.get("author_type") != "user":
            continue
        target = metadata["feedback_target_message_id"]
        turn = metadata["feedback_target_turn_id"]
        if not event.get("user_id") or not event.get("session_id") or turn == event.get("turn_id"):
            continue
        candidates = replies.get((event["user_id"], event["session_id"], turn), [])
        if len(candidates) != 1:
            continue
        reply = candidates[0]
        bubble = reply.get("_journal_reply_parts", {}).get(target)
        if (bubble and bubble in reply["content"]
                and reply["timestamp"] < event["timestamp"]):
            anchors[identity] = FeedbackAnchor(scope, reply["event_id"], bubble)
    return anchors


def grounded_feedback(draft: ReflectionDraft, material: Mapping[str, dict]) -> bool:
    """A reaction to one bubble can ground self-review of that bubble alone."""
    anchors = feedback_anchors(material)
    for citation in draft.citations:
        if citation.event_id not in anchors:
            continue
        anchor = anchors[citation.event_id]
        if anchor is None or draft.kind != "self_review":
            return False
        parts = [c.quote for c in draft.citations if c.event_id == anchor.target_event_id]
        if not parts or not all(quote in anchor.bubble for quote in parts):
            return False
    return True


def journal_digests(material: Mapping[str, dict]) -> dict[str, str]:
    """Fence changed bubble boundaries even when the combined reply is unchanged."""
    digests = {key: journal_digest(event) for key, event in material.items()}
    for key, anchor in feedback_anchors(material).items():
        if anchor is None:
            del digests[key]
        else:
            receipt = json.dumps([digests[key], anchor.target_event_id, anchor.bubble])
            digests[key] = hashlib.sha256(receipt.encode()).hexdigest()
    return digests
