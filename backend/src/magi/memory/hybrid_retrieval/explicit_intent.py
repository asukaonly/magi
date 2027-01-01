"""Literal boundaries for transcript lookups and evidence of proposed time ranges."""

from __future__ import annotations

import re
from magi.events.literals import QUOTED

from .query_temporal import ROLLING_UNIT_SECONDS, QueryTemporalJudgment

_QUOTES = re.compile(rf"{QUOTED.pattern}|《[^》\n]*》")
_NEGATED = re.compile(
    r"\b(?:not|never|don['’]t|do not|without|excluding|except|ignore)\b[^,;.!?，；。！？]*?"
    r"(?=\b(?:but|instead)\b|[,;.!?，；。！？]|$)"
    r"|(?:不要|不用|不需要|无需|不必|并非|没(?:有)?(?:在)?问|别看|不包括|排除|不是|而非)[^,;.!?，；。！？]*?(?=而是|改为|[,;.!?，；。！？]|$)",
    re.I,
)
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


def unquoted_text(text: str) -> str:
    """Keep corrections and cancellations visible when reading candidate evidence."""
    return _QUOTES.sub(_spaces, text)


def visible_request(query: str) -> str:
    """Mask literal spans and rejected clauses without moving the other characters."""
    return _NEGATED.sub(_spaces, unquoted_text(query))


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
