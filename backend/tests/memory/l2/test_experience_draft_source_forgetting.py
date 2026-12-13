"""Regression coverage for source-event cleanup of experience drafts."""

from __future__ import annotations

import sqlite3
import time

import aiosqlite
import pytest

from _shared.experience_records import ExperienceRecords

from _shared.memory_stores import build_memory_store
from magi.events.events import Event, EventLevel
from magi.memory.event_contracts import normalize_runtime_event
from magi.memory.l3.models import L3Candidate


@pytest.mark.asyncio
async def test_forgetting_each_trip_source_retracts_only_dependent_memories(tmp_path) -> None:
    memory = build_memory_store(persist_dir=str(tmp_path), enable_l0=False, enable_l4=False)
    await memory.initialize(start_workers=False)
    try:
        for source, event_id, content in (
            ("journal", "diary", "Wrote about the Kyoto garden"),
            ("photos", "photo", "Photographed the red maple"),
        ):
            await memory.l1.store(
                normalize_runtime_event(
                    Event(
                        type="SOURCE_EVENT",
                        source=source,
                        event_id=event_id,
                        data={"content": content, "user_id": "u1"},
                        level=EventLevel.INFO,
                        timestamp=150.0,
                        correlation_id=event_id,
                    )
                )
            )
        l2 = memory.l2
        await l2.create_episode(
            episode_id="walk", status="active", time_start=100.0, time_end=200.0
        )
        await l2.add_episode_events(episode_id="walk", event_ids=["diary", "photo"])
        await ExperienceRecords(l2).create_experience(
            experience_id="trip",
            title="Kyoto trip",
            status="active",
            time_start=100.0,
            time_end=200.0,
        )
        await ExperienceRecords(l2).add_experience_members(
            experience_id="trip",
            members=[
                {"member_type": "episode", "member_id": "walk"},
                {"member_type": "event", "member_id": "photo"},
            ],
        )
        chapters = [{"episode_ids": ["walk"], "event_ids": ["diary", "photo"]}]
        await ExperienceRecords(l2).drafts.replace_experience_chapters(experience_id="trip", chapters=chapters)
        await _create_draft(l2, draft_id="trip-draft", chapters=chapters)
        await _create_draft(l2, draft_id="photo-draft", chapters=[{"event_ids": ["photo"]}])
        await memory.l3.upsert_candidate(
            candidate=L3Candidate(
                content="The Kyoto walk combined the diary and the maple photograph.",
                summary_category="day",
                source_event_ids=["diary", "photo"],
            ),
            summary_overrides={"period_start": 100.0, "period_end": 200.0},
        )
        assert len(await memory.l3.search_summaries(query="Kyoto")) == 1
        assert len(await l2.list_experiences(status="active")) == 1
        assert len(await ExperienceRecords(l2).drafts.list_experience_drafts()) == 2

        async def forget(source_name):
            preview = await memory.preview_source_memory(source_name=source_name)
            return await memory.forget_source_memory(source_name=source_name, preview_token=preview.preview_token)

        assert (await forget("journal"))["l1_events_deleted"] == 1

        assert await memory.l1.query_events(source_filters=["journal"]) == []
        photos = await memory.l1.query_events(source_filters=["photos"])
        assert [item["event_id"] for item in photos] == ["photo"]
        assert await memory.l3.search_summaries(query="Kyoto") == []
        assert await l2.list_experiences(status="active") == []
        (chapter,) = await l2.list_experience_chapters(experience_id="trip")
        assert chapter["episode_ids"] == [] and chapter["event_ids"] == ["photo"]
        assert [item["draft_id"] for item in await ExperienceRecords(l2).drafts.list_experience_drafts()] == ["photo-draft"]
        assert (await l2.get_experience(experience_id="trip"))["source_event_count"] == 1
        assert (await forget("journal"))["l1_events_deleted"] == 0

        assert (await forget("photos"))["l1_events_deleted"] == 1
        assert (await forget("photos"))["l1_events_deleted"] == 0

        assert await memory.l1.query_events(source_filters=["photos"]) == []
        assert await ExperienceRecords(l2).drafts.list_experience_drafts() == []
        (chapter,) = await l2.list_experience_chapters(experience_id="trip")
        assert chapter["event_ids"] == []
        assert (await l2.get_experience(experience_id="trip"))["source_event_count"] == 0
        assert await memory.l3.search_summaries(query="Kyoto") == []
    finally:
        await memory.shutdown()


