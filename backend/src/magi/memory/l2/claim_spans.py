"""Exact request-local evidence for L2 facts, built from the recipient's window."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from ...events.events import EventTypes
from ...events.literals import has_unquoted_text
from ..event_contracts import MemoryEvent
from ..chat_learning import chat_learning_scope
from ..use_context import native_chat
from .batch_models import L2BatchEvent, L2EventWindow
from .document_policy import is_personal_document
from ..authorship import HistoryDocumentSpanKind, classify_history_document_spans

# Keep corrections, comparisons and negation together, including comma clauses.
_BOUNDARY = re.compile(r"""(?:[。！？；]+[”’」』】）)]*|[.!?;]+[”’"')]*(?=\s|$)|\r?\n+)""")
_REDACTION = re.compile(r"\[REDACTED(?:_\w+)?\]", re.IGNORECASE)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def eligible_evidence_ranges(event: L2BatchEvent | MemoryEvent) -> Iterator[tuple[int, int]]:
    """Only original authored ranges can ground claims and catalog mentions."""
    role = event.author_type.strip().casefold()
    if role == "assistant" or (event.source == "chat" and role != "user"):
        return
    if role == "user" or is_personal_document(source=event.source, event_type=event.event_type):
        for span in classify_history_document_spans(event.content):
            if span.kind is HistoryDocumentSpanKind.AUTHOR_PROSE:
                yield span.start, span.end
    else:
        yield 0, len(event.content)


def _sentences(content: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    for match in _BOUNDARY.finditer(content, start, end):
        yield start, match.end()
        start = match.end()
    if start < end:
        yield start, end


@dataclass(frozen=True, slots=True)
class _Provenance:
    source: str
    event_type: str
    author_type: str
    user_id: str | None
    session_id: str | None
    content_source: str
    feedback: str | None
    authored_chat: bool


def _provenance(event: L2BatchEvent) -> _Provenance:
    feedback = chat_learning_scope(event.metadata_json)
    return _Provenance(
        source=event.source, event_type=event.event_type, author_type=event.author_type,
        user_id=event.user_id, session_id=event.session_id, content_source=event.content_source,
        feedback=feedback,
        authored_chat=(
            event.author_type == "user" and event.event_type == EventTypes.USER_MESSAGE
            and event.content_source == "event_content" and not feedback
            and not event.metadata_json.get("interaction_kind") and native_chat(event.to_dict())
        ),
    )


@dataclass(frozen=True, slots=True)
class ClaimSpan:
    """Host-only binding in Unicode offsets into one frozen event snapshot."""

    ref: str
    event_id: str
    start: int
    end: int
    text: str
    content_hash: str
    provenance: _Provenance

    def locate(self, event: L2BatchEvent, quote: str) -> tuple[int, int] | None:
        """Fail closed if the recipient, source text or attribution has changed."""
        if (
            event.event_id != self.event_id
            or _provenance(event) != self.provenance
            or quote != self.text
            or (chat_learning_scope(event.metadata_json) == "user" and quote != event.content.strip())
            or event.content[self.start:self.end] != quote
            or _digest(event.content) != self.content_hash
            or not any(a <= self.start < self.end <= b for a, b in eligible_evidence_ranges(event))
        ):
            return None
        return self.start, self.end


@dataclass(frozen=True, slots=True)
class ClaimSpanIndex:
    """One immutable lookup shared by prompt rendering and response normalization."""

    by_ref: Mapping[str, ClaimSpan]
    _lines: Mapping[str, tuple[str, ...]]
    _chat_messages: Mapping[str, str]

    def remember_event_ids(self, requests: object) -> tuple[str, ...]:
        """Bind save requests to whole current authored messages, in source order."""
        if not isinstance(requests, dict):
            return ()
        return tuple(key for label, key in self._chat_messages.items() if requests.get(label) == "save")

    def take_reference(self, candidate: dict[str, object]) -> ClaimSpan | None:
        """Resolve a single wire reference. The provider cannot supply host fields."""
        ref = candidate.pop("evidence_ref", None)
        span = self.by_ref.get(ref) if isinstance(ref, str) else None
        if span is None or not candidate.keys().isdisjoint({
            "evidence_text", "supporting_event_ids", "_evidence_span", "evidence_span",
        }):
            return None
        return span

    def bind(self, candidate: dict[str, object]) -> bool:
        """Populate a claim from its cited span."""
        span = self.take_reference(candidate)
        if span is None:
            return False
        candidate.update(
            evidence_text=span.text, supporting_event_ids=[span.event_id], _evidence_span=span,
        )
        return True

    def render_event(self, event: L2BatchEvent) -> tuple[str, ...]:
        """Return exactly the labeled lines built with the reference table."""
        return self._lines.get(event.event_id, ())

    @classmethod
    def build(cls, window: L2EventWindow, labels: Mapping[str, str]) -> ClaimSpanIndex:
        counts = Counter(event.event_id for event in window.events)
        lines: dict[str, tuple[str, ...]] = {}
        by_ref: dict[str, ClaimSpan] = {}
        messages: dict[str, str] = {}
        for event in window.events:
            if not event.event_id or counts[event.event_id] != 1:
                continue
            rendered = []
            complete = True
            label = labels[event.event_id]
            provenance = _provenance(event)
            for item in _event_parts(event, label, provenance):
                if isinstance(item, ClaimSpan):
                    by_ref[item.ref] = item
                    rendered.append(f"[{item.ref}] {item.text}")
                else:
                    complete = False
                    rendered.append(item)
            lines[event.event_id] = tuple(rendered)
            if (
                complete and rendered and provenance.authored_chat
                and event.metadata_json.get("standalone_owner_turn") is True
                and not event.metadata_json.get("explicit_memory")
                and has_unquoted_text(event.content)
            ):
                messages[label] = event.event_id
        return cls(MappingProxyType(by_ref), MappingProxyType(lines), MappingProxyType(messages))


def _event_parts(event: L2BatchEvent, label: str, provenance: _Provenance) -> Iterator[ClaimSpan | str]:
    """Bind feedback as one instruction. Other events use authored sentences."""
    content = event.content
    if event.author_type.strip().casefold() == "assistant":
        yield content
        return
    digest = _digest(content)
    sequence = 0
    instruction = provenance.feedback == "user"
    for left, right in eligible_evidence_ranges(event):
        if left or right < len(content):
            yield f"[source characters {left}:{right}, structural material excluded]"
            if instruction:
                continue
        units = ((left, right),) if instruction else _sentences(content, left, right)
        for start, end in units:
            raw = content[start:end]
            text = raw.strip()
            if not text:
                continue
            if _REDACTION.search(text):
                yield f"[context only] {text}"
                continue
            start += len(raw) - len(raw.lstrip())
            sequence += 1
            yield ClaimSpan(
                f"{label}.S{sequence}", event.event_id, start, start + len(text),
                text, digest, provenance,
            )
