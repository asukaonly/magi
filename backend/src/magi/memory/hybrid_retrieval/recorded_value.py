"""Recognize bounded requests for a retained numeric value, never for live state."""
from __future__ import annotations

import math
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from ..privacy_filter import parse_event_metadata

_CODE = re.compile(r"取件(?:密码|码)|(?:还书|快递|取件|储物)柜(?:的)?(?:密码|码)|\b(?:pickup|locker|collection) (?:code|pin)\b", re.I)
_METER = re.compile(r"电表|电力表|\b(?:electric(?:ity)? meter|power gauge)\b", re.I)
_ASK = re.compile(
    r"多少|什么|几度|改[为成到]|现在|最新|最近一次|上次|最后一次"
    r"|\b(?:what|how much|latest|most recent|last recorded)\b", re.I,
)
_OTHER = re.compile(
    r"怎么|哪[里个]|何时|时间|几时|什么时候|有效|是不是|曾经|当时|原来|旧的|最早|更早|不要|不用|不需要|无需|不必|"
    r"实时|所有|历史|几次|明天|[0-9一二三四五六七八九十]+[年月日号周天]|"
    r"\b(?:how to|how many|when|where|which|live|valid|previous|before|old|all|first|not|no|earliest|days?)\b", re.I,
)
_UNCERTAIN = re.compile(
    r"[?？]|不确定|可能|未来|未知|不清楚|忘了|已失效|有误|错误|停用|作废|无效|不是|预计|即将|旧密码|过期"
    r"|\b(?:maybe|probably|unknown|not|never|incorrect|invalid|wrong|expires?|expired|future|will|expected|estimate)\b", re.I,
)
_VALUE = re.compile(
    r"(?:(?:的)?(?:读数)?(?:现在|已经|目前|最新)?(?:改为|改成|变为|更新为|改到|显示)|"
    r"读数|(?:reading\s+)?(?:showed|registered|updated to|changed to)\s+|reading)?"
    r"(?:现在|已经|目前|最新|为|是|有|变成|的读数|[:：=]|\s|\bis|\bwas)*"
    r"(?P<value>[0-9]{1,16}(?:\.[0-9]+)?)(?![0-9年月日号])", re.I,
)
_ZH_MODIFIER = re.compile(
    r"请问|记忆里|记录里|还记得|最近一次|最后一次|现在|最新|这次|上次|(?:我)?记录的?|目前|我的?|的|读数|是多少|是什么"
)
_ZH_OBJECT = re.compile(r"还书柜|归还书籍|取件柜|快递柜|储物柜")
_EN_PLACE = re.compile(r"\b(?:at|for|in|of)\s+(?:the\s+)?([\w -]{1,60})[?. ]*$", re.I)
_EN_LOCATION = re.compile(r"\b(?:at|for|in)\s+([\w -]{1,60}?)(?: the | is | was | showed | registered |[,.]|$)", re.I)


@dataclass(frozen=True)
class RecordedValue:
    field: str
    place: str
    english: bool

    def query_terms(self) -> str:
        if self.field == "code":
            variant = "pickup code locker pin" if self.english else "取件码 取件密码"
        else:
            variant = "power gauge electricity meter" if self.english else "电表 读数"
        return f"{self.place} {variant}".strip()

    def readings(self, text: str) -> set[tuple[str, str]]:
        """Require a value and the correct field in the same statement as its place."""
        field = _CODE if self.field == "code" else _METER
        matches: set[tuple[str, str]] = set()
        for sentence in re.split(r"[。；;\n]|(?<=\.)\s+", text.casefold()):
            subject = field.search(sentence)
            if not subject or _UNCERTAIN.search(sentence):
                continue
            if self.place and ((self.english and not re.search(r"\b" + re.escape(self.place) + r"\b", sentence))
                               or (not self.english and self.place not in sentence)):
                continue
            details = sentence[subject.end():]
            if self.english and self.place:
                details = re.sub(r"\b(?:at|in|for) " + re.escape(self.place) + r"\b", "", details)
            value = _VALUE.match(details.lstrip())
            if not value or field.search(sentence, subject.end()):
                continue
            if self.english:
                place = _EN_LOCATION.search(sentence)
                label = place[1].strip() if place else ""
            else:
                label = _ZH_OBJECT.sub("", _ZH_MODIFIER.sub("", sentence[:subject.start()])).strip()
            matches.add((self.place or label, value["value"]))
        return matches


