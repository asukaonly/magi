"""Build cloud selector inputs from current, permitted episode members."""

from __future__ import annotations

from typing import Any

from ...model_egress import MemoryModelEgress


async def cloud_seed_evidence(
    policy: MemoryModelEgress,
    seed: dict[str, Any],
    pack: dict[str, Any],
    *,
    l1_store: Any,
    l2_store: Any,
    episode_limit: int,
    user_query: str | None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    if l1_store is None or l2_store is None or not policy.allows(seed):
        return None
    visible: list[dict[str, Any]] = []
    trigger_ids = set(pack.get("trigger_episode_ids") or [])
    # Show the seed's own sources first when a busy period has many nearby episodes.
    candidates = sorted(
        pack.get("candidate_episodes") or [],
        key=lambda item: item.get("episode_id") not in trigger_ids,
    )
    for episode in candidates[:episode_limit]:
        projected = await _permitted_episode(policy, l1_store, l2_store, episode)
        if projected is not None:
            projected["_source_episode_id"] = projected["episode_id"]
            projected["episode_id"] = f"E{len(visible) + 1}"
            visible.append(projected)
    visible_triggers = [
        item["episode_id"] for item in visible if item["_source_episode_id"] in trigger_ids
    ]
    if not visible or (trigger_ids and not visible_triggers):
        return None
    # Stored seed labels and anchors can outlive edited episode memberships.
    # Only the manual draft path supplies a fresh, directly authored query.
    model_seed = {"seed_type": seed.get("seed_type"), "title": user_query}
    return model_seed, {"candidate_episodes": visible, "trigger_episode_ids": visible_triggers}


async def _permitted_episode(
    policy: MemoryModelEgress, l1_store: Any, l2_store: Any, episode: dict[str, Any],
) -> dict[str, Any] | None:
    episode_id = str(episode.get("episode_id") or "")
    if not episode_id or not policy.allows(episode):
        return None
    # A selector admits the whole episode. Validate every member, including
    # members beyond the usual preview limit, before sending any of its details.
    links = await l2_store.list_episode_events(episode_id=episode_id, limit=-1)
    ids = list(dict.fromkeys(str(link["event_id"]) for link in links))
    if not ids or len(ids) < int(episode.get("source_event_count") or 0):
        return None
    snippets: list[str] = []
    for offset in range(0, len(ids), 128):
        chunk = ids[offset:offset + 128]
        rows = {row["event_id"]: row for row in await l1_store.fetch_events(chunk)}
        for event_id in chunk:
            row = rows.get(event_id)
            if row is None or not policy.allows(row):
                return None
            if len(snippets) < 3:
                text = policy.prepare_text(str(row.get("content") or ""))
                if text:
                    snippets.append(text[:160])
    if not snippets:
        return None
    return {
        "episode_id": episode_id,
        "summary": "\n".join(snippets),
        "time_start": episode.get("time_start"),
        "time_end": episode.get("time_end"),
    }
