"""Day links use real experience memberships and the requester's current authority."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock

import aiosqlite
import pytest

from magi.memory.hybrid_retrieval.retained_scope import RetainedSourceScope, bind_retained_scope
from magi.memory.personal_history import PersonalHistory
from magi.timeline.viewport_builder import TimelineViewportBuilder
from magi.timeline.viewport_experiences import TimelineExperienceLinker
from memory.test_durable_forgetting import _build_memory, _event


@pytest.fixture
async def history(tmp_path):
    memory = _build_memory(tmp_path)
    await memory.initialize(start_workers=False)
    try:
        yield PersonalHistory(memory, user_id="u1", client_id="local-owner")
    finally:
        await memory.shutdown()


async def _trip(history: PersonalHistory, *, chapter: str = "stage") -> None:
    await history.memory.l1.store(_event("event-1", timestamp=150))
    await history.memory.l1.store(replace(
        _event("event-2", timestamp=200), metadata_json={"local_only": True},
    ))
    async with aiosqlite.connect(history.memory.memory_db_path) as db:
        await db.executemany(
            """INSERT INTO experiences(experience_id,status,owner_id,user_label,user_pinned,
               time_start,time_end,source_event_count,created_at,updated_at)
               VALUES(?,'active','u1',?,?,100,200,?,1,1)""",
            [("trip", "My Shanghai Trip", 1, 2), ("plans", "Planning", 0, 1)],
        )
        await db.executemany(
            """INSERT INTO experience_members(experience_id,member_type,member_id,occurred_at,added_at)
               VALUES(?,'event',?,?,1)""",
            [("trip", "event-1", 150), ("trip", "event-2", 200), ("plans", "event-1", 150)],
        )
        await db.execute("""
            INSERT INTO episode_events(episode_id,event_id,added_at) VALUES('episode-1','event-1',1)
        """)
        await db.execute("""
            INSERT INTO experience_chapters(experience_id,chapter_id,position,title,summary,event_ids_json,created_at,updated_at)
            VALUES('trip',?,0,'Arrival','','["event-1"]',1,1)
        """, (chapter,))
        await db.commit()


async def test_links_require_exact_authorized_originals(history):
    await _trip(history)
    rows = [{"episode_id": "episode-1"}, {"episode_id": "other", "representative_event_ids": ["event-1"]},
            {"source_event_ids": ["event-2"]}, {"representative_event_ids": ["event-1"]}]
    linked = await TimelineExperienceLinker.decorate(rows, history=history, event_ids=["event-1", "event-2"])
    assert linked[0]["experiences"] == [
        {"experience_id": "trip", "title": "My Shanghai Trip", "event_id": "event-1"},
        {"experience_id": "plans", "title": "Planning", "event_id": "event-1"},
    ]
    assert linked[1] == rows[1]
    assert linked[2]["experience_id"] == "trip"
    assert "experience_chapter_id" not in linked[2]
    assert linked[3]["experiences"] == linked[0]["experiences"]
    assert "experiences" not in rows[0]

    # An inaccessible member outside the displayed day invalidates the entire experience.
    remote = PersonalHistory(history.memory, user_id="u1", client_id="paired")
    result = await TimelineExperienceLinker.decorate(rows, history=remote, event_ids=["event-1"])
    assert result[0]["experiences"] == [{"experience_id": "plans", "title": "Planning", "event_id": "event-1"}]
    assert result[2] == rows[2]
    with bind_retained_scope(RetainedSourceScope(("A",), lambda row: row["event_id"] == "event-1")):
        assert await TimelineExperienceLinker.decorate(rows, history=history, event_ids=["event-1"]) == result
    await history.memory.l1.mark_deleted("event-1")
    assert await TimelineExperienceLinker.decorate(rows, history=history, event_ids=["event-1", "event-2"]) == rows


async def test_mixed_cluster_links_each_experience_to_its_own_visible_member(history):
    await _trip(history)
    async with aiosqlite.connect(history.memory.memory_db_path) as db:
        await db.execute("""UPDATE experience_chapters SET event_ids_json='["event-2"]' WHERE chapter_id='stage'""")
        await db.commit()
    rows = [{"source_event_ids": ["unrelated", "event-1", "event-2"]}]
    linked, = await TimelineExperienceLinker.decorate(rows, history=history, event_ids=rows[0]["source_event_ids"])
    assert linked["experience_chapter_title"] == "Arrival"
    assert [link["event_id"] for link in linked["experiences"]] == ["event-2", "event-1"]
    assert linked["experiences"][0]["other_event_ids"] == ["event-1"]
    assert "other_event_ids" not in linked["experiences"][1]
    narrow, = await TimelineExperienceLinker.decorate(rows, history=history, event_ids=["event-1"])
    assert "experience_chapter_title" not in narrow
    assert all("other_event_ids" not in link for link in narrow["experiences"])
    assert [link["event_id"] for link in narrow["experiences"]] == ["event-1", "event-1"]


async def test_chapter_without_identity_is_not_linked(history):
    await _trip(history, chapter="")
    results = await TimelineExperienceLinker.decorate(
        [{"episode_id": "episode-1"}], history=history, event_ids=["event-1"],
    )
    assert results[0]["experience_id"] == "trip"
    assert "experience_chapter_id" not in results[0]


async def test_batch_reaches_members_beyond_500_and_experiences_beyond_200(history):
    for index in range(501):
        await history.memory.l1.store(_event(f"e{index}", timestamp=100 + index))
    async with aiosqlite.connect(history.memory.memory_db_path) as db:
        await db.executemany(
            """INSERT INTO experiences(experience_id,status,owner_id,time_start,time_end,source_event_count,created_at,updated_at)
               VALUES(?,'active','u1',100,600,?,1,1)""",
            [(f"x{index:03}", 1) for index in range(200)] + [("z", 501)],
        )
        await db.executemany(
            """INSERT INTO experience_members(experience_id,member_type,member_id,occurred_at,added_at)
               VALUES(?,'event',?,?,1)""",
            [(f"x{index:03}", "e0", 100) for index in range(200)]
            + [("z", f"e{index}", 100 + index) for index in range(501)],
        )
        await db.commit()
    history.originals = AsyncMock(wraps=history.originals)
    linked = await TimelineExperienceLinker.decorate(
        [{"source_event_ids": ["e0"]}, {"source_event_ids": ["e500"]}], history=history, event_ids=["e0", "e500"],
    )
    assert len(linked[0]["experiences"]) == 201
    assert linked[1]["experience_id"] == "z"
    history.originals.assert_awaited_once()


class _FakeL1Store:
    async def query_events(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return [
            {
                "event_id": "event-1",
                "timestamp": 150.0,
                "source": "chat",
                "content": "Discussed the trip.",
                "metadata": {
                    "activity_snapshot": {
                        "title": "Trip planning",
                        "summary": "Discussed the trip.",
                        "tags": ["trip"],
                        "entities": [],
                    }
                },
            }
        ]


class _ExperienceAwareL2Store:
    async def list_tom_assertions(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return []

    async def list_tom_snapshots(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return []

    async def list_episodes(self, **kwargs: Any) -> list[dict[str, Any]]:
        del kwargs
        return [
            {
                "episode_id": "episode-1",
                "episode_type": "activity",
                "time_start": 100.0,
                "time_end": 200.0,
                "label": "Trip planning",
                "summary": "Discussed the trip.",
                "dominant_mode": "chat",
                "primary_entity_ids": [],
                "source_event_count": 1,
            }
        ]


async def test_day_viewport_exposes_existing_experience_and_chapter_links(history):
    await _trip(history)
    builder = TimelineViewportBuilder(l1_store=_FakeL1Store(), l2_store=_ExperienceAwareL2Store())
    viewport = await builder.build_viewport(scale="day", start=0, end=300, history=history)

    cluster = viewport["clusters"][0]
    assert cluster["source_event_ids"] == ["event-1"]
    assert cluster["experience_id"] == "trip"
    assert cluster["experience_title"] == "My Shanghai Trip"
    assert cluster["experience_chapter_id"] == "stage"
    assert cluster["experience_chapter_title"] == "Arrival"
    assert len(cluster["experiences"]) == 2


async def test_simultaneous_nonmember_keeps_a_separate_return_target(history):
    await _trip(history)
    await history.memory.l1.store(_event("song", timestamp=150))
    events = await _FakeL1Store().query_events()
    events.append({"event_id": "song", "timestamp": 150.0, "source": "music", "content": "Evening"})
    l1 = _FakeL1Store()
    l1.query_events = AsyncMock(return_value=events)
    builder = TimelineViewportBuilder(l1_store=l1, l2_store=_ExperienceAwareL2Store())
    viewport = await builder.build_viewport(scale="day", start=0, end=300, history=history)
    episode, song = viewport["clusters"]
    assert episode["source_event_ids"] == ["event-1"]
    assert episode["source_types"] == ["chat"]
    assert song["source_event_ids"] == ["song"]
    assert "experiences" not in song


async def test_day_viewport_still_renders_when_experience_lookup_fails(history, monkeypatch):
    decorate = AsyncMock(side_effect=RuntimeError("Unavailable"))
    monkeypatch.setattr(TimelineExperienceLinker, "decorate", decorate)
    builder = TimelineViewportBuilder(l1_store=_FakeL1Store(), l2_store=_ExperienceAwareL2Store())
    viewport = await builder.build_viewport(scale="day", start=0, end=300, history=history)
    decorate.assert_awaited_once()
    assert len(viewport["clusters"]) == 1
    assert "experience_id" not in viewport["clusters"][0]
    assert "experiences" not in viewport["clusters"][0]


async def test_discard_only_generated_zero_count_text_before_projecting_day(history):
    await _trip(history)
    l2 = _ExperienceAwareL2Store()
    episode, = await l2.list_episodes()
    placeholder = "持续 0 个事件的活动片段"
    episode.update(summary=placeholder, user_note=f"Note about {placeholder}")
    l2.list_episodes = AsyncMock(return_value=[episode])
    builder = TimelineViewportBuilder(l1_store=_FakeL1Store(), l2_store=l2)
    viewport = await builder.build_viewport(scale="day", start=0, end=300, history=history)
    cluster, = viewport["clusters"]
    assert cluster["summary"] == viewport["episodes"][0]["summary"] == ""
    assert cluster["record_title"] == "Trip planning"
    assert cluster["user_note"] == f"Note about {placeholder}"
    assert episode["summary"] == placeholder
