"""Lossless, process-local ranking inputs shared by both owner discovery paths."""
from __future__ import annotations

from array import array
from dataclasses import dataclass, field, replace
import json
from sys import getsizeof
import zlib

from .history_links import LinkBlock, PackedTerms, VectorCoverage
from .history_signals import LinkInput, label
from .history_text import PackedText, TextSegment
from .l1.embeddings.history_children import HistoryChildren
from .personal_history import Event
from .source_recall import recall_profile


@dataclass(frozen=True, slots=True)
class SearchBlock:
    text: TextSegment
    children: HistoryChildren
    coverage: VectorCoverage = field(default_factory=VectorCoverage)


LiveBlock = SearchBlock | LinkBlock


@dataclass(frozen=True, slots=True)
class _Labels:
    """Store timestamps and deviations from text already retained by this block."""

    times: bytes
    overrides: bytes

    @property
    def size(self) -> int:
        return getsizeof(self.times) + getsizeof(self.overrides) + 128

    @classmethod
    def pack(cls, text: TextSegment, rows: list[Event], live: LiveBlock) -> _Labels:
        # Only omit a label on exact equality. Never infer how a source formatted it.
        times = array("d")
        extras = []
        for i, event in enumerate(rows):
            times.append(event["timestamp"])
            if isinstance(live, LinkBlock):
                row = live.records[i]
            elif not recall_profile(event) and text.documents[text.codes[i]] == "\n" + label(event):
                continue
            else:
                row = LinkInput.project(event)
            if (row.ref or row.distinct_source is not None or row.page
                    or text.documents[text.codes[i]] != "\n" + row.title):
                extras.append((i, row.title, row.ref, row.distinct_source, row.page))
        payload = json.dumps(extras, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass")
        return cls(times.tobytes(), zlib.compress(payload, 1))

    def expand(self, block: StoredBlock) -> LinkBlock:
        times = memoryview(self.times).cast("d")
        extras = iter(json.loads(zlib.decompress(self.overrides).decode("utf-8", "surrogatepass")))
        extra = next(extras, None)
        records = []
        for i, (key, document) in enumerate(block.text.occurrences()):
            if extra and extra[0] == i:
                _, label, ref, source, page = extra
                records.append(LinkInput(key, times[i], label, (ref[0], ref[1]) if ref else None, source, page, 0))
                extra = next(extras, None)
            else:
                records.append(LinkInput(key, times[i], document[1:], None, None, False, 0))
        return LinkBlock(records, block.terms, block.children, block.coverage)


@dataclass(frozen=True, slots=True)
class StoredBlock:
    """One immutable projection per occurrence order. Only coverage is revision-dependent."""

    text: PackedText | TextSegment
    labels: _Labels
    children: HistoryChildren
    coverage: VectorCoverage
    terms: PackedTerms | None = None

    @property
    def size(self) -> int:
        base = self.text.size_bytes + self.labels.size + getsizeof(self.children.counts) + 256
        return base + (self.terms.size if self.terms else 0)

    def expand(self, links: bool) -> LiveBlock:
        if links:
            return self.labels.expand(self)
        text = self.text.expand() if isinstance(self.text, PackedText) else self.text
        return SearchBlock(text, self.children, self.coverage)

    def indexed(self) -> StoredBlock:
        if self.terms is not None:
            return self
        return replace(self, terms=PackedTerms.build(self.labels.expand(self).records))

    @classmethod
    def pack(cls, rows: list[Event], live: LiveBlock, *, index_terms: bool) -> StoredBlock:
        text = live.text if isinstance(live, SearchBlock) else TextSegment.build(rows)
        terms = None
        if index_terms:
            if isinstance(live, SearchBlock):
                live = LinkBlock.project(rows, live.children, coverage=live.coverage)
            terms = live.indexed().postings
        labels = _Labels.pack(text, rows, live)
        block = cls(text, labels, live.children, live.coverage, terms)
        if text.size_bytes >= max(16 * 1024, 128 * len(text.keys)):
            packed = PackedText.pack(text)
            if packed.size_bytes < text.size_bytes:
                return replace(block, text=packed)
        return block
