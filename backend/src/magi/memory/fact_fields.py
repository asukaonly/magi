"""Recognize the detail sought by a factual question and its local evidence."""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestedField:
    name: str
    question: re.Pattern[str]
    value: re.Pattern[str]

    @property
    def literal_only(self) -> bool:
        """These formats by themselves identify a value, not its owner."""
        return self.name in {"money", "email", "identifier", "color"}

    def subject_text(self, text: str) -> str:
        """Exclude literal values from subject matching while keeping identifier labels."""
        if not self.literal_only:
            return text

        def label(match: re.Match[str]) -> str:
            if self.name == "identifier" and match.lastindex:
                return text[match.start():match.start(match.lastindex)] + " "
            return " "

        return self.value.sub(label, text)

    def accepts_literal(self, quote: str, value: str) -> bool:
        """Verify the selected span itself. Another typed value nearby is not a witness."""
        if self.name in {"money", "email"}:
            return any(match[0] == value for match in self.value.finditer(quote))
        if self.name == "identifier":
            return any(value in match.groups() for match in self.value.finditer(quote))
        if self.name == "time":
            return self.value.search(value) is not None
        if self.name in {"above", "below", "origin", "color", "temperature"}:
            return any(value in match[0] or match[0] in value for match in self.value.finditer(quote))
        return True


# Preserve the direction of spatial questions. Seeing a place alone is ambiguous.
_BELOW = RequestedField(
    "below",
    re.compile(r"\b(?:under|below|beneath) (?:which|what)\b|哪.{0,10}(?:下方|下面|底下)", re.I),
    re.compile(r"\b(?:below|under|beneath)\s+[\w-]+|[\w-]+(?:下方|下面|底下)", re.I),
)
_ABOVE = RequestedField(
    "above",
    re.compile(r"\b(?:above|over) (?:which|what)\b|哪.{0,10}(?:上方|上面)", re.I),
    re.compile(r"\b(?:above|over)\s+[\w-]+|[\w-]+(?:上方|上面)", re.I),
)
_ORIGIN = RequestedField(
    "origin",
    re.compile(r"从哪|\bwhere\b.{0,100}\bfrom\b", re.I),
    re.compile(r"从[^，。？\s]{1,32}(?:起飞|乘|出发|启程|发车|始发|上车|登车|登船|开出)|\bfrom\s+\w+", re.I),
)
_LOCATION = RequestedField(
    "place",
    re.compile(r"\bwhere\b|哪个(?:地方|地点|场地|场馆)|在哪|哪里|哪儿|地点|哪家", re.I),
    re.compile(
        r"\b(?:at|in|inside|outside|near|beside|behind)\s+"
        r"(?!(?:[0-9]+(?:[:.][0-9]+)?|noon|midnight|be|do)\b)[^\W\d_][\w-]*"
        r"|(?:地点|场地|地址|会场|教室|房间|场馆|站点|集合点)\s*(?:[:：]|为|是)\s*\w+"
        r"|(?:在|位于|约在|到)(?!了|哪|[\d年月日])[^，。\s]{2,32}", re.I,
    ),
)
_DATE = RequestedField(
    "time",
    re.compile(r"\b(?:when|what (?:time|day|date)|which (?:day|date))\b|何时|哪天|几号|几点|几时|什么时候", re.I),
    re.compile(
        r"\b(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
        r"january|february|march|april|may|june|july|august|september|october|november|december)\b"
        r"|\b(?:[12]\d{3}|\d{1,2}[:/-]\d{1,2}|\d{1,2}\s*(?:am|pm))\b"
        r"|[\d一二三四五六七八九十两]+(?:年|月|日|号|点|时)|(?:星期|周)[一二三四五六日天]", re.I,
    ),
)
_METHOD = RequestedField(
    "method",
    re.compile(r"怎么(?:样)?|怎样|如何|\bhow (?:to|do|did|can|should|could)\b", re.I),
    re.compile(
        r"(?:需要|通过|应该|方法是|可以|要看|要用|首先|步骤|依据|取决于|利用)\w+"
        r"|\b(?:by|using|use|check|look for|need to|should|must|steps? to)\s+\w+", re.I,
    ),
)
_ACCESS_CODE = re.compile(
    r"\b(?:access|pickup|entry|locker|parcel|postal|door|confirmation|tracking|verification|security) code\b", re.I,
)
_IDENTIFIER = RequestedField(
    "identifier",
    re.compile(r"编号|号码|单号|序列号|取件码|验证码|邮编|\b(?:number|identifier|code)\b(?! of)", re.I),
    re.compile(
        r"(?:编号|号码|单号|序列号|取件码|验证码|邮编|号)(?:是|为|写作|[:：=])?\s*([a-z0-9][a-z0-9-]*\d[a-z0-9-]*)"
        r"|\b(?:number|identifier|code|item|serial|no\.?)\s*(?:is|was|[:=#])?\s*"
        r"(?=[a-z0-9-]*\d)([a-z0-9-]+)\b", re.I,
    ),
)
_COLOR = RequestedField(
    "color",
    re.compile(r"什么颜色|哪种颜色|颜色是|何种颜色|\bcolou?r\b", re.I),
    re.compile(
        r"(?:颜色|色调)\s*(?:是|为|[:：=])\s*[\w]{1,12}色|[红橙黄绿蓝紫白黑灰棕粉金银褐青]色"
        r"|\b(?:red|orange|yellow|green|blue|purple|white|black|grey|gray|brown|pink|teal|violet|silver|gold)\b",
        re.I,
    ),
)
# Typed details constrain what can be cited. They do not select sources,
# identify a particular transaction, or grant permission to use a recipient.
_AMOUNT = r"(?:\d+(?:,\d{3})*(?:\.\d+)?|[零一二三四五六七八九十百千万两]+)"
_CURRENCY = r"(?:USD|EUR|GBP|CNY|RMB|JPY|HKD|CAD|AUD|人民币|美元|欧元|英镑|日元|港元)"
_MONEY = RequestedField(
    "money",
    re.compile(
        r"多少钱|金额|单价|价格|费用|价钱|\b(?:price|fee|cost|fare|invoice amount|amount paid)\b"
        r"|\bhow much\b.{0,48}\b(?:spend|pay|paid|spent|charge|charged)\b", re.I,
    ),
    re.compile(
        rf"(?:[$¥￥€£]|{_CURRENCY})\s*{_AMOUNT}|{_AMOUNT}\s*(?:{_CURRENCY}|元|块钱|dollars?|euros?|pounds?|yuan)", re.I,
    ),
)
_EMAIL = RequestedField(
    "email",
    re.compile(r"邮箱(?:地址)?|电子邮件地址|\be-?mail address\b", re.I),
    re.compile(r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.I),
)
_FIELDS = (_BELOW, _ABOVE, _ORIGIN, _IDENTIFIER, _COLOR, _LOCATION, _DATE, _MONEY, _EMAIL, _METHOD)


