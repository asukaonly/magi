"""Exact request-local evidence for L2 facts, built from the recipient's window."""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from types import MappingProxyType

from .batch_models import L2BatchEvent, L2EventWindow
from .document_policy import is_personal_document
from .pipeline.history_markdown import HistoryDocumentSpanKind, classify_history_document_spans

# Keep corrections, comparisons and negation together, including comma clauses.
_BOUNDARY = re.compile(r"(?:[。！？!?；;]+[”’」』】）)]*|[.](?=\s|$)|\r?\n+)")
_REDACTION = re.compile(r"\[REDACTED(?:_\w+)?\]", re.IGNORECASE)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ranges(event: L2BatchEvent) -> Iterator[tuple[int, int]]:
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
class ClaimSpan:
    """Host-only binding in Unicode offsets into one frozen event snapshot."""

    ref: str
    event_id: str
    start: int
    end: int
    text: str
    content_hash: str
    provenance: tuple[str, str, str]

    def locate(self, event: L2BatchEvent, quote: str) -> tuple[int, int] | None:
        """Fail closed if the recipient, source text or attribution has changed."""
        if (
            event.event_id != self.event_id
            or (event.source, event.event_type, event.author_type) != self.provenance
            or quote != self.text
            or event.content[self.start:self.end] != quote
            or _digest(event.content) != self.content_hash
            or not any(a <= self.start < self.end <= b for a, b in _ranges(event))
        ):
            return None
        return self.start, self.end


@dataclass(frozen=True, slots=True)
class ClaimSpanIndex:
    """One immutable lookup shared by prompt rendering and response normalization."""

    by_ref: Mapping[str, ClaimSpan]
    by_event: Mapping[str, tuple[ClaimSpan, ...]]

    @classmethod
    def build(cls, window: L2EventWindow, labels: Mapping[str, str]) -> ClaimSpanIndex:
        counts = Counter(event.event_id for event in window.events)
        by_event: dict[str, tuple[ClaimSpan, ...]] = {}
        by_ref: dict[str, ClaimSpan] = {}
        for event in window.events:
            if not event.event_id or counts[event.event_id] != 1:
                continue
            content = event.content
            digest = _digest(content)
            provenance = event.source, event.event_type, event.author_type
            spans = []
            for left, right in _ranges(event):
                for start, end in _sentences(content, left, right):
                    raw = content[start:end]
                    text = raw.strip()
                    if not text or _REDACTION.search(text):
                        continue
                    start += len(raw) - len(raw.lstrip())
                    ref = f"{labels[event.event_id]}.S{len(spans) + 1}"
                    span = ClaimSpan(ref, event.event_id, start, start + len(text), text, digest, provenance)
                    spans.append(span)
                    by_ref[ref] = span
            by_event[event.event_id] = tuple(spans)
        return cls(MappingProxyType(by_ref), MappingProxyType(by_event))
