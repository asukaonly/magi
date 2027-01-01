"""Exact spans of model-selected values. No inference from the user's question."""

from __future__ import annotations

import re
from collections.abc import Iterator

_NUMBER = r"(?:\d+(?:,\d{3})*(?:\.\d+)?|[零一二三四五六七八九十百千万两]+)"
_CURRENCY = r"(?:USD|EUR|GBP|CNY|RMB|JPY|HKD|CAD|AUD|人民币|美元|欧元|英镑|日元|港元)"
_MONEY = re.compile(
    rf"(?:[$¥￥€£]|{_CURRENCY})\s*{_NUMBER}|{_NUMBER}\s*(?:{_CURRENCY}|元|块钱|dollars?|euros?|pounds?|yuan)", re.I,
)
_EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.I)
_TIME = re.compile(
    r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"january|february|march|april|may|june|july|august|september|october|november|december)\b"
    r"|\b(?:[12]\d{3}|\d{1,2}[:/-]\d{1,2}|\d{1,2}\s*(?:am|pm))\b"
    r"|[\d一二三四五六七八九十百]+(?:年|月|日|号|点|时|分|秒)|(?:星期|周)[一二三四五六日天]", re.I,
)
_IDENTIFIER = re.compile(r"[a-zA-Z0-9]+(?:[._/-][a-zA-Z0-9]+)*")
_TOKEN = re.compile(r"[a-zA-Z0-9]+(?:[._/@+-][a-zA-Z0-9]+|(?<=\d)[,:]\d+)*")
_FORMATS = {"money": _MONEY, "email": _EMAIL, "identifier": _IDENTIFIER}


def original_sentences(text: str) -> Iterator[tuple[int, int]]:
    """Include sentence boundaries so a selected fragment cannot conceal a negation."""
    start = 0
    for match in re.finditer(r"[。？！!?]+|\.(?=\s|$)|\n+|\Z", text):
        segment = text[start:match.end()]
        if segment.strip():
            yield start + len(segment) - len(segment.lstrip()), start + len(segment.rstrip())
        start = match.end()


def literal_span(text: str, value: str, kind: str) -> tuple[int, int, int, int] | None:
    """Bind a complete literal to its only occurrence and the containing sentence."""
    a = text.find(value)
    b = a + len(value)
    if not value or value.strip() != value or len(value) > 240 or a < 0 or text.find(value, a + 1) >= 0:
        return None
    # The declared format cannot make a fragment of a larger literal valid.
    for pattern in (_TOKEN, _EMAIL, _MONEY):
        if any(m.start() < a < m.end() or m.start() < b < m.end() for m in pattern.finditer(text)):
            return None
    if kind == "time":
        if not _TIME.search(value):
            return None
    elif kind != "text":
        pattern = _FORMATS.get(kind)
        if not pattern or not pattern.fullmatch(value):
            return None
    for start, end in original_sentences(text):
        if start <= a < b <= end and end - start <= 480:
            return start, end, a, b
    return None
