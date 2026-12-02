"""Load temporal summary history and check inherited evidence for the recipient."""

from collections.abc import Callable
from typing import Any
from pathlib import Path

import aiosqlite

from ...core.sqlite import sqlite_connection_async
from ..l1.event_store import L1EventStore
from ..model_egress import MemoryModelEgress
from .source_event_governance import active_summary_predicate
from .model_recipient import prepare_derived_record
from .models import TemporalEvidencePack

_PREVIOUS_PERIOD_CONTEXT_LIMITS = {
    "hour": 1,
    "day": 1,
    "week": 3,
    "month": 3,
    "quarter": 2,
    "year": 2,
}
_CHILD_PERIOD_CONTEXT_CATEGORIES = {
    "day": ["hour"],
    "week": ["day"],
    "month": ["week"],
    "quarter": ["month"],
    "year": ["quarter"],
}
_CHILD_PERIOD_CONTEXT_LIMIT_BY_PARENT = {
    "day": 24,
    "week": 8,
    "month": 6,
    "quarter": 4,
    "year": 5,
}
_CHILD_PERIOD_CONTEXT_LIMIT_DEFAULT = 6


class TemporalSummaryHistory:
    def __init__(
        self, db_path: str | Path, decode_row: Callable[[aiosqlite.Row], dict[str, Any]]
    ) -> None:
        self.db_path = db_path
        self._row_to_dict = decode_row

    async def attach(
        self,
        pack: TemporalEvidencePack,
        *,
        l1_store: L1EventStore,
        cloud: MemoryModelEgress | None,
    ) -> None:
        category = str(pack.summary_category)
        previous_limit = _PREVIOUS_PERIOD_CONTEXT_LIMITS.get(category, 0)
        if previous_limit:
            pack.previous_period_summaries = await self._list_previous_temporal_context(
                summary_category=category,
                before=float(pack.period_start),
                limit=previous_limit,
            )
        child_categories = _CHILD_PERIOD_CONTEXT_CATEGORIES.get(category, [])
        if child_categories:
            child_limit = _CHILD_PERIOD_CONTEXT_LIMIT_BY_PARENT.get(
                category, _CHILD_PERIOD_CONTEXT_LIMIT_DEFAULT
            )
            pack.child_period_summaries = await self._list_child_temporal_context(
                summary_categories=child_categories,
                period_start=float(pack.period_start),
                period_end=float(pack.period_end),
                limit=child_limit,
            )

        if cloud is not None:
            contexts = [*pack.previous_period_summaries, *pack.child_period_summaries]
            dependency_ids = list(
                dict.fromkeys(
                    event_id
                    for item in contexts
                    if item["complete_source_lineage"]
                    for event_id in item["source_event_ids"]
                )
            )
            allowed: set[str] = set()
            for offset in range(0, len(dependency_ids), 500):
                rows = await l1_store.fetch_events(dependency_ids[offset : offset + 500])
                allowed.update(str(row["event_id"]) for row in rows if cloud.allows(row))

            def eligible_history(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
                prepared = []
                for item in items:
                    dependencies = item["source_event_ids"]
                    if (
                        item["complete_source_lineage"]
                        and dependencies
                        and allowed.issuperset(dependencies)
                    ):
                        safe = prepare_derived_record(cloud, item)
                        if safe is not None:
                            safe["source_event_ids"] = item["source_event_ids"]
                            safe["dependency_summary_ids"] = item["dependency_summary_ids"]
                            safe["source_summary_id"] = item["summary_id"]
                            prepared.append(safe)
                return prepared

            pack.previous_period_summaries = eligible_history(pack.previous_period_summaries)
            pack.child_period_summaries = eligible_history(pack.child_period_summaries)

        for context in [*pack.previous_period_summaries, *pack.child_period_summaries]:
            pack.dependency_event_ids.extend(context.get("source_event_ids", []))
            pack.dependency_summary_ids.extend(context.get("dependency_summary_ids", []))
            if context.get("summary_id"):
                pack.dependency_summary_ids.append(
                    str(context.get("source_summary_id") or context["summary_id"])
                )
        pack.dependency_event_ids = list(dict.fromkeys(pack.dependency_event_ids))
        pack.dependency_summary_ids = list(dict.fromkeys(pack.dependency_summary_ids))

    async def _list_previous_temporal_context(
        self,
        *,
        summary_category: str,
        before: float,
        limit: int,
    ) -> list[dict[str, Any]]:
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM summaries
                WHERE {active_summary_predicate()}
                  AND summary_type = 'temporal'
                  AND summary_category = ?
                  AND period_end <= ?
                ORDER BY period_end DESC, updated_at DESC
                LIMIT ?
                """,
                (summary_category, float(before), int(limit)),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._summary_context_item(self._row_to_dict(row)) for row in rows]

    async def _list_child_temporal_context(
        self,
        *,
        summary_categories: list[str],
        period_start: float,
        period_end: float,
        limit: int,
    ) -> list[dict[str, Any]]:
        normalized = [
            str(category).strip() for category in summary_categories if str(category).strip()
        ]
        if not normalized:
            return []
        placeholders = ", ".join("?" for _ in normalized)
        args: list[object] = [*normalized, float(period_start), float(period_end), int(limit)]
        async with sqlite_connection_async(self.db_path) as db:
            db.row_factory = aiosqlite.Row
            async with db.execute(
                f"""
                SELECT * FROM summaries
                WHERE {active_summary_predicate()}
                  AND summary_type = 'temporal'
                  AND summary_category IN ({placeholders})
                  AND period_end >= ?
                  AND period_start <= ?
                ORDER BY period_start ASC, period_end ASC, updated_at DESC
                LIMIT ?
                """,
                tuple(args),
            ) as cursor:
                rows = await cursor.fetchall()
        return [self._summary_context_item(self._row_to_dict(row)) for row in rows]

    def _summary_context_item(self, summary: dict[str, Any]) -> dict[str, Any]:
        item: dict[str, Any] = {
            "summary_id": str(summary.get("summary_id") or ""),
            "summary_category": str(summary.get("summary_category") or ""),
            "period_start": float(summary.get("period_start") or 0.0),
            "period_end": float(summary.get("period_end") or 0.0),
            "content": str(summary.get("content") or ""),
            "generated_by_model": str(summary.get("generated_by_model") or ""),
            "source_event_ids": list(summary.get("source_event_ids") or []),
            "complete_source_lineage": (summary.get("insight_metadata") or {}).get(
                "complete_source_lineage"
            )
            is True,
            "dependency_summary_ids": list(
                (summary.get("insight_metadata") or {}).get("dependency_summary_ids") or []
            ),
        }
        key_topics = summary.get("key_topics")
        if isinstance(key_topics, list) and key_topics:
            item["key_topics"] = [str(topic) for topic in key_topics[:6] if str(topic).strip()]
        change_and_pattern = summary.get("change_and_pattern")
        if isinstance(change_and_pattern, dict) and change_and_pattern:
            item["change_and_pattern"] = change_and_pattern
        return item
