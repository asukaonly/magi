"""Bound monthly selection by source and day without composing any user prose."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
import re
from typing import Literal
from zoneinfo import ZoneInfo

from ...media.source_presentation import source_photo
from ...memory.evidence.recall import CONVERSATION_SOURCES
from ...memory.l2.pipeline.history_markdown import (
    HISTORY_DOCUMENT_EVENT_TYPE,
    HistoryDocumentSpanKind,
    classify_history_document_spans,
)
from ...memory.personal_history import Event, history_event
from ...memory.privacy_filter import (
    is_excluded_from_llm,
    redact_cloud_egress_text,
    should_exclude_event_from_llm,
)
from ...memory.statements import private_statement
from ..passive import is_browser
from ..period_moments import personal_record
from ..period_text import moment_title, preview_text
from .groups import Cue
from .observations import music_source

Lane = Literal["saved", "note", "words", "experience", "activity"]
EXPRESSION_SOURCES = ("manual_entry", "note", "chat", "history_import")
LIMIT = 4
MODEL_LIMIT = 80
_COMMAND = re.compile(
    r"^(?:[/!]\S+|(?:git|cd|ls|curl|npm|pnpm|pytest|python3?|bash|sudo|docker)\b|"
    r"(?:please\s+)?(?:run|fix|write|generate|refactor|explain|translate)\s|"
    r"(?:请|麻烦)?(?:帮我|给我|执行|运行|查一下|查下|修复|生成|翻译|重构|提交代码))",
    re.I,
)
_CODE = re.compile(
    r"^(?:[$>#]\s|(?:import|export|from|class|def|function|const|let|var)\s|\{|\[|\x60{3})"
)
_QUOTED = re.compile(
    r"^(?:[“「\"‘]|(?:转发|引用|原文|系统|用户|助手|user|assistant|system)\s*[:：])", re.I
)
# Suppress obvious venting from automatic resurfacing even after opting into chat.
# A deliberate save is a separate owner decision. Never infer an emotional state.
_OUTBURST = re.compile(
    r"吐槽|烦死|受够|去死|傻[逼比]|烦透|蠢货|混蛋|讨厌(?:他|她|同事|老板)|\b(?:hate|idiot|moron|damn|fuck)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Pick:
    event_id: str
    timestamp: float
    source: str
    lane: Lane
    text: str
    day: date
    model_allowed: bool
    experience_id: str | None = None
    photo_connection: str | None = None
    cue: Cue | None = None

    @property
    def evidence(self) -> tuple[str, ...]:
        return self.cue.members if self.cue else (self.event_id,)


def owner_words(event: Event, owner: str) -> bool:
    """Imported archives must have an explicitly identified owner speaker."""
    statement = private_statement(event, owner_id=owner)
    return bool(statement and statement.author_role == "owner" and not statement.confidential_hint)


_LOOKUP = re.compile(
    r"^(?:我(?:最近|这几天|上个月|昨天|今天|之前)?(?:在|都|曾经)?(?:听|看|浏览|搜|查)(?:了|过)?"
    r"(?:哪些|什么|啥)(?:歌|音乐|网页|网站|电影|视频|书|东西)?(?:曲|呢)?|"
    r"what (?:did i|have i|am i|was i) (?:listen(?:ing|ed)? to|watch(?:ing|ed)?|"
    r"read(?:ing)?|brows(?:e|ing))(?: lately| recently| yesterday| last month)?)[？?。!！]*$",
    re.I,
)


def _operational(text: str, *, include_lookups: bool) -> bool:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines or _QUOTED.match(text) or "\x60\x60\x60" in text:
        return True
    return (
        len(text) > 800
        or (not include_lookups and bool(_LOOKUP.fullmatch(text)))
        or bool(_COMMAND.match(text) and len(lines) == 1)
        or sum(bool(_CODE.match(line)) for line in lines) * 2 >= len(lines)
    )


def _prose(body: str) -> str:
    """Keep a contiguous piece of prose rather than claiming quoted text as the owner's."""
    return max(
        (
            body[part.start : part.end].strip()
            for part in classify_history_document_spans(body)
            if part.kind == HistoryDocumentSpanKind.AUTHOR_PROSE
        ),
        key=len,
        default="",
    )


