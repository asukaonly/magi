"""Link day clusters through exact, authorized original identities."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, NamedTuple

from ..memory.l2.experiences.authority import experience_cards, intersect_episode_members
from ..memory.personal_history import PersonalHistory


class _LinkTarget(NamedTuple):
    """Sort chapter members first, then by occurrence within the chapter."""

    chapter_position: int
    member_position: int
    event_id: str


class TimelineExperienceLinker:
    """Project all linked experiences and a primary chapter without temporal inference."""

    @staticmethod
    async def decorate(
        clusters: list[dict[str, Any]], *, history: PersonalHistory, event_ids: list[str],
        episode_members: dict[str, set[str]] | None = None,
    ) -> list[dict[str, Any]]:
        decorated = [dict(cluster) for cluster in clusters]
        if not clusters or not event_ids or history.memory.l2 is None:
            return decorated

        async with history.memory.memory_operation_guard():
            episodes = episode_members if episode_members is not None else await intersect_episode_members(
                history, episode_ids=[cluster["episode_id"] for cluster in clusters if cluster.get("episode_id")],
                event_ids=event_ids,
            )
            visible = set(event_ids)
            groups = [
                visible.intersection(episodes.get(cluster["episode_id"], ())) if cluster.get("episode_id")
                else visible.intersection(cluster.get("source_event_ids") or cluster.get("representative_event_ids") or [])
                for cluster in clusters
            ]
            cards = await experience_cards(history, event_ids=sorted(set().union(*groups)))
        # Pick an actual visible member for each link. The first original in
        # a mixed cluster may belong to a different experience, or none.
        by_event: dict[str, list[tuple[int, _LinkTarget]]] = defaultdict(list)
        for index, card in enumerate(cards):
            chapters = card["chapters"]
            stages = {
                key: position
                for position, chapter in enumerate(chapters) if chapter["chapter_id"]
                for key in chapter["event_ids"]
            }
            for order, event_id in enumerate(card["source_event_ids"]):
                if event_id in visible:
                    target = _LinkTarget(stages.get(event_id, len(chapters)), order, event_id)
                    by_event[event_id].append((index, target))
        for cluster, refs in zip(decorated, groups, strict=True):
            shared: dict[int, list[_LinkTarget]] = defaultdict(list)
            for ref in refs:
                for index, candidate in by_event[ref]:
                    shared[index].append(candidate)
            if not shared:
                continue
            matched = sorted(shared)
            links = []
            for index in matched:
                primary, *others = sorted(shared[index])
                link: dict[str, Any] = {
                    "experience_id": cards[index]["experience_id"],
                    "title": cards[index]["title"],
                    "event_id": primary.event_id,
                }
                if others:
                    link["other_event_ids"] = [entry.event_id for entry in others]
                links.append(link)
            cluster["experiences"] = links
            cluster["experience_id"] = links[0]["experience_id"]
            cluster["experience_title"] = links[0]["title"]
            chapters = cards[matched[0]]["chapters"]
            stage = min(shared[matched[0]]).chapter_position
            if stage < len(chapters):
                chapter = chapters[stage]
                cluster["experience_chapter_id"] = chapter["chapter_id"]
                cluster["experience_chapter_title"] = chapter["title"]
        return decorated
