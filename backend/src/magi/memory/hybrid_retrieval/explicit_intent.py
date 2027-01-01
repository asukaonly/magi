"""Literal boundaries for transcript lookups and evidence of proposed time ranges."""

from __future__ import annotations

import re
from magi.events.literals import QUOTED

from .query_temporal import ROLLING_UNIT_SECONDS, QueryTemporalJudgment

_QUOTES = re.compile(rf"{QUOTED.pattern}|《[^》\n]*》")
_NUMBER_WORDS = {
    word: count
    for words in ("one two three four five six seven eight nine ten", "一 二 三 四 五 六 七 八 九 十")
    for count, word in enumerate(words.split(), 1)
}
_NUMBER_WORDS["两"] = 2
_DURATION_PART = re.compile(
    r"(?:(?P<number>(?<!\d)\d{1,5}(?:\.5)?|[零〇一二两三四五六七八九十百千]{1,9}|半|"
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|half)(?:\s+an?)?)\s*个?\s*|"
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


def supported_browse_time(judgment: QueryTemporalJudgment | None) -> QueryTemporalJudgment | None:
    """Validate the model's quoted duration without extracting a new date from prose."""
    if judgment is None or judgment.kind != "rolling_window":
        return judgment
    total = 0.0
    for part in _DURATION_PART.finditer(judgment.raw_expression or ""):
        unit = part.lastgroup
        if unit is None:
            return None
        number = (part["number"] or "one").casefold().split()[0]
        if number in {"半", "half"}:
            count = 0.5
        elif number[0].isdecimal():
            count = float(number)
        elif number in _NUMBER_WORDS:
            count = _NUMBER_WORDS[number]
        else:
            # Leave compound numerals to the classifier if the cited unit agrees.
            return judgment if unit == judgment.unit else None
        total += count * ROLLING_UNIT_SECONDS[unit]
    expected = (judgment.count or 0) * ROLLING_UNIT_SECONDS.get(judgment.unit or "", 0)
    return judgment if total > 0 and total == expected else None
