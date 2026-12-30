"""Zero-LLM ambient recent life brief builder for chat prompt context."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import datetime
import math
import re
import time
from typing import TYPE_CHECKING, Any

from ..memory.history_governance import evidence_revision
from ..memory.hybrid_retrieval.retained_scope import bind_retained_scope, current_retained_scope
from ..memory.privacy_filter import (
    is_active_chat_llm_local,
    redact_cloud_egress_text,
    resolve_privacy_filter_settings,
)
from ..memory.recent_activity import read_recent_activity
from ..memory.use_context import OWNER_PRIVATE, UseContext, bind_use, current_use

if TYPE_CHECKING:
    from ..memory.chat_association import OwnerRecord
    from ..memory.unified_store import UnifiedMemoryStore

RECENT_LIFE_BRIEF_WINDOW_SECONDS = 72 * 3600
RECENT_LIFE_CUE_WINDOW_SECONDS = 24 * 3600
RECENT_LIFE_BRIEF_DEFAULT_TTL_SECONDS = 300.0
RECENT_LIFE_BRIEF_MAX_TOKENS = 350

RECENT_LIFE_BRIEF_HEADER_LINES: tuple[str, ...] = (
    "# Recent Authorized Activity (Background Only)",
    "[System Notice: Concise summary of the user's recent authorized activity (last 72h). "
    "Echo lightly only when naturally relevant to the conversation. Never recite it like a "
    "surveillance log, and never claim details beyond the listed items.]",
)

_MANUAL_SOURCES = frozenset({"manual", "manual_entry", "journal", "mood"})
_MANUAL_EVENT_TYPES = frozenset({"manual_entry", "mood_entry", "journal_entry"})

_SOURCE_PRIORITY: dict[str, int] = {
    "manual": 0,
    "manual_entry": 0,
    "journal": 0,
    "mood": 0,
    "netease_music": 1,
    "system_media": 1,
    "music": 1,
    "git_activity": 2,
    "git": 2,
    "calendar": 3,
    "chrome_history": 4,
    "chrome": 4,
    "browser": 4,
    "photo_library": 5,
    "photos": 5,
    "screen_time": 6,
    "terminal_history": 7,
}

_SOURCE_LABELS: dict[str, str] = {
    "manual": "Note",
    "manual_entry": "Note",
    "journal": "Note",
    "mood": "Mood note",
    "netease_music": "Music",
    "system_media": "Media",
    "music": "Music",
    "git_activity": "Git",
    "git": "Git",
    "calendar": "Calendar",
    "chrome_history": "Browsing",
    "chrome": "Browsing",
    "browser": "Browsing",
    "photo_library": "Photos",
    "photos": "Photos",
    "screen_time": "Apps",
    "terminal_history": "Terminal",
}

_LOW_MOOD_VALUES = frozenset({
    "low",
    "sad",
    "down",
    "tired",
    "exhausted",
    "anxious",
    "stressed",
    "overwhelmed",
    "bad",
    "depressed",
})
_LOW_MOOD_CUE_TERMS: tuple[str, ...] = (
    "低落",
    "难过",
    "沮丧",
    "好累",
    "累死",
    "疲惫",
    "失眠",
    "焦虑",
    "压力大",
    "崩溃",
    "撑不住",
    "心累",
    "exhausted",
    "burned out",
    "burnt out",
    "overwhelmed",
    "stressed",
    "anxious",
    "feeling down",
    "rough day",
)

_CJK_RE = re.compile(r"[\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uff00-\uffef]")
_WHITESPACE_RE = re.compile(r"\s+")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？.!?])\s*")


def estimate_brief_tokens(text: str) -> int:
    """Conservatively estimate LLM tokens for mixed CJK/Latin text."""
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    non_cjk_len = max(0, len(text) - cjk_count)
    return cjk_count + math.ceil(non_cjk_len / 3.5)


def _clean_single_line(text: Any) -> str:
    return _WHITESPACE_RE.sub(" ", str(text or "")).strip()


def _truncate_text(text: str, max_chars: int) -> str:
    cleaned = _clean_single_line(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return f"{cleaned[: max(1, max_chars - 1)].rstrip()}…"


def _extract_event_highlight(event: dict[str, Any], metadata: dict[str, Any]) -> str:
    """Build a short single-line highlight from event metadata or content."""
    timeline = metadata.get("timeline")
    timeline_dict = timeline if isinstance(timeline, dict) else {}

    track = _clean_single_line(metadata.get("track_title") or metadata.get("song_name"))
    artist = _clean_single_line(metadata.get("artist") or metadata.get("artist_name"))
    if track and artist:
        return _truncate_text(f"{track} - {artist}", 68)
    if track:
        return _truncate_text(track, 68)

    repo = _clean_single_line(metadata.get("repo") or metadata.get("repository"))
    commit_msg = _clean_single_line(
        metadata.get("commit_message") or metadata.get("subject")
    )
    if repo and commit_msg:
        return _truncate_text(f"{repo}: {commit_msg}", 68)

    title = _clean_single_line(
        timeline_dict.get("title")
        or metadata.get("title")
        or metadata.get("page_title")
        or metadata.get("summary")
    )
    domain = _clean_single_line(metadata.get("domain") or metadata.get("host"))
    if title and domain and domain.lower() not in title.lower():
        return _truncate_text(f"{title} ({domain})", 68)
    if title:
        return _truncate_text(title, 68)

    content = _clean_single_line(event.get("content"))
    return _truncate_text(content, 72)


def _format_source_label(source: str) -> str:
    normalized = source.strip().lower()
    if normalized in _SOURCE_LABELS:
        return _SOURCE_LABELS[normalized]
    return normalized.replace("_", " ").replace("-", " ").title() or "Activity"


def _first_sentence(text: str, max_chars: int = 105) -> str:
    cleaned = _clean_single_line(text)
    if not cleaned:
        return ""
    parts = [part.strip() for part in _SENTENCE_SPLIT_RE.split(cleaned) if part.strip()]
    first = parts[0] if parts else cleaned
    return _truncate_text(first, max_chars)


def _extract_recent_user_context_cue(
    events: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    now: float,
) -> tuple[str | None, tuple[str, ...]]:
    """Return a restrained, read-only 24h context cue when strongly warranted."""
    cutoff = now - RECENT_LIFE_CUE_WINDOW_SECONDS
    late_night: dict[str, float] = {}

    for event, metadata in events:
        ts = float(event.get("timestamp") or 0.0)
        if ts < cutoff or ts > now + 60.0:
            continue
        source = str(event.get("source") or "").strip().lower()
        event_type = str(event.get("event_type") or "").strip().lower()

        if source in _MANUAL_SOURCES or event_type in _MANUAL_EVENT_TYPES:
            mood_val = str(
                metadata.get("mood")
                or metadata.get("mood_label")
                or metadata.get("emotion")
                or ""
            ).strip().lower()
            content_lower = _clean_single_line(event.get("content")).lower()
            if mood_val in _LOW_MOOD_VALUES or any(
                term in content_lower for term in _LOW_MOOD_CUE_TERMS
            ):
                return (
                    "User logged a personal note mentioning low energy, stress, "
                    "or low mood within the last 24h.", (event["event_id"],),
                )

        local_hour = datetime.fromtimestamp(ts).hour
        if 0 <= local_hour < 5:
            late_night[event["event_id"]] = ts

    if len(late_night) >= 3:
        span = max(late_night.values()) - min(late_night.values())
        if span >= 20 * 60 or len(late_night) >= 4:
            return (
                "User had sustained late-night activity between 00:00 and 05:00 "
                "within the last 24h.", tuple(late_night),
            )
    return None, ()


@dataclass(frozen=True, slots=True, repr=False)
class _Lineage:
    event_ids: tuple[str, ...]
    source: str | None = None
    summary_id: str | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _CacheKey:
    user_id: str
    local: bool
    partition: str
    scope: tuple[str, ...] | None
    omitted_record: tuple[str, str] | None


@dataclass(frozen=True, slots=True)
class RecentLifeBrief:
    """Compact, deterministic recent activity summary for prompt injection."""

    entries: tuple[str, ...] = ()
    recent_user_context_cue: str | None = None
    estimated_tokens: int = 0
    source_count: int = 0
    excluded_local_only_count: int = 0
    redacted: bool = False
    _lineage: tuple[_Lineage, ...] = field(default=(), repr=False)
    before_dispatch: Callable[[], Awaitable[None]] | None = field(default=None, repr=False, compare=False)


@dataclass(slots=True)
class _CacheEntry:
    token: tuple[int | None, ...]
    created_at: float
    brief: RecentLifeBrief


class RecentLifeBriefService:
    """Builds a zero-LLM <=350-token summary of the user's last 72h activity."""

    def __init__(
        self,
        unified_memory: UnifiedMemoryStore | None,
        *,
        ttl_seconds: float = RECENT_LIFE_BRIEF_DEFAULT_TTL_SECONDS,
        window_seconds: float = RECENT_LIFE_BRIEF_WINDOW_SECONDS,
        max_tokens: int = RECENT_LIFE_BRIEF_MAX_TOKENS,
    ) -> None:
        self._memory = unified_memory
        self._ttl_seconds = max(0.0, float(ttl_seconds))
        self._window_seconds = max(3600.0, float(window_seconds))
        self._max_tokens = max(0, min(int(max_tokens), RECENT_LIFE_BRIEF_MAX_TOKENS))
        self._cache: dict[_CacheKey, _CacheEntry] = {}

    def invalidate(self, user_id: str | None = None) -> None:
        """Clear cached briefs for one user or all users."""
        if user_id is None:
            self._cache.clear()
        else:
            self._cache = {key: item for key, item in self._cache.items() if key.user_id != user_id}

    async def build_brief(
        self,
        *,
        user_id: str,
        now: float | None = None,
        is_local_provider: bool | None = None,
        owner_record: OwnerRecord | None = None,
    ) -> RecentLifeBrief:
        """Return cached or freshly built 72h brief with zero LLM calls."""
        normalized_user_id = str(user_id or "").strip()
        memory = self._memory
        if not normalized_user_id or memory is None or memory.l1 is None:
            return RecentLifeBrief()

        use = current_use() or UseContext.capture(
            owner_id=normalized_user_id, sender_ref=normalized_user_id, persona_id=None,
            purpose="chat", visibility_scope=OWNER_PRIVATE,
        )
        if use.purpose != "chat" or not use.allows_external or not use.permits_private(normalized_user_id):
            return RecentLifeBrief()
        effective_local = (
            bool(is_local_provider)
            if is_local_provider is not None
            else is_active_chat_llm_local()
        )
        current_time = float(now if now is not None else time.time())
        scope = current_retained_scope()
        cache_key = _CacheKey(
            normalized_user_id, effective_local, use.cache_partition, scope.key if scope else None,
            (owner_record.source.strip().lower(), owner_record.memory_ref) if owner_record else None,
        )
        token = await evidence_revision(memory)

        def checked(value: RecentLifeBrief, as_of: float) -> RecentLifeBrief:
            if not value.entries and not value.recent_user_context_cue:
                return value

            async def verify() -> None:
                await use.recheck()
                active = current_retained_scope()
                if active is not None and active.key != cache_key.scope:
                    raise RuntimeError("Recent activity evidence scope changed before dispatch")
                try:
                    with bind_retained_scope(active or scope), bind_use(use):
                        revision = await evidence_revision(memory)
                        if revision != token:
                            refreshed = await self._compute_brief(
                                memory, use, cache_key, now=as_of,
                            )
                            if refreshed != value or revision != await evidence_revision(memory):
                                raise RuntimeError("Activity changed")
                except Exception:
                    raise RuntimeError("Recent activity evidence could not be verified") from None
                await use.recheck()

            return replace(value, before_dispatch=verify)

        cached = self._cache.get(cache_key)
        if (
            cached is not None
            and cached.token == token
            and (current_time - cached.created_at) < self._ttl_seconds
            and current_time >= cached.created_at
        ):
            return checked(cached.brief, cached.created_at)

        with bind_use(use):
            brief = await self._compute_brief(memory, use, cache_key, now=current_time)
        post_token = await evidence_revision(memory)
        if post_token != token or not use.current():
            return RecentLifeBrief()
        if len(self._cache) >= 64:
            self._cache.pop(next(iter(self._cache)))
        self._cache[cache_key] = _CacheEntry(token=post_token, created_at=current_time, brief=brief)
        return checked(brief, current_time)

    async def _compute_brief(
        self,
        memory: UnifiedMemoryStore,
        use: UseContext,
        key: _CacheKey,
        *,
        now: float,
    ) -> RecentLifeBrief:
        activity = await read_recent_activity(
            memory, use, start=now - self._window_seconds, end=now, is_local=key.local,
        )
        events = [
            (row, metadata) for row, metadata in activity.events
            if (row["source"].strip().lower(), row["event_id"]) != key.omitted_record
        ]
        candidates: list[tuple[str, _Lineage]] = []
        for summary in activity.summaries:
            summary_id = str(summary.get("summary_id") or "").strip()
            snippet = _first_sentence(
                str(summary.get("essence_prose") or summary.get("content") or "")
            )
            if not summary_id or not snippet:
                continue
            period_ts = float(
                summary.get("period_start")
                or summary.get("period_end")
                or summary.get("updated_at")
                or now
            )
            date_label = datetime.fromtimestamp(period_ts).strftime("%m-%d")
            candidates.append((
                f"- Day summary ({date_label}): {snippet}",
                _Lineage(tuple(summary["source_event_ids"]), summary_id=summary_id),
            ))

        grouped_sources = self._group_events_by_source(events)
        for source, items in grouped_sources[:6]:
            line = self._format_source_line(source, items)
            if line:
                candidates.append((line, _Lineage(tuple(row["event_id"] for row, _ in items), source=source)))

        privacy = resolve_privacy_filter_settings()
        should_redact = not key.local and privacy.enabled and privacy.redact_cloud_egress
        redacted = False
        selected: list[str] = []
        lineage: list[_Lineage] = []
        used = estimate_brief_tokens("\n".join(RECENT_LIFE_BRIEF_HEADER_LINES) + "\n")
        for line, origin in candidates:
            changed = False
            if should_redact:
                line, changed = redact_cloud_egress_text(line)
            cost = estimate_brief_tokens(line + "\n")
            if used + cost <= self._max_tokens:
                selected.append(line)
                lineage.append(origin)
                used += cost
                redacted = redacted or changed

        cue, cue_ids = _extract_recent_user_context_cue(events, now=now)
        if cue:
            lineage.append(_Lineage(cue_ids))
            if should_redact:
                cue, changed = redact_cloud_egress_text(cue)
                redacted = redacted or changed

        return RecentLifeBrief(
            entries=tuple(selected),
            recent_user_context_cue=cue,
            estimated_tokens=used if selected else 0,
            source_count=len(grouped_sources),
            excluded_local_only_count=activity.excluded_local_only_count,
            redacted=redacted,
            _lineage=tuple(lineage),
        )

    @staticmethod
    def _group_events_by_source(
        events: list[tuple[dict[str, Any], dict[str, Any]]],
    ) -> list[tuple[str, list[tuple[dict[str, Any], dict[str, Any]]]]]:
        grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
        for event, metadata in events:
            source = str(event.get("source") or "").strip().lower()
            grouped.setdefault(source, []).append((event, metadata))

        def _sort_key(
            pair: tuple[str, list[tuple[dict[str, Any], dict[str, Any]]]],
        ) -> tuple[int, float]:
            src, items = pair
            priority = _SOURCE_PRIORITY.get(src, 50)
            newest_ts = max(float(ev.get("timestamp") or 0.0) for ev, _ in items)
            return (priority, -newest_ts)

        return sorted(grouped.items(), key=_sort_key)

    @staticmethod
    def _format_source_line(
        source: str,
        items: list[tuple[dict[str, Any], dict[str, Any]]],
    ) -> str:
        highlights: list[str] = []
        seen_lower: set[str] = set()
        for event, metadata in items:
            highlight = _extract_event_highlight(event, metadata)
            if not highlight:
                continue
            key = highlight.lower()
            if key in seen_lower:
                continue
            seen_lower.add(key)
            highlights.append(highlight)
            if len(highlights) >= 2:
                break

        if not highlights:
            return ""

        label = _format_source_label(source)
        count = len(items)
        body = "; ".join(highlights)
        prefix = f"- {label} ({count}): " if count > 1 else f"- {label}: "
        return _truncate_text(prefix + body, 140)


__all__ = [
    "RECENT_LIFE_BRIEF_HEADER_LINES",
    "RECENT_LIFE_BRIEF_MAX_TOKENS",
    "RecentLifeBrief",
    "RecentLifeBriefService",
    "estimate_brief_tokens",
]
