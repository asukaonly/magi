"""Immutable, query-independent text features of a bounded, authorized batch."""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from itertools import pairwise
import json
from sys import getsizeof
import zlib

import numpy as np

from .history_objects import object_ref, page_scope
from .history_signals import label
from .l2.experiences.curation import digest
from .personal_history import Event, _title
from .source_recall import recall_profile


def document_text(event: Event) -> str:
    """Use exactly the same character stream for direct and indexed ranking."""
    content: str = event["content"]
    return (_title(event) + "\n" + content).casefold()


def repeat_identities(event: Event) -> tuple[str, ...]:
    """Keep only digests of stable object and source-scoped title identities."""
    if not recall_profile(event):
        return ()
    ref = object_ref(event)
    identities: list[tuple[str, ...]] = [ref] if ref else []
    if (scope := page_scope(event)) and (title := label(event)):
        identities.append((*scope, title))
    return tuple(digest(identity) for identity in identities)


# Each bigram selects one compact posting bitmap. Bucket collisions and pairs
# crossing document boundaries can only add candidates. The original matcher
# verifies every candidate against a single case-folded document.
_BUCKETS = 512
_MULTIPLIER = 257
_MAX_INDEX_CHARS = 1 << 20


def _postings(documents: tuple[str, ...]) -> bytes:
    if len(documents) < 16 or sum(map(len, documents)) > _MAX_INDEX_CHARS:
        return b""
    # Every code point, including non-BMP characters, occupies one element.
    points = np.frombuffer("".join(documents).encode("utf-32-le", "surrogatepass"), dtype="<u4")
    buckets = (points[:-1] * _MULTIPLIER + points[1:]) % _BUCKETS
    owners = np.repeat(np.arange(len(documents)), list(map(len, documents)))
    table = np.zeros((_BUCKETS, len(documents)), dtype=np.uint8)
    table[buckets, owners[:-1]] = 1
    return np.packbits(table, axis=1, bitorder="little").tobytes()


@dataclass(frozen=True, slots=True, repr=False)
class TextSegment:
    """Store each distinct folded document once and preserve all occurrences in scan order."""

    keys: tuple[str, ...]
    identities: tuple[tuple[str, ...], ...]
    documents: tuple[str, ...]
    codes: tuple[int, ...]
    frequency: tuple[int, ...]
    length: int
    size_bytes: int
    _postings: bytes

    @classmethod
    def build(cls, rows: list[Event]) -> TextSegment:
        """Build only from eligible rows. Keep no events, metadata or original titles."""
        return cls._pack(
            (row["event_id"], repeat_identities(row), document_text(row)) for row in rows
        )

    @classmethod
    def _pack(cls, entries: Iterable[tuple[str, tuple[str, ...], str]]) -> TextSegment:
        keys: list[str] = []
        identities: list[tuple[str, ...]] = []
        codes: list[int] = []
        frequencies: list[int] = []
        dictionary: dict[str, int] = {}
        length = 0
        size = 256  # Instance, scalar fields and the shared empty identity tuple.
        for key, refs, text in entries:
            keys.append(key)
            identities.append(refs)
            length += len(text)
            code = dictionary.setdefault(text, len(dictionary))
            codes.append(code)
            if code == len(frequencies):
                frequencies.append(0)
                size += getsizeof(text) + getsizeof(code)
            frequencies[code] += 1
            size += getsizeof(key)
            if refs:
                size += getsizeof(refs) + sum(map(getsizeof, refs))
        documents = tuple(dictionary)
        postings = _postings(documents)
        columns = (tuple(keys), tuple(identities), documents, tuple(codes), tuple(frequencies))
        size += sum(map(getsizeof, columns)) + sum(map(getsizeof, frequencies)) + getsizeof(postings)
        return cls(*columns, length, size, postings)

    def subset(self, indices: Sequence[int]) -> TextSegment:
        """Rebuild exact lengths and postings for the selected occurrence order."""
        return self._pack(
            (self.keys[i], self.identities[i], self.documents[self.codes[i]]) for i in indices
        )

    def occurrences(self) -> Iterator[tuple[str, str]]:
        return zip(self.keys, map(self.documents.__getitem__, self.codes), strict=True)

    def candidates(self, needles: Iterable[str]) -> Iterator[int]:
        """Return every possible literal or token hit, including short-query fallbacks."""
        if not self._postings:
            yield from range(len(self.documents))
            return
        width = (len(self.documents) + 7) // 8
        all_codes = (1 << len(self.documents)) - 1
        found = 0
        for needle in needles:
            mask = all_codes
            for left, right in pairwise(needle):
                offset = (ord(left) * _MULTIPLIER + ord(right)) % _BUCKETS * width
                mask &= int.from_bytes(self._postings[offset:offset + width], "little")
                if not mask:
                    break
            found |= mask
            if found == all_codes:
                yield from range(len(self.documents))
                return
        while found:
            bit = found & -found
            yield bit.bit_length() - 1
            found ^= bit


@dataclass(frozen=True, slots=True, repr=False)
class PackedText:
    """Lossless, process-local representation for batches with many distinct documents."""

    columns: bytes
    postings: bytes
    length: int
    expanded_size: int

    @property
    def size_bytes(self) -> int:
        return getsizeof(self.columns) + getsizeof(self.postings) + 256

    @classmethod
    def pack(cls, text: TextSegment) -> PackedText:
        columns = (text.keys, text.identities, text.documents, text.codes, text.frequency)
        encoded = json.dumps(columns, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass")
        return cls(zlib.compress(encoded, 1), zlib.compress(text._postings, 1), text.length, text.size_bytes)

    def _columns(self) -> tuple[list[str], list[list[str]], list[str], list[int], list[int]]:
        payload = zlib.decompress(self.columns).decode("utf-8", "surrogatepass")
        keys, refs, documents, codes, frequency = json.loads(payload)
        return keys, refs, documents, codes, frequency

    def occurrences(self) -> Iterator[tuple[str, str]]:
        """Read ordered labels without expanding text postings or rebuilding identity tuples."""
        keys, _, documents, codes, _ = self._columns()
        return zip(keys, map(documents.__getitem__, codes), strict=True)

    def expand(self) -> TextSegment:
        keys, refs, documents, codes, frequency = self._columns()
        return TextSegment(
            tuple(keys), tuple(map(tuple, refs)), tuple(documents), tuple(codes), tuple(frequency),
            self.length, self.expanded_size, zlib.decompress(self.postings),
        )