def named_reading_field(query: str) -> RequestedField | None:
    """Require the same measured property, including its medium, and an actual value."""
    for pattern in (
        r"\bair temperature\b|空气温度|气温",
        r"\bwater temperature\b|水温",
        r"\btemperature\b|温度",
    ):
        if re.search(pattern, query, re.I):
            return RequestedField(
                "temperature", re.compile(pattern, re.I),
                re.compile(
                    rf"(?:{pattern})\s*(?:was|is|of|read|measured|recorded|为|是|测得|记录为|[:：=])?"
                    r"\s*(?:at\s+)?[+−-]?(?:\d+(?:\.\d+)?(?![\d:/-])|[一二三四五六七八九十百]+度)", re.I,
                ),
            )
    return None


def requested_field(query: str) -> RequestedField | None:
    """Recognize a supported field without inferring source scope or dates."""
    for field in _FIELDS:
        match = field.question.search(query)
        if not match:
            continue
        if field is _IDENTIFIER and match[0].casefold() == "code" and not _ACCESS_CODE.search(query):
            continue
        return field
    return None


# Plan and occurrence are separate claims. Bind the relevant action to its value.
_SCHEDULE = re.compile(
    r"\b(?:supposed to|scheduled?|arranged?|appointment|booking|reservation|planned)\b"
    r"|预约|预定|预订|安排|约好|计划", re.I,
)
_ATTENDED = re.compile(
    r"\b(?:attend(?:ed)?|visit(?:ed)?|went to|checked into|participated in)\b|参加了|去过|出席|到访", re.I,
)


def requested_event(query: str) -> re.Pattern[str] | None:
    """Constrain an explicit event, even when a background record has the same subject."""
    if _ATTENDED.search(query):
        return _ATTENDED
    if _SCHEDULE.search(query):
        return _SCHEDULE
    return None
