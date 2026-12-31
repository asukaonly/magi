"""Compare explicit calendar constraints with an already registered instant."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo


_ZONE = re.compile(
    r"北京时间|中国时间|日本时间|东京时间|上海时间|(?:UTC|GMT)(?:[+-]\d{1,2}(?::?\d{2})?)?"
    r"|(?:Asia|America|Europe|Australia|Africa|Pacific|Atlantic|Indian)/[a-zA-Z_/-]+", re.I,
)
_NAMED = {"北京时间": "Asia/Shanghai", "中国时间": "Asia/Shanghai", "上海时间": "Asia/Shanghai",
          "日本时间": "Asia/Tokyo", "东京时间": "Asia/Tokyo"}
_DATE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]|(\d{4})-(\d{1,2})-(\d{1,2})")
_RELATIVE = re.compile(r"大后天|后天|明天|明早|明晚|今天|今晚|today|tomorrow|tonight", re.I)
_DAYS = {"大后天": 3, "后天": 2, "明天": 1, "明早": 1, "明晚": 1, "tomorrow": 1}
_CLOCK = re.compile(
    r"(?P<period>上午|下午|早上|中午|晚上|明早|明晚|今晚|凌晨)?\s*"
    r"(?:(?P<h>\d{1,2}|[零一二两三四五六七八九十]{1,3})\s*[点时](?P<m>半|\d{1,2}|[零一二三四五六七八九十]{1,3})?分?"
    r"|(?P<time>\d{1,2})(?::(?P<minutes>\d{2})(?::(?P<seconds>\d{2}))?|(?=\s*[ap]\.?m\b))"
    r"(?:\s*(?P<ampm>[ap]\.?m)\b)?)", re.I,
)
_AMOUNT = r"(?:\d{1,4}|[零一二两三四五六七八九十]{1,3}|半)"
_MINUTES = r"\s*(?:分钟|minutes?\b)"
_DURATION = re.compile(
    rf"(?P<prefix>过\s*|\b(?:in|after)\s+)?(?P<amount>{_AMOUNT})"
    rf"(?:(?P<hour>\s*个?(?:小时|hours?\b))(?:\s*(?:and\s+)?(?P<rest>{_AMOUNT}){_MINUTES})?|{_MINUTES})"
    r"(?:\s*(?P<suffix>[以之]?后|(?:later|from now)\b))?", re.I,
)
_WEEKDAY = re.compile(
    r"(本|这|下下|下)?(?:周|星期|礼拜)([一二三四五六日天])"
    r"|\b(?:(this|next)\s+)?(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I,
)
_DAYS_EN = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_OFFSET = re.compile(r"(?<=\d)[+-]\d{2}:\d{2}")
_VAGUE = re.compile(
    r"上午|下午|早上|中午|晚上|凌晨|(?:过一?|一)会儿?|晚一点|稍后|过几天|过一阵|每(?:天|周|月|年)|(?:纽约|巴黎|伦敦|美国|当地)时间"
    r"|\b(?:soon|later|shortly|every|daily|weekly|monthly|PST|PDT|EST|EDT|CST)\b", re.I,
)


def _timezone(name: str) -> tzinfo:
    if name.startswith(("+", "-")) or name.upper().startswith(("UTC", "GMT")):
        offset = re.sub("UTC|GMT|:", "", name.upper()) or "+0"
        parts = offset[1:]
        hours, minutes = (int(parts[:-2]), int(parts[-2:])) if len(parts) > 2 else (int(parts), 0)
        if minutes > 59:
            raise ValueError("Invalid timezone minutes")
        return timezone(timedelta(hours=hours, minutes=minutes) * (-1 if offset[0] == "-" else 1))
    return ZoneInfo(_NAMED.get(name, name))


def _number(value: str | None) -> int:
    if not value:
        return 0
    if value.isdecimal():
        return int(value)
    value = value.replace("两", "二")
    if "十" in value:
        a, b = value.split("十", 1)
        return (_number(a) if a else 1) * 10 + _number(b)
    return int("".join(str("零一二三四五六七八九".index(ch)) for ch in value))


def _duration(match: re.Match[str]) -> int:
    scale = 3600 if match["hour"] else 60
    seconds = scale // 2 if match["amount"] == "半" else _number(match["amount"]) * scale
    return seconds + (30 if match["rest"] == "半" else _number(match["rest"]) * 60)


def _clock(match: re.Match[str]) -> tuple[int, int, int | None]:
    hour = _number(match["h"] or match["time"])
    minute = 30 if match["m"] == "半" else _number(match["m"] or match["minutes"])
    period = (match["period"] or match["ampm"] or "").lower().replace(".", "")
    if period in {"pm", "下午", "明晚", "今晚", "晚上", "中午"} and hour < 12:
        hour += 12
    elif period in {"am", "凌晨"} and hour == 12:
        hour = 0
    return hour, minute, int(match["seconds"]) if match["seconds"] else None


def _weekday(match: re.Match[str]) -> tuple[int, int | None]:
    if match[2]:
        day = "一二三四五六日".index(match[2].replace("天", "日"))
    else:
        day = _DAYS_EN.index(match[4].lower())
    prefix = (match[1] or match[3] or "").lower()
    return day, {"本": 0, "这": 0, "this": 0, "下": 1, "next": 1, "下下": 2}.get(prefix)


@dataclass(frozen=True, slots=True)
class Calendar:
    """Literal constraints. Unspecific intervals cannot certify a particular instant."""

    zones: tuple[str, ...]
    dates: tuple[tuple[int | None, int, int], ...]
    relative: tuple[int, ...]
    weekdays: tuple[tuple[int, int | None], ...]
    durations: tuple[int, ...]
    clocks: tuple[tuple[int, int, int | None], ...]
    unresolved: bool

    @property
    def has_time(self) -> bool:
        return bool(self.dates or self.relative or self.weekdays or self.durations or self.clocks)

    @property
    def has_constraint(self) -> bool:
        return bool(self.zones or self.has_time or self.unresolved)

    @classmethod
    def for_reminder(cls, text: str) -> Calendar:
        """Separate an explicit trigger from dates mentioned in the reminder body."""
        if marker := re.search(r"提醒[我你]|\bto\b", text, re.I):
            head = text[:marker.start()]
            # Only an adjacent delay belongs to the trigger. Other clauses
            # can describe past events or dates inside the future activity.
            context, _, local = head.replace("，", ",").rpartition(",")
            if context and without_calendar(context).strip() and _DURATION.search(local):
                head = local
            trigger = cls.parse(head)
            if trigger.durations or trigger.clocks:
                return trigger
            if delay := _DURATION.match(text[marker.end():].lstrip()):
                if delay["prefix"] or delay["suffix"]:
                    return cls.parse(head + delay[0])
        return cls.parse(text)

    @classmethod
    def parse(cls, text: str) -> Calendar:
        zones = tuple(m[0] for m in _ZONE.finditer(text)) + tuple(_OFFSET.findall(text))
        # A Chinese weekday and hour can be adjacent ("周三十点"). Resolve
        # the day before recognizing numerals in the clock.
        clocks = _WEEKDAY.sub(" ", _DURATION.sub(" ", _OFFSET.sub("", _ZONE.sub("", text))))
        dates: list[tuple[int | None, int, int]] = []
        for value in _DATE.finditer(text):
            year, month, day = value.groups()[:3] if value[2] else value.groups()[3:]
            dates.append((int(year) if year else None, int(month), int(day)))
        return cls(
            zones, tuple(dates), tuple(_DAYS.get(x, 0) for x in _RELATIVE.findall(text.lower())),
            tuple(map(_weekday, _WEEKDAY.finditer(text))),
            tuple(
                _duration(m) for m in _DURATION.finditer(text)
                if m["prefix"] or m["suffix"] or m[0] == text.strip()
            ),
            tuple(map(_clock, _CLOCK.finditer(clocks))), bool(_VAGUE.search(_CLOCK.sub("", clocks))),
        )

    def revise(self, correction: Calendar) -> Calendar:
        """Replace only the specified calendar fields for an explicit correction."""
        day = bool(correction.dates or correction.relative or correction.weekdays)
        if correction.durations or correction.unresolved:
            return correction
        return Calendar(
            correction.zones or self.zones,
            correction.dates if day else self.dates,
            correction.relative if day else self.relative,
            correction.weekdays if day else self.weekdays,
            () if day or correction.clocks else self.durations,
            correction.clocks or self.clocks,
            self.unresolved and not (day or correction.clocks),
        )

    def matches(self, instant: float | None, zone: str, *, reference: float, client_zone: str) -> bool:
        if self.unresolved or instant is None or not zone:
            return False
        try:
            registered = datetime.fromtimestamp(instant, _timezone(zone))
            for name in self.zones or (client_zone or zone,):
                local = registered.astimezone(_timezone(name))
                if self.zones and not zone.startswith(("+", "-")) and registered.utcoffset() != local.utcoffset():
                    return False
                if self.zones and "/" in zone and "/" in _NAMED.get(name, name) and zone != _NAMED.get(name, name):
                    return False
                now = datetime.fromtimestamp(reference, local.tzinfo)
                for year, month, day in self.dates:
                    if (year or local.year, month, day) != (local.year, local.month, local.day):
                        return False
                if any(now.date() + timedelta(days=d) != local.date() for d in self.relative):
                    return False
                for weekday, week in self.weekdays:
                    if local.weekday() != weekday:
                        return False
                    delta = (weekday - now.weekday()) % 7 if week is None else week * 7 + weekday - now.weekday()
                    if week is None and delta == 0 and local < now:
                        delta = 7
                    if now.date() + timedelta(days=delta) != local.date():
                        return False
                if any(abs(instant - reference - seconds) >= 60 for seconds in self.durations):
                    return False
                if any((h, m) != (local.hour, local.minute) or (s is not None and s != local.second)
                       for h, m, s in self.clocks):
                    return False
            return True
        except (ValueError, OverflowError, OSError, KeyError):
            return False


def starts_with_calendar(text: str) -> bool:
    """Identify a leading time or date in an unlabeled reminder detail."""
    return any(pattern.match(text) for pattern in (_ZONE, _DATE, _WEEKDAY, _DURATION, _CLOCK, _RELATIVE))


def without_calendar(text: str) -> str:
    """Mask calendar spans without moving verb or object offsets."""
    for pattern in (_ZONE, _OFFSET, _DATE, _WEEKDAY, _DURATION, _CLOCK, _RELATIVE, _VAGUE):
        text = pattern.sub(lambda match: " " * len(match[0]), text)
    return text
