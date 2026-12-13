"""Link day clusters through exact, authorized original identities."""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from ..memory.l2.experiences.authority import experience_cards, intersect_episode_members
from ..memory.personal_history import PersonalHistory


class TimelineExperienceLinker:
    """Project all linked experiences and a primary chapter without temporal inference."""

    @staticmethod
    async def decorate(
        clusters: list[dict[str, Any]], *, history: PersonalHistory, event_ids: list[str],
    ) -> list[dict[str, Any]]:
        decorated = [dict(cluster) for cluster in clusters]
        if not clusters or not event_ids or history.memory.l2 is None:
            return decorated

        async with history.memory.memory_operation_guard():
            episodes = await intersect_episode_members(
                history, episode_ids=[cluster["episode_id"] for cluster in clusters if cluster.get("episode_id")],
                event_ids=event_ids,
            )
            visible = set(event_ids)
            groups = [
                episodes.get(cluster["episode_id"], set()) if cluster.get("episode_id")
                else visible.intersection(cluster.get("source_event_ids") or cluster.get("representative_event_ids") or [])
                for cluster in clusters
            ]
            cards = await experience_cards(history, event_ids=sorted(set().union(*groups)))
        by_event: dict[str, set[int]] = defaultdict(set)
        for index, card in enumerate(cards):
            for event_id in card["source_event_ids"]:
                if event_id in visible:
                    by_event[event_id].add(index)
        for cluster, refs in zip(decorated, groups, strict=True):
            matched = sorted({index for ref in refs for index in by_event[ref]})
            if not matched:
                continue
            links = [{key: cards[index][key] for key in ("experience_id", "title")} for index in matched]
            cluster["experiences"] = links
            cluster["experience_id"] = links[0]["experience_id"]
            cluster["experience_title"] = links[0]["title"]
            for chapter in cards[matched[0]]["chapters"]:
                if chapter["chapter_id"] and refs.intersection(chapter["event_ids"]):
                    cluster["experience_chapter_id"] = chapter["chapter_id"]
                    cluster["experience_chapter_title"] = chapter["title"]
                    break
        return decorated
