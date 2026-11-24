"""Tests for session-scoped micro-state carryover and dynamic relationship norms."""

from __future__ import annotations

import json
import time

import pytest
import pytest_asyncio

from magi.memory.l0.attention_update_scheduler import AcceptedL0AttentionTurn
from magi.personality.growth_memory import GrowthMemoryEngine
from magi.personality.interaction_analyzer import InteractionObservation
from magi.personality.interaction_batch_analyzer import parse_interaction_batch
from magi.personality.interaction_observation_router import apply_interaction_observations
from magi.personality.interaction_persistence import (
    decode_interaction_analysis,
    encode_interaction_analysis,
)
from magi.personality.loader import PersonalityConfig
from magi.personality.self_memory import SelfMemory
from magi.personality.session_state import (
    SESSION_STATE_IDLE_EXPIRY_SECONDS,
    SessionStateEngine,
    SessionStateShift,
)
from magi.utils.runtime import RuntimePaths


@pytest_asyncio.fixture
async def stores(tmp_path, monkeypatch, ensure_db_schema):
    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)
    return paths


@pytest.mark.asyncio
async def test_session_state_shift_decay_expiry_and_isolation(stores) -> None:
    engine = SessionStateEngine(str(stores.emotional_db_path), persona_id="p1")
    await engine.init()
    t0 = 1_800_000_000.0

    # Set an active shift for session-a
    applied = await engine.apply_turn_outcome(
        outcome_id="out-1",
        user_id="u1",
        session_id="session-a",
        shift=SessionStateShift(state_tag="engaged", reason="聊到有意思的缓存架构", ttl_turns=2),
        now=t0,
    )
    assert applied is True

    # Replay with same outcome_id is a no-op
    replayed = await engine.apply_turn_outcome(
        outcome_id="out-1",
        user_id="u1",
        session_id="session-a",
        shift=SessionStateShift(state_tag="guarded", reason="should ignore", ttl_turns=3),
        now=t0 + 1,
    )
    assert replayed is False

    state = await engine.get_session_state("session-a", now=t0 + 10)
    assert state is not None
    assert state.state_tag == "engaged"
    assert state.ttl_turns == 2
    assert await engine.get_session_state("session-b", now=t0 + 10) is None

    # Another persona does not see p1's session state
    other_persona = SessionStateEngine(str(stores.emotional_db_path), persona_id="p2")
    assert await other_persona.get_session_state("session-a", now=t0 + 10) is None

    # Neutral turn decrements ttl_turns from 2 -> 1
    assert await engine.apply_turn_outcome(
        outcome_id="out-2",
        user_id="u1",
        session_id="session-a",
        shift=None,
        now=t0 + 60,
    )
    state = await engine.get_session_state("session-a", now=t0 + 65)
    assert state is not None and state.ttl_turns == 1

    # Next neutral turn decrements ttl_turns to 0 and clears row
    assert await engine.apply_turn_outcome(
        outcome_id="out-3",
        user_id="u1",
        session_id="session-a",
        shift=None,
        now=t0 + 120,
    )
    assert await engine.get_session_state("session-a", now=t0 + 125) is None

    # Idle expiry (> 30 minutes) clears state lazily
    assert await engine.apply_turn_outcome(
        outcome_id="out-4",
        user_id="u1",
        session_id="session-a",
        shift=SessionStateShift(state_tag="playful", reason="互损上头", ttl_turns=3),
        now=t0 + 200,
    )
    assert (
        await engine.get_session_state(
            "session-a",
            now=t0 + 200 + SESSION_STATE_IDLE_EXPIRY_SECONDS + 5,
        )
        is None
    )


