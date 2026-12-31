"""Tests for the standout gate and consolidate_episodes integration."""

from __future__ import annotations

import time as _time
from unittest.mock import AsyncMock, MagicMock

import pytest

from magi.config.memory_models import MemoryL2EpisodeSettings
from magi.memory.l2.episode_formation import (
    _passes_standout_gate,
    consolidate_episodes,
    episode_type_for_event,
)


# ─── episode_type_for_event ──────────────────────────────────────────

@pytest.mark.parametrize(
    "expected_type,event_type",
    [
        pytest.param(
            "conversation",
            "UserMessage",
            id="episode_type_for_event_maps_user_message_to_conversation",
        ),
        pytest.param(
            "conversation",
            "AIResponse",
            id="episode_type_for_event_maps_ai_response_to_conversation",
        ),
        pytest.param(
            "session",
            "history_import.chat",
            id="episode_type_for_event_maps_history_import_chat_to_session",
        ),
        pytest.param("visit", "LocationVisit", id="episode_type_for_event_maps_location_to_visit"),
    ],
)
def test_episode_type_maps_event_kind(expected_type, event_type):
    assert episode_type_for_event(event_type) == expected_type


def test_episode_type_for_event_maps_unknown_to_activity():
    assert episode_type_for_event("ActionExecuted") == "activity"
    assert episode_type_for_event("") == "activity"
    assert episode_type_for_event("SomethingNobodyDefined") == "activity"


# ─── _passes_standout_gate ───────────────────────────────────────────

def _episode(**overrides):
    base = {
        "episode_id": "ep-1",
        "source_event_count": 10,
        "time_start": 0.0,
        "time_end": 60 * 60.0,  # 1 hour
        "primary_entity_ids": ["a", "b", "c"],
        "created_at": _time.time() - 3600,
        "status": "candidate",
        "episode_type": "activity",
    }
    base.update(overrides)
    return base


@pytest.mark.parametrize("event_count, expected", [(7, False), (10, True)])
def test_standout_gate_event_count_boundary(event_count, expected):
    assert _passes_standout_gate(_episode(source_event_count=event_count), MemoryL2EpisodeSettings()) is expected


def test_standout_gate_rejects_short_duration():
    ep = _episode(time_start=0.0, time_end=45 * 60 - 1)
    assert _passes_standout_gate(ep, MemoryL2EpisodeSettings()) is False


def test_standout_gate_rejects_sparse_mid_duration_episode():
    ep = _episode(source_event_count=10, time_start=0.0, time_end=30 * 60.0)
    assert _passes_standout_gate(ep, MemoryL2EpisodeSettings()) is False


def test_standout_gate_accepts_dense_short_episode():
    ep = _episode(source_event_count=24, time_start=0.0, time_end=15 * 60.0)
    assert _passes_standout_gate(ep, MemoryL2EpisodeSettings()) is True


def test_standout_gate_rejects_thin_entities():
    ep = _episode(primary_entity_ids=["only_one"])
    assert _passes_standout_gate(ep, MemoryL2EpisodeSettings()) is False


def test_standout_gate_handles_missing_fields():
    # Should not crash on missing or wrongly-typed fields
    assert _passes_standout_gate({}, MemoryL2EpisodeSettings()) is False
    assert _passes_standout_gate({"source_event_count": None}, MemoryL2EpisodeSettings()) is False
    assert _passes_standout_gate({
        "source_event_count": 99,
        "time_start": None,
        "time_end": None,
        "primary_entity_ids": "not-a-list",
    }, MemoryL2EpisodeSettings()) is False


# ─── consolidate_episodes integration ────────────────────────────────

@pytest.mark.asyncio
async def test_consolidate_promotes_and_marks_standout():
    """A mature, rich candidate gets promoted AND marked magi_standout."""
    now = _time.time()
    candidates = [
        _episode(
            episode_id="ep-rich",
            source_event_count=10,
            time_start=now - 7200,
            time_end=now - 3600,  # 1 hour duration
            primary_entity_ids=["a", "b", "c"],
            created_at=now - 7200,  # >30 min old
        ),
        _episode(
            episode_id="ep-thin",
            source_event_count=4,  # enough events for promotion, below the standout threshold
            time_start=now - 7200,
            time_end=now - 3600,
            primary_entity_ids=["a"],
            created_at=now - 7200,
        ),
    ]

    store = MagicMock()
    store.list_episodes = AsyncMock(side_effect=[
        candidates,         # for status="candidate"
        [],                 # for status="active"
        [],                 # for statuses=["candidate", "active"] (invalidate scan)
    ])
    store.update_episode = AsyncMock()
    store.list_episode_events = AsyncMock(return_value=[])
    store.add_episode_events = AsyncMock()

    stats = await consolidate_episodes(store)

    # Both candidates met the promotion gate (>=3 events, >=30 min old)
    assert stats.promoted == 2
    # Only the rich one met the standout gate (enough events plus duration/entity diversity)
    assert stats.standouts == 1

    # Verify update_episode was called with magi_standout for ep-rich only
    rich_calls = [c for c in store.update_episode.await_args_list if c.kwargs.get("episode_id") == "ep-rich"]
    thin_calls = [c for c in store.update_episode.await_args_list if c.kwargs.get("episode_id") == "ep-thin"]
    assert any(call.kwargs.get("magi_standout") is True for call in rich_calls)
    assert all("magi_standout" not in call.kwargs for call in thin_calls)

    # Both newly-promoted episodes (standout AND non-standout) are exposed so the
    # caller can eagerly generate an L3 episodic summary for each.
    assert set(stats.promoted_episode_ids) == {"ep-rich", "ep-thin"}


