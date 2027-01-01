"""Literal boundaries for transcript lookups and evidence of proposed time ranges."""

from __future__ import annotations

import re
from decimal import Decimal

from magi.events.literals import QUOTED
from magi.memory.l2.literal_grounding import parse_integer_literal

ROLLING_UNIT_SECONDS = {"minute": 60, "hour": 3600, "day": 86400, "week": 604800}

_QUOTES = re.compile(rf"{QUOTED.pattern}|《[^》\n]*》")
_NUMBER_WORDS = {word: i for i, word in enumerate("one two three four five six seven eight nine ten".split(), 1)}
_DIGITS = r"\d零〇一二两三四五六七八九十百千"
_DURATION_PART = re.compile(
    rf"(?:(?P<number>(?<![{_DIGITS}.,+\-])(?:\d{{1,5}}\.\d{{1,6}}|[{_DIGITS}]{{1,9}})|半|"
    rf"\b(?:{'|'.join(_NUMBER_WORDS)}|half)(?:\s+an?)?)\s*个?\s*|"
    r"\b(?:last|past|an?)\s+)"
    r"(?:(?P<minute>(?:minutes?|mins?|m)\b|分钟|分鐘)|(?P<hour>(?:hours?|hrs?|h)\b|小时|小時)|"
    r"(?P<day>(?:days?|d)\b|天|日)|(?P<week>(?:weeks?|w)\b|周|週|星期))",
    re.I,
)


def _spaces(match: re.Match[str]) -> str:
    return " " * len(match.group())


def quoted_literals(text: str) -> list[str]:
    """Return user-supplied literals intact, including titles and short identifiers."""
    return list(dict.fromkeys(
        value for match in _QUOTES.finditer(text) if (value := match[0][1:-1].strip())
    ))


def unquoted_text(text: str) -> str:
    """Keep corrections and cancellations visible when reading candidate evidence."""
    return _QUOTES.sub(_spaces, text)


def duration_matches(query: str, expression: str, seconds: int) -> bool:
    """Verify every cited quantity at its original boundaries, before applying a filter."""
    parts = list(_DURATION_PART.finditer(expression))
    total = Decimal(0)
    for part in parts:
        unit = part.lastgroup
        if unit is None:
            return False
        number = (part["number"] or "one").casefold().split()[0]
        if number in {"半", "half"}:
            count = Decimal("0.5")
        elif "." in number:
            count = Decimal(number)
        else:
            value = _NUMBER_WORDS.get(number) or parse_integer_literal(number)
            if value is None:
                return False
            count = Decimal(value)
        total += count * ROLLING_UNIT_SECONDS[unit]
    if seconds <= 0 or total != seconds:
        return False
    # A substring such as "3 days" cannot cite the end of "13 days".
    start = query.find(expression)
    while start >= 0:
        if all(
            (source := _DURATION_PART.match(query, start + part.start())) and source[0] == part[0]
            for part in parts
        ):
            return True
        start = query.find(expression, start + len(expression))
    return False