@pytest.mark.asyncio
async def test_relationship_norms_deduplicate_cap_at_five_and_delete(stores) -> None:
    growth = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="p1")
    await growth.init()

    base_ts = 1_800_000_000.0
    for idx in range(7):
        saved = await growth.upsert_norm(
            user_id="u1",
            category="style" if idx % 2 == 0 else "boundary",
            content=f"默契规则 {idx}",
            evidence_text=f"证据 {idx}",
            confidence=0.85,
            now=base_ts + idx * 10,
        )
        assert saved is not None

    norms = await growth.list_norms("u1")
    assert len(norms) == 5
    # Newest 5 retained (indices 6..2)
    assert [item.content for item in norms] == [f"默契规则 {idx}" for idx in (6, 5, 4, 3, 2)]

    # Duplicate content updates existing row rather than adding a duplicate
    dup = await growth.upsert_norm(
        user_id="u1",
        category="style",
        content="默契规则 4",
        confidence=0.95,
        now=base_ts + 100,
    )
    assert dup is not None
    norms_after_dup = await growth.list_norms("u1")
    assert len(norms_after_dup) == 5
    assert norms_after_dup[0].content == "默契规则 4"

    # Invalid category is rejected
    assert (
        await growth.upsert_norm(
            user_id="u1",
            category="invalid",
            content="should fail",
            now=base_ts + 200,
        )
        is None
    )

    # Delete removes only the targeted norm
    assert await growth.delete_norm("u1", norms_after_dup[0].norm_id) is True
    assert await growth.delete_norm("u1", "nonexistent") is False
    assert len(await growth.list_norms("u1")) == 4


@pytest.mark.asyncio
async def test_batch_analyzer_persistence_and_observer_routing(stores) -> None:
    turn = AcceptedL0AttentionTurn(
        user_id="u1",
        session_id="sess-1",
        turn_id="turn-1",
        user_message="以后聊技术先说结论再展开，别绕弯子",
        assistant_response="行，以后先给结论",
        epoch=1,
    )
    raw = json.dumps(
        {
            "turns": [
                {
                    "turn_id": "turn-1",
                    "sentiment": 0.4,
                    "engagement": "high",
                    "complexity": 0.3,
                    "outcome": "success",
                    "satisfaction": "high",
                    "session_state_shift": {
                        "state_tag": "focused",
                        "reason": "约定好直接聊技术结论",
                        "ttl_turns": 2,
                    },
                    "memory_observations": [
                        {
                            "kind": "persona_relationship_signal",
                            "arguments": {
                                "signal_type": "shared_norm",
                                "category": "style",
                                "norm_text": "聊技术时先说结论再展开",
                                "evidence_text": "以后聊技术先说结论再展开",
                                "confidence": 0.9,
                            },
                        },
                        {
                            "kind": "persona_relationship_signal",
                            "arguments": {
                                "signal_type": "turning_point",
                                "evidence_text": "别绕弯子",
                                "confidence": 0.9,
                            },
                        },
                    ],
                }
            ],
            "attention_actions": [],
        }
    )

    parsed = parse_interaction_batch(raw, batch=(turn,), current_attention=[])
    assert parsed is not None
    encoded = encode_interaction_analysis(parsed, snapshot={"revision": 1, "items": []})
    decoded = decode_interaction_analysis(encoded, batch=(turn,))
    analysis = decoded.turn_analyses["turn-1"]
    assert analysis.session_state_shift == SessionStateShift(
        state_tag="focused",
        reason="约定好直接聊技术结论",
        ttl_turns=2,
    )

    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()

    await memory.process_turn_outcome(
        user_id="u1",
        user_message=turn.user_message,
        analysis=analysis,
        outcome_id="outcome-1",
        persona_id="seven-id",
        session_id="sess-1",
    )
    active_state = await memory.get_session_state("sess-1")
    assert active_state is not None
    assert active_state.state_tag == "focused"

    applied = await apply_interaction_observations(
        observations=analysis.memory_observations,
        outcome_id="outcome-1",
        user_id="u1",
        user_message=turn.user_message,
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-1",
        turn_id="turn-1",
    )
    assert applied is True
    norms = await memory.list_relationship_norms("u1")
    assert len(norms) == 1
    assert norms[0]["content"] == "聊技术时先说结论再展开"
    assert norms[0]["category"] == "style"

    milestones = await memory.get_milestones()
    assert any(item["title"] == "closeness_turning_point" for item in milestones)

    # Switching persona updates session_state_engine persona_id too
    await memory.reload_personality(
        "echo",
        personality_config=PersonalityConfig(name="Echo-01"),
        persona_id="echo-id",
    )
    assert await memory.get_session_state("sess-1") is None
    assert await memory.list_relationship_norms("u1") == []
