"""Recognize explicit record queries while preserving quoted or rejected instructions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import pairwise

from .recorded_value import recorded_value
from .query_temporal import ROLLING_UNIT_SECONDS, QueryTemporalJudgment
from .recall_shape import RecallDomain, RecallOperation, RecallShape, parse_recall_shape

_QUOTES = re.compile(
    r""""[^"\n]*"|(?<!\w)'[^'\n]+'(?!\w)|“[^”\n]*”|‘[^’\n]*’|《[^》\n]*》|「[^」\n]*」|『[^』\n]*』"""
)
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
_LATEST_GROUP = re.compile(
    r"(?:latest|most recent|最新)\s*的?\s*(?:\d+|[一二两三四五六七八九十百]+\s*(?:条|次|份|个|笔|组)|"
    r"(?:two|three|four|five|six|seven|eight|nine|ten|few|several)\b)", re.I,
)
_WINDOW = re.compile(
    r"\b(?:last|past)\s+(?P<en>[0-9]{1,5}|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?P<unit>days?|weeks?)\b"
    r"|(?:最近|过去|近)\s*(?P<zh>[0-9]{1,5}|[一二两三四五六七八九十])\s*(?P<zh_unit>天|周|个?星期)",
    re.I,
)
_LATEST = re.compile(r"\b(?:latest|most recently|most recent)\b|最近一次|最新", re.I)
_LAST_RECORD = re.compile(
    r"\blast (?:[\w-]+ ){0,4}(?:recorded|observed|measured)\b|(?:最后一次|上一次|上次)(?:记录|测量|测得|观测)", re.I,
)
_COUNT = re.compile(
    r"\b(?:how many|how often|number of)\b|(?:^|[,;]\s*)count\b|多少次|几个|几次|几笔|多少(?:首|张|封|条|个)|统计数量",
    re.I,
)
# A date or operation alone cannot decide these questions' scope, constraints or answer type.
_COMPLEX = re.compile(
    r"\b(?:why|compare|compared|versus|difference|before|after|since|until|older|ago|yesterday|today|"
    r"tomorrow|between|if|whether|recommend|prefer\w*|favorite|summary|summarize|on average|"
    r"distinct|unique|different|colleague|coworker|neighbor|boss|friend|live|unread|reply|replied|attachment\w*|hours?|minutes?|miles?|kilometers?|percent)\b"
    r"|\b(?:this|next|last)\s+(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|week|month|year)\b"
    r"|\b(?:19|20)\d{2}\b|比较|对比|还是|不同|同事|朋友|老板|邻居|之前|以后|截至|如果|为什么|原因|推荐|喜欢|偏好|总结|平均|未读|附件|回复|公里|小时|昨天|今天|上周|上月|去年",
    re.I,
)
_DOMAINS: tuple[tuple[RecallDomain, re.Pattern[str]], ...] = (
    (
        "music",
        re.compile(
            r"\b(?:songs?|tracks?|music|listened|listening)\b|歌曲|首歌|听歌|听了|听过|听的是|音乐|播放",
            re.I,
        ),
    ),
    ("browser", re.compile(r"\b(?:websites?|webpages?|browser|browsed)\b|浏览|网页|网站", re.I)),
    ("photo", re.compile(r"\b(?:photos?|pictures?)\b|照片|相片", re.I)),
    ("notes", re.compile(r"\b(?:notes?|notebooks?)\b|笔记", re.I)),
    ("mail", re.compile(r"\b(?:emails?|mail|gmail|outlook)\b|邮件|邮箱", re.I)),
    ("calendar", re.compile(r"\b(?:calendar|appointments?)\b|日历|日程", re.I)),
)
# Named property questions need the semantic frame that links aliases and subjects.
_NAMED_OBSERVATION = re.compile(
    r"\b(?:recorded|observed|measured)\s+(?:at|for|by|from|in|on)\b|"
    r"\b(?:of|for|at)\s+(?:the\s+)?[A-Z][a-z]+|"
    r"^(?!我|最近|最新|请|查询|查找|显示)[\u3400-\u9fff]{1,24}(?:最近一次|最新)"
)
_LITERAL_LOOKUP = re.compile(
    r"\b(?:find|search|look up|titled|named)\b|查找|检索|搜索|名为|题为", re.I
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


@dataclass(frozen=True)
class ExplicitIntent:
    mode: str
    shape: RecallShape
    temporal: QueryTemporalJudgment | None


def explicit_record_intent(query: str) -> ExplicitIntent | None:
    """Recognize a single direct operation and, optionally, one fixed-duration interval."""
    if not query.strip() or len(query) > 500:
        return None
    active = visible_request(query)
    if _COMPLEX.search(active):
        return None
    windows = list(_WINDOW.finditer(active))
    if len(windows) > 1:
        return None
    temporal = None
    if windows:
        window = windows[0]
        number = window["en"] or window["zh"]
        count = int(number) if number.isdecimal() else _NUMBER_WORDS[number.casefold()]
        if not 1 <= count <= 10000:
            return None
        temporal = QueryTemporalJudgment(
            kind="rolling_window",
            raw_expression=window.group(),
            unit="day"
            if (window["unit"] or window["zh_unit"]).casefold() in {"day", "days", "天"}
            else "week",
            count=count,
        )
    value = recorded_value(active) if not _QUOTES.search(query) and not _NEGATED.search(query) else None
    latest, count_requested = bool(_LATEST.search(active) or value), bool(_COUNT.search(active))
    if latest and (count_requested or _LATEST_GROUP.search(active)):
        return None
    literals = _QUOTES.findall(query)
    if not (temporal or latest or count_requested or (literals and _LITERAL_LOOKUP.search(active))):
        return None
    domains = [name for name, pattern in _DOMAINS if pattern.search(active)]
    if latest and not value and not domains and _NAMED_OBSERVATION.search(active):
        return None
    # Live mail and calendar tools also need provider, account, freshness and field semantics.
    if len(domains) > 1 or any(name in {"mail", "calendar"} for name in domains):
        return None
    # Excluding an artist or other subject needs semantic refinement. A rejected
    # lookup operation or time filter can be masked when the user asks for another.
    if any(
        not (
            _COUNT.search(clause)
            or _LATEST.search(clause)
            or _WINDOW.search(clause)
            or re.search(r"\bcount\b|计数|统计", clause, re.I)
        )
        for clause in _NEGATED.findall(_QUOTES.sub(" ", query))
    ):
        return None

    subject = _WINDOW.sub("", _LATEST.sub("", _COUNT.sub("", active)))
    if not literals and not re.search(r"[a-zA-Z\u3400-\u9fff]", subject):
        return None
    operation: RecallOperation = "search"
    if latest:
        operation = "latest_observation"
    elif count_requested:
        operation = "count"
    mode = "exact_fact" if latest or (temporal is None and not count_requested) else "event_stream"
    shape = parse_recall_shape(
        {"operation": operation, "domain_hint": domains[0] if domains else "unknown"}
    )
    return ExplicitIntent(mode=mode, shape=shape, temporal=temporal)


def rejected_operation(query: str, operation: str) -> bool:
    """Reject model-selected cues found exclusively in a title or negative clause."""
    cue = {"count": _COUNT, "latest_observation": _LATEST}.get(operation)
    return bool(cue and cue.search(query) and not cue.search(visible_request(query)))


def supports_latest_observation(query: str, evidence: object) -> bool:
    """A browse term alone cannot establish a request for a latest reading.

    Preserve explicit requests even when a model omits its rationale. For
    other phrasings ask for distinct verbatim spans in the active request.
    No model-authored text is used as a subject or search constraint.
    """
    active = visible_request(query)
    if _LATEST.search(active) or _LAST_RECORD.search(active):
        return True
    if not isinstance(evidence, dict):
        return False
    spans: list[tuple[int, int]] = []
    for key in ("subject", "property", "recency"):
        phrase = evidence.get(key)
        if not isinstance(phrase, str) or not phrase.strip():
            return False
        phrase = phrase.strip()
        start = active.find(phrase)
        if start < 0:
            return False
        spans.append((start, start + len(phrase)))
    spans.sort()
    return all(end <= next_start for (_, end), (next_start, _) in pairwise(spans))


def asks_for_last_record(query: str, *, browse_originals: bool = False) -> bool:
    """Recognize explicit recorded values when semantic routing only selected search."""
    if len(query) > 256 or _QUOTES.search(query) or _NEGATED.search(query) or _COMPLEX.search(query):
        return False
    if _COUNT.search(query) or _WINDOW.search(query):
        return False
    if _LAST_RECORD.search(query):
        return True
    # A named property still needs classifier routing, even when recency is explicit.
    return bool(
        browse_originals and _NAMED_OBSERVATION.search(query) and len(_LATEST.findall(query)) == 1
        and not _LATEST_GROUP.search(query)
    )
