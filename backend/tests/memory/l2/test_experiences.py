"""Tests for L2 experience persistence."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from _shared.experience_records import ExperienceRecords


def test_l2_has_no_independent_experience_writer(tmp_path):
    from magi.memory.l2.store import L2CognitionStore

    store = L2CognitionStore(db_path=str(tmp_path / "memory.db"))
    for owner in (store, store.experiences):
        assert not {
            name
            for name in dir(owner)
            if "experience" in name
            and name.startswith(
                ("create_", "add_", "update_", "replace_", "annotate_", "edit_", "recompute_")
            )
        }
    assert not hasattr(store.experiences, "drafts")
    assert not hasattr(store.experiences, "seeds")


@pytest.mark.asyncio
async def test_annotation_versions_ignore_generated_updates_and_arbitrate_concurrent_edits(
    l2_store_with_schema,
):
    from magi.core.sqlite import sqlite_connection_async
    from magi.memory.application_errors import MemoryApplicationError
    from magi.memory.l2.experiences.curation_drafts import DraftStore

    store = DraftStore(l2_store_with_schema.db_path, "owner")
    draft_id = await store.create_draft("open", {}, {"a": 1})
    revision = (await store.read_draft(draft_id))["revision"]
    key = await store.confirm(draft_id, revision, "confirm", {"a": 1})
    original = await store.read(key)
    version = original["annotation_revision"]
    async with sqlite_connection_async(store.path) as db:
        await db.execute(
            "UPDATE experiences SET title='New generated recap' WHERE experience_id=?", (key,)
        )
        await db.commit()
    generated = await store.read(key)
    assert generated["annotation_revision"] == version
    assert generated["title"] == "New generated recap"
    edits = await asyncio.gather(
        *(
            store.annotate(key, version, {"user_label": title})
            for title in ("First device", "Second device")
        ),
        return_exceptions=True,
    )
    assert edits.count(None) == 1
    assert [err.reason for err in edits if isinstance(err, MemoryApplicationError)] == ["conflict"]
    current = await store.read(key)
    assert current["annotation_revision"] != version
    assert current["user_label"] in {"First device", "Second device"}
    assert current["title"] is None
    with pytest.raises(MemoryApplicationError, match="changed"):
        await store.annotate(key, version, {"user_cover_asset_ref": "stale-cover"})
    async with sqlite_connection_async(store.path) as db:
        await db.execute(
            "UPDATE experiences SET status='invalidated' WHERE experience_id=?", (key,)
        )
        await db.commit()
    with pytest.raises(MemoryApplicationError):
        await store.annotate(key, current["annotation_revision"], {"user_note": "stale"})


async def _insert_episodic_summary(
    store,
    *,
    episode_id: str,
    content: str,
    period_start: float,
    period_end: float,
    key_topics: list[str] | None = None,
    key_entities: list[dict[str, str]] | None = None,
) -> None:
    from magi.core.sqlite import sqlite_connection_async

    now = time.time()
    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            """
            INSERT INTO summaries(
                summary_id, summary_type, summary_category,
                period_start, period_end, content,
                key_topics, key_entities, source_event_ids, source_event_count,
                generated_by_model, generation_reason, insight_metadata,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"summary-{episode_id}",
                "thematic",
                "episodic",
                period_start,
                period_end,
                content,
                "[]",
                "[]",
                "[]",
                0,
                "test",
                "test:episodic",
                json.dumps(
                    {
                        "source_episode_id": episode_id,
                        "key_topics": key_topics or [],
                        "key_entities": key_entities or [],
                    },
                    ensure_ascii=False,
                ),
                now,
                now,
            ),
        )
        await db.commit()


@pytest.mark.asyncio
async def test_create_list_and_get_experience(l2_store_with_schema):
    from magi.memory.l2.store import L2CognitionStore

    store: L2CognitionStore = l2_store_with_schema
    await ExperienceRecords(store).create_experience(
        experience_id="exp-ai-tools",
        status="active",
        title="Evaluate AI coding tools",
        time_start=1000.0,
        time_end=2000.0,
        intent="Compare coding assistants",
        outcome="Narrowed the next tool choices",
        magi_interpretation="The user was choosing a future development workflow.",
        narrative_score=0.84,
        experience_type="work",
        primary_entity_ids=["software:codex", "software:claude-code"],
        primary_topic_keys=["ai-coding"],
        source_episode_count=2,
        source_event_count=5,
    )
    await ExperienceRecords(store).create_experience(
        experience_id="exp-old",
        status="hidden",
        title="Hidden older memory",
        time_start=100.0,
        time_end=200.0,
    )

    active = await store.list_experiences(status="active")

    assert [item["experience_id"] for item in active] == ["exp-ai-tools"]
    experience = await store.get_experience(experience_id="exp-ai-tools")
    assert experience is not None
    assert experience["title"] == "Evaluate AI coding tools"
    assert experience["status"] == "active"
    assert experience["time_start"] == 1000.0
    assert experience["time_end"] == 2000.0
    assert experience["intent"] == "Compare coding assistants"
    assert experience["outcome"] == "Narrowed the next tool choices"
    assert (
        experience["magi_interpretation"] == "The user was choosing a future development workflow."
    )
    assert experience["narrative_score"] == 0.84
    assert experience["experience_type"] == "work"
    assert experience["primary_entity_ids"] == ["software:codex", "software:claude-code"]
    assert experience["primary_topic_keys"] == ["ai-coding"]
    assert experience["source_episode_count"] == 2
    assert experience["source_event_count"] == 5
    before = dict(experience)
    assert (
        await ExperienceRecords(store).update_experience(
            experience_id="exp-ai-tools", user_cover_asset_ref="manual-entry-asset://cover.jpg"
        )
        is True
    )
    updated = await store.get_experience(experience_id="exp-ai-tools")
    assert updated["user_cover_asset_ref"] == "manual-entry-asset://cover.jpg"
    assert {
        key: updated[key]
        for key in before
        if key not in {"user_cover_asset_ref", "updated_at", "annotation_revision"}
    } == {
        key: value
        for key, value in before.items()
        if key not in {"user_cover_asset_ref", "updated_at", "annotation_revision"}
    }