def recorded_value(query: str) -> RecordedValue | None:
    """Keep complex requests, quoted titles and negative instructions on semantic routing."""
    if re.search(r"[《“\"「『]|\b(?:live|currently valid)\b", query, re.I):
        return None
    if len(query) > 256 or not _ASK.search(query) or _OTHER.search(query):
        return None
    code, meter = _CODE.search(query), _METER.search(query)
    if bool(code) == bool(meter):
        return None
    subject = code or meter
    assert subject is not None
    english = subject[0].isascii()
    if english:
        location = _EN_PLACE.search(query)
        place = location[1].strip().casefold() if location else ""
        if not place:
            prefix = re.sub(r"\b(?:what|was|is|the|my|last|latest|recorded|most recent|current)\b", "", query[:subject.start()], flags=re.I)
            place = prefix.strip().casefold()
    else:
        place = _ZH_OBJECT.sub("", _ZH_MODIFIER.sub("", query[:subject.start()])).strip()
    if len(place) > 60 or (place and not re.fullmatch(r"[\w -]+", place)):
        return None
    return RecordedValue("code" if code else "meter", place.casefold(), english)


def observation_timestamp(event: dict[str, Any]) -> float | None:
    """Use comparable occurrence times only, never modification or ingestion time."""
    timestamp = event.get("timestamp")
    if (not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool) or not math.isfinite(timestamp)
            or timestamp <= 0 or timestamp > time.time()):
        return None
    metadata = parse_event_metadata(event.get("metadata") or event.get("metadata_json"))
    snapshot = metadata.get("activity_snapshot")
    provenance = snapshot.get("provenance") if isinstance(snapshot, dict) else None
    basis = provenance.get("capture_time_source") if isinstance(provenance, dict) else None
    if (str(basis or metadata.get("time_basis")) in {"modified", "file_mtime", "unknown", "imported"}
            or str(metadata.get("time_confidence")) in {"low", "unknown"}):
        return None
    return timestamp


def order_observations(
    value: RecordedValue | None,
    candidates: Iterable[tuple[dict[str, Any], dict[str, Any], str]],
) -> tuple[list[dict[str, Any]], bool]:
    """Rank rows using their original timestamps and only the text visible at this stage.

    Each candidate pairs a row with its source event and visible statement.
    Keep competing readings attached to the event so an ambiguous newest
    record cannot silently promote an older one.
    """
    places: set[str] = set()
    dated: list[tuple[float, dict[str, Any], bool]] = []
    undated = False
    for row, event, text in candidates:
        readings = value.readings(text) if value else set()
        if value and not readings:
            continue
        places.update(place for place, _ in readings)
        timestamp = observation_timestamp(event)
        if timestamp is None:
            undated = True
        else:
            dated.append((timestamp, row, len(readings) > 1))
    dated.sort(key=lambda item: item[0], reverse=True)
    tied = len(dated) > 1 and dated[0][0] == dated[1][0]
    ambiguous = undated or len(places) > 1 or tied or bool(dated and dated[0][2])
    return [row for _, row, _ in dated], ambiguous


