"""Shared prompt-building helpers for memory answering."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from ..statements import attribution_label

_ASSISTANT_MAX_SENTENCES = 60
_ASSISTANT_HARD_MAX = 4000

_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+")


def _format_date(ts: float | None) -> str:
    if ts is None:
        return ""
    return datetime.fromtimestamp(ts, tz=timezone.utc).date().isoformat()


def _truncate_assistant_content(
    content: str,
    max_sentences: int = _ASSISTANT_MAX_SENTENCES,
    hard_max: int = _ASSISTANT_HARD_MAX,
) -> str:
    """Truncate assistant replies by keeping the first N complete sentences.

    Sentence-level truncation preserves semantic units (facts, acknowledgments)
    that character-level head+tail splitting would break mid-sentence.
    """
    stripped = content.strip()
    if len(stripped) <= hard_max:
        return stripped
    sentences = _SENTENCE_BOUNDARY.split(stripped)
    if not sentences:
        return stripped[:hard_max]
    kept: list[str] = []
    total = 0
    for sent in sentences[:max_sentences]:
        if total + len(sent) > hard_max and kept:
            break
        kept.append(sent)
        total += len(sent) + 1
    result = " ".join(kept)
    if len(result) > hard_max:
        result = result[:hard_max].rsplit(" ", 1)[0] + " ..."
    return result


@dataclass(frozen=True)
class AnswerPromptPayload:
    """Formatted evidence payload for narrow memory answer synthesis."""

    evidence_text: str
    timeline_text: str
    bundle_text: str
    episode_text: str


_SourceCopy = tuple[str, str, str, str, str]


def _source_copy(row: dict[str, Any], session: str, speaker: str, content: str) -> _SourceCopy:
    """Only identical rendered copies can stand in for each other."""
    return (
        session, str(row.get("turn_id") or ""), str(row.get("event_id") or ""),
        speaker, content,
    )


def build_answer_prompt_payload(
    *,
    hits: list[dict[str, Any]],
    evidence_bundles: list[dict[str, Any]] | None = None,
    timeline_summary: list[dict[str, Any]] | None = None,
    l2_episodes: list[dict[str, Any]] | None = None,
) -> AnswerPromptPayload:
    """Format the same evidence contract for every question."""
    timeline_text = _format_timeline_summary(timeline_summary)
    bundle_text, copies = _format_evidence_bundles(evidence_bundles)
    return AnswerPromptPayload(
        evidence_text=_format_hits(hits, copies),
        timeline_text=timeline_text,
        bundle_text=bundle_text,
        episode_text=_format_episode_summaries(l2_episodes),
    )


def _format_hits(hits: list[dict[str, Any]], copies: dict[_SourceCopy, int]) -> str:
    blocks: list[str] = []
    references: Counter[int] = Counter()
    for index, hit in enumerate(hits, start=1):
        content = str(hit.get("content") or "").strip()
        if not content:
            continue
        session_id = str(hit.get("session_id") or "").strip() or "unknown-session"
        speaker = str(hit.get("speaker") or "")
        key = _source_copy(hit, session_id, speaker, content)
        if key in copies:
            references[copies[key]] += 1
            continue
        turn_id = str(hit.get("turn_id") or "").strip() or "unknown-turn"
        date = _format_date(hit.get("timestamp"))
        label = f" speaker={speaker}" if speaker else ""
        if date:
            label += f" recorded={date}"
        blocks.append(f"[{index}] session={session_id} turn={turn_id}{label}\n{content}")
    if blocks:
        return "\n\n".join(blocks)
    if references:
        focus = ", ".join(f"bundle {b}" for b, _ in references.most_common())
        return f"({sum(references.values())} hits, all covered in session bundles above — focus: {focus})"
    return "(no additional evidence)"


def _format_timeline_summary(
    timeline_summary: list[dict[str, Any]] | None,
) -> str:
    timeline_blocks: list[str] = []
    for index, item in enumerate(timeline_summary or [], start=1):
        timestamp = item.get("timestamp")
        session_id = str(item.get("session_id") or "").strip() or "unknown-session"
        turn_id = str(item.get("turn_id") or "").strip() or "unknown-turn"
        author_type = str(item.get("author_type") or "unknown").strip() or "unknown"
        summary = str(item.get("summary") or "").strip()
        if not summary:
            continue
        date_prefix = f"{_format_date(timestamp)} " if timestamp is not None else ""
        timeline_blocks.append(
            f"[{index}] {date_prefix}session={session_id} role={author_type} turn={turn_id}\n{summary}"
        )
    return "\n\n".join(timeline_blocks) if timeline_blocks else "(no timeline summary available)"


def _format_evidence_bundles(
    evidence_bundles: list[dict[str, Any]] | None,
) -> tuple[str, dict[_SourceCopy, int]]:
    bundle_blocks: list[str] = []
    copies: dict[_SourceCopy, int] = {}
    for bundle_index, bundle in enumerate(evidence_bundles or [], start=1):
        session_id = str(bundle.get("session_id") or "").strip() or "unknown-session"
        events = bundle["events"]
        lines: list[str] = [f"[bundle {bundle_index}] session={session_id}"]
        for event in events:
            turn_id = str(event.get("turn_id") or "").strip() or "unknown-turn"
            author_type = str(event.get("author_type") or "unknown").strip() or "unknown"
            content = str(event.get("content") or "").strip()
            if not content:
                continue
            if author_type == "assistant":
                content = _truncate_assistant_content(content)
            speaker = attribution_label(event) or author_type
            key = _source_copy(event, session_id, speaker, content)
            if key in copies:
                continue
            if event.get("event_id") or event.get("turn_id"):
                copies[key] = bundle_index
            date = _format_date(event.get("timestamp"))
            recorded = f" recorded={date}" if date else ""
            lines.append(f"- role={speaker} turn={turn_id}{recorded}: {content}")
        if len(lines) > 1:
            bundle_blocks.append("\n".join(lines))
    return "\n\n".join(bundle_blocks) or "(no grouped evidence bundles)", copies


def _format_episode_summaries(
    l2_episodes: list[dict[str, Any]] | None,
) -> str:
    episode_blocks: list[str] = []
    for ep in l2_episodes or []:
        label = str(ep.get("label") or "").strip()
        summary = str(ep.get("summary") or "").strip()
        if not summary:
            continue
        dates = (_format_date(ep.get("time_start")), _format_date(ep.get("time_end")))
        time_range = " ~ ".join(dict.fromkeys(filter(None, dates)))
        header = f"[{label}]" if label else "[episode]"
        if time_range:
            header += f" ({time_range})"
        episode_blocks.append(f"{header}\n{summary}")
    return "\n\n".join(episode_blocks) if episode_blocks else ""
