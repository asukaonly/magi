"""Group explicitly declared episode evidence and derive structured topic hints."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any

from ..source_recall import recall_profile
from .models import EpisodicEvidenceItem, EpisodicEvidencePack

_FoldKey = tuple[str, str, bool]
_Folds = dict[_FoldKey, list[tuple[str, int]]]

# Maximum number of folded items to show per source group.
_MAX_FOLDED_ITEMS_PER_SOURCE = 6

# Maximum number of verbatim events to keep after folding.
_MAX_VERBATIM_EVENTS = 30

# Maximum number of derived topics to surface when primary_topic_keys is empty.
_MAX_DERIVED_TOPICS = 5


def _decode_metadata(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            value = json.loads(raw)
            if isinstance(value, dict):
                return value
        except (json.JSONDecodeError, ValueError):
            return {}
    return {}


def _role_from_author_type(author_type: Any) -> str | None:
    """L1 author_type code -> human role label.

    L1 fact_events.author_type uses small integer codes:
        1 = user, 2 = assistant, 3 = system, 4 = source (approx).
    """
    try:
        code = int(author_type)
    except (TypeError, ValueError):
        return None
    return {1: "user", 2: "assistant", 3: "system"}.get(code)


def _derive_topics(events: list[dict[str, Any]]) -> list[str]:
    """Extract top-N topic candidates from metadata.structured_entity_hints.

    Frequency-counts canonical_name_hint (falling back to mention_text) across
    all events. Used when the L2 layer didn't populate primary_topic_keys.
    """
    counter: Counter[str] = Counter()
    for event in events:
        metadata = _decode_metadata(event.get("metadata_json"))
        hints = metadata.get("structured_entity_hints")
        if not isinstance(hints, list):
            continue
        for hint in hints:
            if not isinstance(hint, dict):
                continue
            name = str(hint.get("canonical_name_hint") or hint.get("mention_text") or "").strip()
            if not name:
                continue
            counter[name] += 1
    return [name for name, _ in counter.most_common(_MAX_DERIVED_TOPICS)]


class EpisodicEvidencePackMixin:
    """Helpers for assembling EpisodicEvidencePack from L1 event rows."""

    def build_episodic_evidence_pack(
        self,
        *,
        episode: dict[str, Any],
        events: list[dict[str, Any]],
        max_events: int = _MAX_VERBATIM_EVENTS,
    ) -> EpisodicEvidencePack:
        sorted_events = sorted(events, key=lambda e: float(e.get("timestamp") or 0))
        by_source, verbatim_raw = self._partition_events(sorted_events)
        episode_topics, derived_topics = self._episode_topics(episode, sorted_events)

        return EpisodicEvidencePack(
            episode_id=str(episode.get("episode_id") or ""),
            episode_type=str(episode.get("episode_type") or "activity"),
            time_start=float(episode.get("time_start") or 0),
            time_end=float(episode.get("time_end") or 0),
            primary_entity_ids=list(episode.get("primary_entity_ids") or []),
            primary_topic_keys=episode_topics,
            source_event_count=len(sorted_events),
            source_event_ids=self._source_event_ids(sorted_events),
            events=self._verbatim_items(verbatim_raw, max_events=max_events),
            folded_groups=self._folded_groups(by_source),
            derived_topics=derived_topics,
        )

    @staticmethod
    def _partition_events(
        sorted_events: list[dict[str, Any]],
    ) -> tuple[_Folds, list[dict[str, Any]]]:
        groups: _Folds = defaultdict(list)
        verbatim: list[dict[str, Any]] = []
        for event in sorted_events:
            fold = recall_profile(event).get("fold")
            if isinstance(fold, dict):
                label, value = fold.get("label"), fold.get("value")
                seconds = fold.get("seconds", 0)
                if (isinstance(label, str) and 0 < len(label) <= 64
                        and isinstance(value, str) and 0 < len(value) <= 160
                        and type(seconds) is int and 0 <= seconds <= 86400):
                    key = (str(event.get("source") or ""), label, seconds > 0)
                    if key in groups or len(groups) < 8:
                        groups[key].append((value, seconds))
                        continue
            verbatim.append(event)
        return groups, verbatim

    @staticmethod
    def _folded_groups(groups: _Folds) -> list[str]:
        """Use capture-time labels and numeric durations, never parse display text."""
        lines = []
        for (_, label, timed), items in groups.items():
            if timed:
                totals: Counter[str] = Counter()
                for value, seconds in items:
                    totals[value] += seconds
                parts = [
                    f"{value} {max(1, round(seconds / 60))}分钟"
                    for value, seconds in totals.most_common(_MAX_FOLDED_ITEMS_PER_SOURCE)
                ]
                lines.append(f"{label}：{' · '.join(parts)}")
            else:
                titles: dict[str, str] = {}
                for value, _ in items:
                    titles.setdefault(value.casefold(), value)
                    if len(titles) == _MAX_FOLDED_ITEMS_PER_SOURCE:
                        break
                lines.append(f"{label}：{' · '.join(titles.values())}（共 {len(items)} 次）")
        return lines

    @staticmethod
    def _source_event_ids(sorted_events: list[dict[str, Any]]) -> list[str]:
        source_event_ids: list[str] = []
        for event in sorted_events:
            event_id = str(event.get("event_id") or "").strip()
            if event_id:
                source_event_ids.append(event_id)
        return source_event_ids

    def _verbatim_items(
        self,
        verbatim_raw: list[dict[str, Any]],
        *,
        max_events: int,
    ) -> list[EpisodicEvidenceItem]:
        items: list[EpisodicEvidenceItem] = []
        for event in verbatim_raw[:max_events]:
            item = self._verbatim_item(event)
            if item is not None:
                items.append(item)
        return items

    @staticmethod
    def _verbatim_item(event: dict[str, Any]) -> EpisodicEvidenceItem | None:
        event_id = str(event.get("event_id") or "").strip()
        if not event_id:
            return None
        content = str(event.get("content") or "").strip()
        if len(content) > 200:
            content = content[:200].rstrip() + "..."
        source = str(event.get("source") or "").strip() or None
        return EpisodicEvidenceItem(
            event_id=event_id,
            event_type=str(event.get("event_type") or ""),
            content=content,
            timestamp=(float(event["timestamp"]) if event.get("timestamp") is not None else None),
            importance_score=(
                float(event["importance_score"])
                if event.get("importance_score") is not None
                else None
            ),
            source=source,
            role=_role_from_author_type(event.get("author_type")),
        )

    @staticmethod
    def _episode_topics(
        episode: dict[str, Any],
        sorted_events: list[dict[str, Any]],
    ) -> tuple[list[str], list[str]]:
        episode_topics = list(episode.get("primary_topic_keys") or [])
        if episode_topics:
            return episode_topics, []
        return episode_topics, _derive_topics(sorted_events)


__all__ = ["EpisodicEvidencePackMixin"]