def observation_anchor(
    question: str, events: list[dict[str, Any]], trace: dict[str, Any],
) -> dict[str, Any] | None:
    """Protect the most recent comparable event before the answer budget trims candidates."""
    if (trace.get("recall_shape") or {}).get("operation") != "latest_observation":
        return None
    value = recorded_value(question)
    if not value:
        return None
    ordered, ambiguous = order_observations(
        value, ((event, event, str(event.get("content") or "")) for event in events),
    )
    if ambiguous:
        trace["observation_ambiguous"] = True
    if not ordered:
        return None
    anchor = ordered[0]
    trace["observation_anchor_event_id"] = anchor.get("event_id")
    return anchor


# Veto contradictions in a relevance vote. This does not supply an answer
# or restore records dropped by the model or by an access check.
_DIMENSIONS = (
    re.compile(r"\b(?:length|distance|width|height|centimet(?:er|re)s?|met(?:er|re)s?|inches|feet|cm|mm)\b|长度|高度|距离|厘米|毫米", re.I),
    re.compile(r"\b(?:tension|force|newtons?)\b|拉力|张力|牛顿", re.I),
    re.compile(r"\b(?:temperature|thermometer|celsius|fahrenheit)\b|气温|温度|摄氏", re.I),
    re.compile(r"\b(?:mass|weight|kilograms?|pounds?|kg)\b|重量|体重|公斤|千克", re.I),
)
_STATION = re.compile(r"\b(?:at|from|for)\s+(?:the\s+)?([\w -]{1,50}?)\s+(?:station|observatory)\b", re.I)
_ZH_STATION = re.compile(r"^([\u3400-\u9fff]{1,12}?)(?:测站|站|观测站)(?:最新|最近|最后|上次|的)")
_ZH_RECORDED_SUBJECT = re.compile(
    r"^([\w-]{2,24}?)(?:最后一次|最近一次|上次)(?:记录|测量|测得|观测)的(?:高度|长度|宽度|重量|温度|气温|距离)"
)
_MEASURE = re.compile(r"[0-9]|[一二三四五六七八九十百](?:度|厘米|毫米|米|公斤)")


def check_measurements(
    query: str, events: list[dict[str, Any]], selected: list[dict[str, Any]], trace: dict[str, Any],
) -> list[dict[str, Any]]:
    """Reject other stations or incompatible units and retain uncertainty about omitted updates."""
    if (trace.get("recall_shape") or {}).get("operation") != "latest_observation" or not selected or _METER.search(query):
        return selected
    dimensions = [pattern for pattern in _DIMENSIONS if pattern.search(query)]
    if len(dimensions) != 1:
        return selected
    dimension = dimensions[0]
    station = _STATION.search(query) or _ZH_STATION.search(query)
    subject = station or _ZH_RECORDED_SUBJECT.search(query)
    label = subject[1].casefold() if subject else ""
    comparable: list[dict[str, Any]] = []
    excluded: set[int] = set()
    for event in events:
        text = str(event.get("content") or "").casefold()
        different_subject = label and label not in text and (
            not station or re.search(r"\b(?:station|observatory)\b|站", text)
        )
        incompatible = not dimension.search(text) and any(other.search(text) for other in _DIMENSIONS)
        different_medium = (
            bool(re.search(r"air temperature|气温", query, re.I))
            and bool(re.search(r"water temperature|水温", text))
            and not re.search(r"air temperature|气温", text)
        )
        different_axis = (
            bool(re.search(r"height|高度", query, re.I)) and bool(re.search(r"width|diameter|直径|宽度", text))
            and not re.search(r"height|高度", text)
        )
        if different_subject or incompatible or different_medium or different_axis:
            excluded.add(id(event))
        elif label and label in text and dimension.search(text) and _MEASURE.search(text):
            comparable.append(event)
    retained = [item for item in selected if id(item) not in excluded]
    if excluded:
        trace["incompatible_observations"] = len(excluded)
    if retained and comparable:
        newest = max(observation_timestamp(event) or 0 for event in retained)
        if any((observation_timestamp(item) or 0) >= newest for item in comparable if item not in retained):
            trace["observation_ambiguous"] = True
    return retained
