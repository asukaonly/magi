"""Read the fictional calendar through the regular timeline projections."""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from ..memory.personal_history import PersonalHistory
from ..timeline.viewport_builder import TimelineViewportBuilder
from .content import Edition


def _window(edition: Edition, day: date, scale: str) -> tuple[float, float, str]:
    manifest = edition.manifest
    if scale == "day":
        left = edition.midnight(day)
        right = edition.midnight(day + timedelta(days=1))
    else:
        # Period reviews require one calendar. Use the edition's home zone across trips.
        home = ZoneInfo(manifest["zones"][0]["zone"])
        if scale == "week":
            start = day - timedelta(days=day.weekday())
            end = start + timedelta(days=7)
        elif scale == "month":
            start = day.replace(day=1)
            end = start + timedelta(days=monthrange(day.year, day.month)[1])
        else:
            raise ValueError("Unknown sample scale")
        first = date.fromisoformat(manifest["begins"])
        left = datetime.combine(max(start, first), time.min, home)
        right = datetime.combine(end, time.min, home)
    cutoff = datetime.fromisoformat(manifest["as_of"])
    return left.timestamp(), min(right, cutoff).timestamp(), str(left.tzinfo)


async def viewport(
    history: PersonalHistory,
    edition: Edition,
    day: str,
    scale: str,
    *,
    experience_id: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Build the owner's timeline without external enrichment or generated summaries."""
    start, end, zone = _window(edition, date.fromisoformat(day), scale)
    builder = TimelineViewportBuilder(
        l1_store=history.memory.l1,
        l2_store=history.memory.l2,
        archive_search=history.memory.archives,
    )
    result = await builder.build_viewport(
        scale=scale,
        start=start,
        end=end,
        timezone=zone,
        locale=edition.manifest["locale"],
        history=history,
    )
    if experience_id is not None:
        for cluster in result["clusters"]:
            if "experience_id" in cluster:
                cluster["experience_id"] = experience_id(cluster["experience_id"])
            for link in cluster.get("experiences", []):
                link["experience_id"] = experience_id(link["experience_id"])
        if "period_review" in result:
            for story in result["period_review"]["reading"]["stories"]:
                story["experience_id"] = experience_id(story["experience_id"])
    return result