def candidate(
    event: Event,
    *,
    owner: str,
    zone: ZoneInfo,
    include_chat: bool,
    saved: bool,
    experience_id: str | None,
    include_lookups: bool = False,
) -> Pick | None:
    """Decide display and model eligibility independently on a governed original."""
    if (
        not personal_record(event)
        or is_browser(event)
        or music_source(event)
        or event["source"] == "git_activity"
    ):
        return None
    source = event["source"]
    image = source_photo(event)
    media = (event.get("metadata_json") or event.get("metadata") or {}).get("media_object")
    if isinstance(media, dict) and media.get("role") == "photo" and not image:
        return None
    body = event["content"].strip()
    conversation = source in CONVERSATION_SOURCES or source == "history_import"
    note = source in {"manual_entry", "note"}
    if conversation:
        if not (include_chat or saved) or not owner_words(event, owner):
            return None
        if source == "history_import":
            document = (event.get("metadata_json") or {}).get("history_import")
            if not isinstance(document, dict) or document.get("timestamp_confidence") not in {
                "frontmatter",
                "source_name",
                "exact",
            }:
                return None
        if event.get("event_type") == HISTORY_DOCUMENT_EVENT_TYPE:
            body = _prose(body)
        elif not saved and (
            _operational(body, include_lookups=include_lookups) or _OUTBURST.search(body)
        ):
            return None
    if note and event.get("author_type") != "user":
        return None
    note_excludes_model = False
    if source == "manual_entry":
        manual = (event.get("metadata_json") or {}).get("manual_entry", {})
        if not isinstance(manual, dict) or manual.get("evidence_projection_status"):
            return None
        note_excludes_model = bool(manual.get("exclude_from_llm"))
        body = _prose(event.get("pinned_payload") or body)
    if note or conversation:
        text = preview_text(body, 180)
    else:
        row = history_event(event)
        text = moment_title(row["title"], source, row["summary"])
    if (not text and not image) or redact_cloud_egress_text(text)[1]:
        return None
    lane: Lane = (
        "saved"
        if saved
        else "note"
        if note
        else "experience"
        if experience_id
        else ("words" if conversation else "activity")
    )
    # Never turn a display-only permission into model consent, including local models.
    permitted = (
        image is None
        and not is_excluded_from_llm(event)
        and not note_excludes_model
        and not should_exclude_event_from_llm(event, is_local_provider=False)
    )
    return Pick(
        event["event_id"],
        event["timestamp"],
        source,
        lane,
        text,
        datetime.fromtimestamp(event["timestamp"], zone).date(),
        permitted,
        experience_id,
        image.connection_id if image else None,
    )


def _family(row: Pick) -> str | None:
    if not row.cue:
        return None
    return "music" if row.cue.kind in ("music", "genre") else "web"


def ranked(
    items: list[Pick], *, limit: int, shortlist: bool = False, chronological: bool = True
) -> list[Pick]:
    """Give the owner's choices priority, then spread finite space across days and sources."""
    pending = sorted(items, key=lambda x: (x.timestamp, x.event_id))
    selected: list[Pick] = []
    days: Counter[date] = Counter()
    sources: Counter[str] = Counter()
    groups: Counter[str] = Counter()
    families: Counter[str] = Counter()
    distances = dict.fromkeys((row.day for row in items), 0)
    order = {"saved": 0, "note": 1, "experience": 2, "words": 3, "activity": 4}

    def priority(x: Pick) -> tuple[int, ...]:
        return (
            int(x.lane != "saved"),
            groups[x.experience_id] if x.experience_id else 0,
            int(x.lane == "activity"),
            int(x.lane == "activity" and not x.cue and not x.photo_connection),
            int(x.cue is not None and x.cue.links[0].relation == "span"),
            days[x.day],
            sources[x.source],
            order[x.lane],
            -x.cue.strength if x.cue else 0,
            -distances[x.day],
        )

    while pending and len(selected) < limit:
        best = min(pending, key=priority)
        signature = best.text.casefold()
        selected.append(best)
        for day, previous in distances.items():
            distance = abs((day - best.day).days)
            distances[day] = distance if len(selected) == 1 else min(previous, distance)
        days[best.day] += 1
        sources[best.source] += 1
        if family := _family(best):
            families[family] += 1
        if best.experience_id:
            groups[best.experience_id] += 1
        pending = [
            row
            for row in pending
            if row.event_id != best.event_id
            and (shortlist or not family or _family(row) != family or families[family] < 2)
            and (
                row.cue
                or best.cue
                or row.photo_connection
                or best.photo_connection
                or row.text.casefold() != signature
            )
        ]
    return sorted(selected, key=lambda x: (x.timestamp, x.event_id)) if chronological else selected


def for_model(items: list[Pick]) -> list[Pick]:
    """Keep activity volume from crowding out personal words at the model boundary."""
    eligible = [item for item in items if item.model_allowed]
    personal = [item for item in eligible if item.lane != "activity"]
    activity = [item for item in eligible if item.lane == "activity"]
    keep = min(len(personal), MODEL_LIMIT - min(len(activity), MODEL_LIMIT // 4))
    words = ranked(personal, limit=keep)
    rest = ranked(activity, limit=MODEL_LIMIT - len(words), shortlist=True)
    return sorted(words + rest, key=lambda x: (x.timestamp, x.event_id))
