"""Lossless, process-local ranking inputs shared by both owner discovery paths."""
from __future__ import annotations

from array import array
from dataclasses import dataclass, field
import json
from sys import getsizeof
import zlib

from .history_links import LinkBlock, PackedLinks, VectorCoverage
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

    def expand(self, block: SearchBlock) -> LinkBlock:
        text = block.text
        times = memoryview(self.times).cast("d")
        extras = iter(json.loads(zlib.decompress(self.overrides).decode("utf-8", "surrogatepass")))
        extra = next(extras, None)
        records = []
        for i, key in enumerate(text.keys):
            if extra and extra[0] == i:
                _, label, ref, source, page = extra
                records.append(LinkInput(key, times[i], label, (ref[0], ref[1]) if ref else None, source, page, 0))
                extra = next(extras, None)
            else:
                records.append(LinkInput(key, times[i], text.documents[text.codes[i]][1:], None, None, False, 0))
        return LinkBlock(records, None, block.children, block.coverage)


@dataclass(frozen=True, slots=True)
class StoredBlock:
    """One immutable projection per occurrence order. Only coverage is revision-dependent."""

    text: PackedText | TextSegment
    labels: _Labels | PackedLinks
    children: HistoryChildren
    coverage: VectorCoverage

    @property
    def size(self) -> int:
        return self.text.size_bytes + self.labels.size + getsizeof(self.children.counts) + 256

    def expand(self, links: bool) -> LiveBlock:
        if links and isinstance(self.labels, PackedLinks):
            return self.labels.expand()
        text = self.text.expand() if isinstance(self.text, PackedText) else self.text
        block = SearchBlock(text, self.children, self.coverage)
        if not links:
            return block
        assert isinstance(self.labels, _Labels)
        return self.labels.expand(block)

    def indexed(self) -> StoredBlock:
        if isinstance(self.labels, PackedLinks):
            return self
        links = self.expand(True)
        assert isinstance(links, LinkBlock)
        return StoredBlock(self.text, links.indexed().pack(), self.children, self.coverage)

    @classmethod
    def pack(cls, rows: list[Event], live: LiveBlock, *, index_terms: bool) -> StoredBlock:
        text = live.text if isinstance(live, SearchBlock) else TextSegment.build(rows)
        labels: _Labels | PackedLinks
        if index_terms:
            links = live if isinstance(live, LinkBlock) else LinkBlock.project(rows, live.children, coverage=live.coverage)
            labels = links.indexed().pack()
        else:
            labels = _Labels.pack(text, rows, live)
        if text.size_bytes >= max(16 * 1024, 128 * len(text.keys)):
            packed = PackedText.pack(text)
            if packed.size_bytes < text.size_bytes:
                return cls(packed, labels, live.children, live.coverage)
        return cls(text, labels, live.children, live.coverage)