@pytest.mark.asyncio
async def test_consolidate_exposes_promoted_ids_real_store(tmp_path):
    """Against a real L2CognitionStore: only mature candidates land in promoted_episode_ids."""
    import sqlite3

    from magi.memory.l2.store import L2CognitionStore

    db_path = str(tmp_path / "l2.db")
    store = L2CognitionStore(db_path=db_path)
    await store.initialize()

    now = _time.time()

    # Mature candidate: enough events + old enough → should promote.
    await store.create_episode(
        episode_id="ep-mature",
        episode_type="activity",
        time_start=now - 7200,
        time_end=now - 3600,
        primary_entity_ids=["a", "b", "c"],
        source_event_count=10,
    )
    # Fresh candidate: enough events but created_at is "now" → blocked by age gate.
    await store.create_episode(
        episode_id="ep-fresh",
        episode_type="activity",
        time_start=now - 600,
        time_end=now,
        primary_entity_ids=["a", "b"],
        source_event_count=10,
    )

    # Backdate the mature candidate so it clears the minimum age (created_at is
    # not an updatable field via the store API).
    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE episodes SET created_at = ? WHERE episode_id = ?",
        (now - 7200, "ep-mature"),
    )
    conn.commit()
    conn.close()

    for episode_id in ("ep-mature", "ep-fresh"):
        assert (
            await store.add_episode_events(
                episode_id=episode_id, event_ids=[f"{episode_id}:{index}" for index in range(10)]
            )
            == 10
        )
        assert await store.count_episode_events(episode_id=episode_id) == 10

    stats = await consolidate_episodes(store)

    assert stats.promoted_episode_ids == ["ep-mature"]
    assert stats.promoted == 1
    reopened = L2CognitionStore(db_path=db_path)
    await reopened.initialize()
    mature = await reopened.get_episode(episode_id="ep-mature")
    fresh = await reopened.get_episode(episode_id="ep-fresh")
    assert mature["status"] == "active"
    assert mature["magi_standout"] is True
    assert fresh["status"] == "candidate"
    assert fresh["magi_standout"] is False
    for episode_id in ("ep-mature", "ep-fresh"):
        assert await reopened.count_episode_events(episode_id=episode_id) == 10


@pytest.mark.asyncio
async def test_assign_events_splits_multi_day_batch_by_time_gap(tmp_path):
    """One multi-event L2 batch spanning distant dates creates separate time-bounded episodes."""
    from magi.memory.l2.episode_formation import assign_events_to_episode
    from magi.memory.l2.models import EpisodeCandidateJob
    from magi.memory.l2.store import L2CognitionStore

    store = L2CognitionStore(db_path=str(tmp_path / "l2.db"))
    await store.initialize()

    day1 = 1_736_148_000.0
    day2 = day1 + 86_400.0 * 30  # 30 days later
    jobs = [
        EpisodeCandidateJob(
            event_id="evt-jan-1",
            event_timestamp=day1,
            entity_ids=["entity:budget"],
            episode_type_hint="session",
        ),
        EpisodeCandidateJob(
            event_id="evt-jan-2",
            event_timestamp=day1 + 1200.0,  # 20 min later (within 1h session gap)
            entity_ids=["entity:budget"],
            episode_type_hint="session",
        ),
        EpisodeCandidateJob(
            event_id="evt-feb-1",
            event_timestamp=day2,
            entity_ids=["entity:kanazawa"],
            episode_type_hint="session",
        ),
        EpisodeCandidateJob(
            event_id="evt-feb-2",
            event_timestamp=day2 + 600.0,  # 10 min later
            entity_ids=["entity:kanazawa"],
            episode_type_hint="session",
        ),
    ]

    last_ep = await assign_events_to_episode(store, jobs)
    assert last_ep is not None

    episodes = sorted(
        await store.list_episodes(status="candidate", limit=20),
        key=lambda item: item["time_start"],
    )
    assert len(episodes) == 2
    assert (episodes[0]["time_start"], episodes[0]["time_end"]) == (day1, day1 + 1200.0)
    assert episodes[0]["source_event_count"] == 2
    assert episodes[0]["primary_entity_ids"] == ["entity:budget"]
    assert (episodes[1]["time_start"], episodes[1]["time_end"]) == (day2, day2 + 600.0)
    assert episodes[1]["source_event_count"] == 2
    assert episodes[1]["primary_entity_ids"] == ["entity:kanazawa"]