@pytest.mark.asyncio
async def test_failed_membership_retraction_rolls_back_draft_and_tombstone(l2_store_with_schema):
    store = l2_store_with_schema
    await store.create_episode(episode_id="walk", status="active", time_start=100.0, time_end=200.0)
    await store.add_episode_events(episode_id="walk", event_ids=["diary"])
    await _create_draft(store, draft_id="trip", chapters=[{"episode_ids": ["walk"]}])
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute("""
            CREATE TRIGGER interrupt_membership_retraction BEFORE DELETE ON episode_events
            BEGIN SELECT RAISE(ABORT, 'membership cleanup interrupted'); END
        """)
        await db.commit()

    with pytest.raises(sqlite3.IntegrityError, match="membership cleanup interrupted"):
        await store.forget_source_events(["diary"], reason="user_delete_event")
    assert not await store.is_source_event_tombstoned("diary")
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="trip") is not None
    assert [item["event_id"] for item in await store.list_episode_events(episode_id="walk")] == [
        "diary"
    ]


@pytest.mark.asyncio
async def test_source_forget_hides_episode_and_event_backed_drafts(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    await store.create_episode(
        episode_id="episode-forgotten",
        status="active",
        time_start=100.0,
        time_end=200.0,
        source_event_count=2,
    )
    await store.add_episode_events(
        episode_id="episode-forgotten",
        event_ids=["event-forgotten", "event-retained"],
    )
    await _create_draft(
        store,
        draft_id="draft-episode",
        chapters=[{"episode_ids": ["episode-forgotten"], "event_ids": []}],
    )
    await _create_draft(
        store,
        draft_id="draft-event",
        chapters=[],
        possible_evidence=[
            {
                "ref_type": "event",
                "ref_id": "event-forgotten",
                "restore_chapter": {"event_ids": ["event-forgotten"]},
            }
        ],
    )
    await _create_draft(
        store,
        draft_id="draft-unrelated",
        chapters=[{"episode_ids": [], "event_ids": ["event-unrelated"]}],
    )

    deleted = await store.forget_experience_drafts_for_source_events(
        [" event-forgotten ", "event-forgotten", ""],
    )

    assert deleted == 2
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-episode") is None
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-event") is None
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-unrelated") is not None
    assert [
        draft["draft_id"] for draft in await ExperienceRecords(store).drafts.list_experience_drafts(status="editing")
    ] == ["draft-unrelated"]
    assert await store.forget_experience_drafts_for_source_events(["event-forgotten"]) == 0
    assert await store.forget_experience_drafts_for_source_events([]) == 0


@pytest.mark.asyncio
async def test_source_forget_drops_unreadable_draft_fail_closed(
    l2_store_with_schema,
) -> None:
    store = l2_store_with_schema
    now = time.time()
    async with aiosqlite.connect(store.db_path) as db:
        await db.execute(
            """
            INSERT INTO experience_drafts(
                draft_id, status, query_text, title, one_sentence_review,
                time_start, time_end, chapters_json, possible_evidence_json,
                excluded_evidence_json, created_at, updated_at
            ) VALUES (?, 'editing', 'query', 'title', 'review', 1, 2,
                      ?, '[]', '[]', ?, ?)
            """,
            ("draft-corrupt", "not-json", now, now),
        )
        await db.commit()

    deleted = await store.forget_experience_drafts_for_source_events(["event-any"])

    assert deleted == 1
    assert await ExperienceRecords(store).drafts.get_experience_draft(draft_id="draft-corrupt") is None


async def _create_draft(
    store,
    *,
    draft_id: str,
    chapters: list[dict[str, object]],
    possible_evidence: list[dict[str, object]] | None = None,
) -> None:
    await ExperienceRecords(store).drafts.create_experience_draft(
        draft_id=draft_id,
        query_text=f"query-{draft_id}",
        title=f"title-{draft_id}",
        one_sentence_review=f"review-{draft_id}",
        time_start=100.0,
        time_end=200.0,
        chapters=chapters,
        possible_evidence=possible_evidence or [],
    )
