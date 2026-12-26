"""Compare explicit calendar constraints with an already registered instant."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone, tzinfo
from zoneinfo import ZoneInfo

from .action_binding import ActionReceipt

_ZONE = re.compile(
    r"北京时间|中国时间|日本时间|东京时间|上海时间|\b(?:UTC|GMT)(?:[+-]\d{1,2}(?::?\d{2})?)?"
    r"|(?:Asia|America|Europe|Australia|Africa|Pacific|Atlantic|Indian)/[a-zA-Z_/-]+", re.I,
)
_NAMED = {"北京时间": "Asia/Shanghai", "中国时间": "Asia/Shanghai", "上海时间": "Asia/Shanghai",
          "日本时间": "Asia/Tokyo", "东京时间": "Asia/Tokyo"}
_DATE = re.compile(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号]|(\d{4})-(\d{1,2})-(\d{1,2})")
_RELATIVE = re.compile(r"大后天|后天|明天|明早|明晚|今天|今晚|today|tomorrow|tonight", re.I)
_DAYS = {"大后天": 3, "后天": 2, "明天": 1, "明早": 1, "明晚": 1, "tomorrow": 1}
_CLOCK = re.compile(
    r"(?P<period>上午|下午|早上|中午|晚上|明早|明晚|今晚|凌晨)?\s*"
    r"(?:(?P<h>\d{1,2}|[零一二两三四五六七八九十]{1,3})[点时](?P<m>半|\d{1,2}|[零一二三四五六七八九十]{1,3})?分?"
    r"|(?P<time>\d{1,2}):(?P<minutes>\d{2})(?::(?P<seconds>\d{2}))?(?:\s*(?P<ampm>am|pm)\b)?"
    r"|(?P<hour>\d{1,2})\s*(?P<suffix>am|pm)\b)", re.I,
)
_DURATION = re.compile(r"(?:in\s+)?(\d{1,4})\s*(minutes?|hours?|分钟后|小时后)", re.I)


def _timezone(name: str) -> tzinfo:
    if name.startswith(("+", "-")) or name.upper().startswith(("UTC", "GMT")):
        offset = re.sub("UTC|GMT|:", "", name.upper()) or "+0"
        parts = offset[1:]
        hours, minutes = (int(parts[:-2]), int(parts[-2:])) if len(parts) > 2 else (int(parts), 0)
        if minutes > 59:
            raise ValueError("Invalid timezone minutes")
        return timezone(timedelta(hours=hours, minutes=minutes) * (-1 if offset[0] == "-" else 1))
    return ZoneInfo(_NAMED.get(name, name))


def _number(value: str) -> int:
    if not value:
        return 0
    if value.isdecimal():
        return int(value)
    if value == "半":
        return 30
    value = value.replace("两", "二")
    if "十" in value:
        a, b = value.split("十", 1)
        return (_number(a) if a else 1) * 10 + _number(b)
    return int("".join(str("零一二三四五六七八九".index(ch)) for ch in value))


def _clock_matches(match: re.Match[str], date: datetime) -> bool:
    hour = _number(match["h"] or match["time"] or match["hour"])
    minute = _number(match["m"] or match["minutes"])
    period = (match["period"] or match["ampm"] or match["suffix"] or "").lower()
    if period in {"pm", "下午", "明晚", "今晚", "晚上", "中午"} and hour < 12:
        hour += 12
    elif period in {"am", "凌晨"} and hour == 12:
        hour = 0
    return hour == date.hour and minute == date.minute and (
        not match["seconds"] or int(match["seconds"]) == date.second
    )


def replace_time_constraints(previous: str, correction: str) -> str:
    """Replace only explicitly revised calendar fields, retaining other constraints."""
    if _DATE.search(correction) or _RELATIVE.search(correction):
        previous = _RELATIVE.sub("", _DATE.sub("", previous))
    if _ZONE.search(correction):
        previous = _ZONE.sub("", previous)
    if _CLOCK.search(correction):
        previous = _CLOCK.sub("", previous)
    return f"{previous} {correction}"


def matches_time(
    text: str, receipt: ActionReceipt, *, reference: float, client_zone: str = "",
) -> bool:
    """An explicit zone takes precedence over a verified client zone."""
    if receipt.instant is None or not receipt.zone:
        return False
    try:
        registered = datetime.fromtimestamp(receipt.instant, _timezone(receipt.zone))
        zone = _ZONE.search(text)
        stamp_offset = re.search(r"(?<=\d)[+-]\d{2}:\d{2}", text)
        zone_name = zone[0] if zone else stamp_offset[0] if stamp_offset else client_zone or receipt.zone
        local = registered.astimezone(_timezone(zone_name))
        if registered.utcoffset() != local.utcoffset():
            return False
        if "/" in receipt.zone and "/" in _NAMED.get(zone_name, zone_name):
            if receipt.zone != _NAMED.get(zone_name, zone_name):
                return False
        for value in _DATE.finditer(text):
            year, month, day = value.groups()[:3] if value[2] else value.groups()[3:]
            if (int(year or local.year), int(month), int(day)) != (local.year, local.month, local.day):
                return False
        now = datetime.fromtimestamp(reference, local.tzinfo)
        for day in _RELATIVE.findall(text.lower()):
            if now.date() + timedelta(days=_DAYS.get(day, 0)) != local.date():
                return False
        for count, unit in _DURATION.findall(text.lower()):
            seconds = int(count) * (3600 if unit.startswith(("hour", "小时")) else 60)
            if abs(receipt.instant - reference - seconds) >= 60:
                return False
        clock_text = re.sub(r"(?<=\d)[+-]\d{2}:\d{2}", "", _ZONE.sub("", text))
        return all(_clock_matches(m, local) for m in _CLOCK.finditer(clock_text))
    except (ValueError, OverflowError, OSError, KeyError):
        return False