@pytest.mark.asyncio
async def test_consolidate_promotes_recently_imported_historical_episode_immediately(tmp_path):
    """A freshly imported episode whose events ended in the past is already closed and matures immediately."""
    from magi.memory.l2.store import L2CognitionStore

    store = L2CognitionStore(db_path=str(tmp_path / "l2.db"))
    await store.initialize()

    now = _time.time()
    # Imported right now (created_at = now), but events happened 1 year ago.
    await store.create_episode(
        episode_id="ep-historical",
        episode_type="session",
        time_start=now - (365 * 86400) - 1800,
        time_end=now - (365 * 86400),
        primary_entity_ids=["entity:a", "entity:b"],
        source_event_count=4,
    )
    # Live episode occurring right now must remain candidate.
    await store.create_episode(
        episode_id="ep-live",
        episode_type="conversation",
        time_start=now - 300,
        time_end=now,
        primary_entity_ids=["entity:a"],
        source_event_count=4,
    )
    for ep_id in ("ep-historical", "ep-live"):
        await store.add_episode_events(
            episode_id=ep_id,
            event_ids=[f"{ep_id}:{i}" for i in range(4)],
        )

    stats = await consolidate_episodes(store)
    assert stats.promoted == 1
    assert stats.promoted_episode_ids == ["ep-historical"]
    assert (await store.get_episode(episode_id="ep-historical"))["status"] == "active"
    assert (await store.get_episode(episode_id="ep-live"))["status"] == "candidate"


def test_event_entity_map_includes_resolved_mentions_without_smearing_batch_events():
    """Resolved Phase 1 mentions attach per event without leaking across unrelated batch events."""
    from magi.memory.l2.models import L2BatchJob, ResolvedEntityMention
    from magi.memory.l2.pipeline import L2Pipeline
    from magi.memory.l2.pipeline.event_entity_map import build_event_entity_map

    event_map = build_event_entity_map(
        [{"subject_id": "user:local_user", "object_id": "place:kanazawa", "evidence_event_ids": ["evt-sep"]}],
        resolved_mentions=[
            ResolvedEntityMention(
                mention_text="磁力床垫",
                normalized_surface="磁力床垫",
                entity_type="hardware",
                resolved_entity_id="entity:mattress",
                confidence=0.95,
                evidence_event_ids=["evt-jun"],
            ),
            ResolvedEntityMention(
                mention_text="颈椎病",
                normalized_surface="颈椎病",
                entity_type="topic",
                resolved_entity_id="entity:cervical",
                confidence=0.95,
                evidence_event_ids=["evt-jun"],
            ),
            ResolvedEntityMention(
                mention_text="未解析",
                normalized_surface="未解析",
                entity_type="other",
                resolved_entity_id=None,
                confidence=0.5,
                evidence_event_ids=["evt-jun"],
            ),
        ],
    )
    assert event_map == {
        "evt-jun": ["entity:cervical", "entity:mattress"],
        "evt-sep": ["place:kanazawa", "user:local_user"],
    }

    job = L2BatchJob(
        job_id="batch-1",
        bucket_key="history-import:s1",
        flush_reason="test",
        estimated_tokens=0,
        events=[
            {"event_id": "evt-jun", "timestamp": 100.0, "event_type": "history_import.chat"},
            {"event_id": "evt-sep", "timestamp": 100_000.0, "event_type": "history_import.chat"},
            {"event_id": "evt-plain", "timestamp": 200_000.0, "event_type": "history_import.chat"},
        ],
    )
    candidate_jobs = L2Pipeline(None).workers._build_episode_candidate_jobs(
        job,
        result={
            "event_entity_map": event_map,
            "event_place_map": {"evt-sep": ["place:kanazawa"]},
            "event_topic_map": {"evt-jun": ["entity:cervical"]},
            "touched_place_ids": ["place:kanazawa"],
            "touched_topic_keys": ["entity:cervical"],
        },
        touched_entity_ids=["place:kanazawa", "user:local_user"],
    )
    by_id = {item.event_id: item for item in candidate_jobs}
    assert by_id["evt-jun"].entity_ids == ["entity:cervical", "entity:mattress"]
    assert by_id["evt-jun"].place_ids == []
    assert by_id["evt-jun"].topic_keys == ["entity:cervical"]
    assert by_id["evt-sep"].entity_ids == ["place:kanazawa", "user:local_user"]
    assert by_id["evt-sep"].place_ids == ["place:kanazawa"]
    assert by_id["evt-sep"].topic_keys == []
    # Unmatched events in a multi-event batch do not inherit entities/places from distant events.
    assert by_id["evt-plain"].entity_ids == []
    assert by_id["evt-plain"].place_ids == []
    assert by_id["evt-plain"].topic_keys == []