@pytest.mark.asyncio
async def test_experience_memberships_recompute_counts_from_source_episodes(l2_store_with_schema):
    from magi.memory.l2.store import L2CognitionStore

    store: L2CognitionStore = l2_store_with_schema
    await store.create_episode(
        episode_id="ep-a",
        status="active",
        time_start=10.0,
        time_end=20.0,
        source_event_count=0,
    )
    await store.create_episode(
        episode_id="ep-b",
        status="active",
        time_start=30.0,
        time_end=50.0,
        source_event_count=0,
    )
    await store.add_episode_events(episode_id="ep-a", event_ids=["evt-1", "evt-2"])
    await store.add_episode_events(episode_id="ep-b", event_ids=["evt-2", "evt-3", "evt-4"])
    await ExperienceRecords(store).create_experience(
        experience_id="exp",
        status="active",
        title="Debug project",
        time_start=10.0,
        time_end=50.0,
    )

    added = await ExperienceRecords(store).add_experience_members(
        experience_id="exp",
        members=[
            {"member_type": "episode", "member_id": "ep-a", "role": "core", "confidence": 0.9},
            {
                "member_type": "episode",
                "member_id": "ep-b",
                "role": "supporting",
                "confidence": 0.7,
            },
        ],
    )
    counts = await ExperienceRecords(store).recompute_experience_counts(experience_id="exp")

    assert added == 2
    assert await store.count_experience_members(experience_id="exp") == 2
    assert counts == {"source_episode_count": 2, "source_event_count": 4}
    updated = await store.get_experience(experience_id="exp")
    assert updated is not None
    assert updated["source_episode_count"] == 2
    assert updated["source_event_count"] == 4

    members = await store.list_experience_members(experience_id="exp")
    assert [(item["member_type"], item["member_id"], item["role"]) for item in members] == [
        ("episode", "ep-a", "core"),
        ("episode", "ep-b", "supporting"),
    ]


@pytest.mark.asyncio
async def test_list_experiences_orders_newest_first(l2_store_with_schema):
    from magi.memory.l2.store import L2CognitionStore

    store: L2CognitionStore = l2_store_with_schema
    await ExperienceRecords(store).create_experience(
        experience_id="older",
        status="active",
        title="Older",
        time_start=100.0,
        time_end=150.0,
    )
    await ExperienceRecords(store).create_experience(
        experience_id="newer",
        status="active",
        title="Newer",
        time_start=200.0,
        time_end=250.0,
    )

    items = await store.list_experiences(status="active")

    assert [item["experience_id"] for item in items] == ["newer", "older"]












@pytest.mark.asyncio
async def test_forgotten_event_cannot_be_added_to_experience_seed(l2_store_with_schema):
    from magi.memory.l2.store import L2CognitionStore

    store: L2CognitionStore = l2_store_with_schema
    await store.forget_source_events(["evt-private"], reason="user_delete_event")
    seed_id = await ExperienceRecords(store).seeds.create_experience_seed(
        seed_id="seed-private-event",
        seed_type="manual",
        status="accepted",
        title="Private seed",
        created_by="user",
    )

    with pytest.raises(ValueError, match="forgotten"):
        await ExperienceRecords(store).seeds.add_experience_seed_evidence(
            seed_id=seed_id,
            evidence=[{"ref_type": "event", "ref_id": "evt-private"}],
        )
    assert await ExperienceRecords(store).seeds.list_experience_seed_evidence(seed_id=seed_id) == []




@pytest.mark.asyncio
async def test_forget_episode_stales_legacy_spaced_episode_group(l2_store_with_schema):
    from magi.memory.l2.store import L2CognitionStore

    store: L2CognitionStore = l2_store_with_schema
    for episode_id in ("ep-group-a", "ep-group-private"):
        await store.create_episode(
            episode_id=episode_id,
            status="active",
            time_start=100.0,
            time_end=200.0,
        )
    seed_id = await ExperienceRecords(store).seeds.create_experience_seed(
        seed_id="seed-spaced-group",
        seed_type="repeated_goal",
        status="candidate",
        title="Private grouped title",
        description="Private grouped description",
        source_ref_type="episode_group",
        source_ref_id="ep-group-a,ep-group-private",
    )
    from magi.core.sqlite import sqlite_connection_async

    async with sqlite_connection_async(store.db_path) as db:
        await db.execute(
            "UPDATE experience_seeds SET source_ref_id = ? WHERE seed_id = ?",
            ("ep-group-a,  ep-group-private", seed_id),
        )
        await db.commit()

    await store.forget_episode(episode_id="ep-group-private")

    seed = await ExperienceRecords(store).seeds.get_experience_seed(seed_id=seed_id)
    assert seed is not None
    assert seed["status"] == "stale"
    assert seed["title"] is None
    assert seed["description"] is None
    assert seed["source_ref_type"] is None
    assert seed["source_ref_id"] is None
