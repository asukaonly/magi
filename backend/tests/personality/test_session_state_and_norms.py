"""Tests for session-scoped micro-state carryover and dynamic relationship norms."""

from __future__ import annotations

from _shared.memory_events import projected_event
import json
import time

import pytest
import pytest_asyncio

from magi.memory.l0.attention_update_scheduler import AcceptedL0AttentionTurn
from magi.personality.growth_memory import GrowthMemoryEngine, MilestoneType
from magi.personality.interaction_analyzer import InteractionObservation
from magi.personality.interaction_batch_analyzer import parse_interaction_batch
from magi.personality.interaction_observation_router import apply_interaction_observations, select_turn_observations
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
async def test_relationship_norms_deduplicate_cap_soft_rules_separately_and_delete(stores) -> None:
    growth = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="p1")
    await growth.init()

    base_ts = 1_800_000_000.0
    for idx in range(13):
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
    assert len(norms) == 11
    # All six boundaries remain accessible independently of the five soft conventions.
    assert [item.content for item in norms] == [f"默契规则 {idx}" for idx in (11, 9, 7, 5, 3, 1, 12, 10, 8, 6, 4)]
    assert await growth.list_norms("u1", limit=5) == norms[:5]

    # Duplicate content updates existing row rather than adding a duplicate
    dup = await growth.upsert_norm(
        user_id="u1",
        category="style",
        content="默契规则 4",
        confidence=0.95,
        now=base_ts + 200,
    )
    assert dup is not None
    norms_after_dup = await growth.list_norms("u1")
    assert len(norms_after_dup) == 11
    assert [item.content for item in norms_after_dup] == [f"默契规则 {idx}" for idx in (11, 9, 7, 5, 3, 1, 4, 12, 10, 8, 6)]

    # A late independent confirmation returns the same projection readers will see.
    late = await growth.upsert_norm(
        user_id="u1", category="style", content="默契规则 4", evidence_text="早先的证据",
        confidence=0.75, source_turn_id="earlier", now=base_ts + 5,
    )
    assert late == (await growth.list_norms("u1"))[6]
    assert late.evidence_text == dup.evidence_text
    evicted = await growth.upsert_norm(
        user_id="u1", category="style", content="更早的默契", now=base_ts - 10,
    )
    assert evicted is None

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
    assert len(await growth.list_norms("u1")) == 10


@pytest.mark.asyncio
async def test_boundary_norms_survive_overflow_of_new_shared_moments_and_active_days_count_unique_dates(
    stores,
) -> None:
    from dataclasses import asdict
    from magi.personality.turn_planner import resolve_closeness_stage

    growth = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="p1")
    await growth.init()

    base_ts = 1_800_000_000.0
    saved_boundary = await growth.upsert_norm(
        user_id="u1",
        category="boundary",
        content="别拿熬夜开玩笑",
        evidence_text="别拿我熬夜开玩笑",
        confidence=0.85,
        now=base_ts,
    )
    assert saved_boundary is not None

    for idx in range(6):
        await growth.upsert_norm(
            user_id="u1",
            category="shared_moment",
            content=f"共同梗 {idx}",
            evidence_text=f"共同梗原话 {idx}",
            confidence=0.95,
            now=base_ts + (idx + 1) * 60,
        )

    retained = await growth.list_norms("u1")
    assert len(retained) == 6
    assert retained[0].category == "boundary"
    assert retained[0].content == "别拿熬夜开玩笑"

    # Chatting on day 1 and day 30 counts as 2 active days, not 30
    day1 = 1_767_225_600.0  # 2026-01-01T00:00:00Z
    day30 = day1 + 29 * 86400.0
    await growth.apply_turn_outcome(
        outcome_id="day1-1",
        user_id="u1",
        outcome="success",
        sentiment=0.5,
        notes="",
        milestones={},
        now=day1,
    )
    await growth.apply_turn_outcome(
        outcome_id="day1-2",
        user_id="u1",
        outcome="success",
        sentiment=0.5,
        notes="",
        milestones={},
        now=day1 + 3600.0,
    )
    await growth.apply_turn_outcome(
        outcome_id="day30-1",
        user_id="u1",
        outcome="success",
        sentiment=0.5,
        notes="",
        milestones={},
        now=day30,
    )
    profile = await growth.get_relationship("u1")
    assert profile is not None
    assert len(profile.active_dates) == 2
    stage, active_days, _ = resolve_closeness_stage(asdict(profile))
    assert stage == "initial"
    assert active_days == 2


@pytest.mark.parametrize(("message", "evidence", "accepted"), [
    ("Я доверяю тебе.", "Я доверяю тебе.", True),
    ("믿어요.", "믿어요.", True),
    ("信。", "信。", True),
    ("I trust you.", "I trust you.", True),
    ('"I trust you."', '"I trust you."', False),
    ("“信。”", "“信。”", False),
    ("I never said I trust you.", "I trust you.", False),
    ("I  trust you.", "I trust you.", False),
    ("I TRUST YOU.", "I trust you.", False),
    ("> I trust you.", "> I trust you.", False),
    ("    I trust you.", "I trust you.", False),
    ("assistant: I trust you.", "assistant: I trust you.", False),
    ("Don't record this. I trust you.", "Don't record this. I trust you.", False),
])
def test_trust_change_requires_the_original_author_statement(message, evidence, accepted):
    turn = AcceptedL0AttentionTurn("u", "session", "turn", message, "OK", 1)
    row = dict(turn_id="turn", outcome="success", memory_observations=[
        dict(kind="persona_relationship_signal", arguments=dict(
            signal_type="trust_delta", trust_delta=0.1, confidence=0.9, evidence_text=evidence,
        )),
    ])
    parsed = parse_interaction_batch(json.dumps({"turns": [row]}), batch=(turn,), current_attention=[])
    assert parsed
    frozen = encode_interaction_analysis(parsed, snapshot={"items": []})
    decoded = decode_interaction_analysis(frozen, batch=(turn,))
    assert bool(decoded.turn_analyses["turn"].memory_observations) == accepted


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
                                "duration": "ongoing",
                                "evidence_text": turn.user_message,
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
    assert norms[0]["content"] == turn.user_message
    assert norms[0]["category"] == "style"

    milestones = await memory.get_milestones()
    assert all(item["title"] != "closeness_turning_point" for item in milestones)

    # Switching persona replaces engines rather than leaking state across personas
    await memory.reload_personality(
        "echo",
        personality_config=PersonalityConfig(name="Echo-01"),
        persona_id="echo-id",
    )
    assert await memory.get_session_state("sess-1") is None
    assert await memory.list_relationship_norms("u1") == []


@pytest.mark.asyncio
async def test_persona_switch_mid_write_does_not_reassign_in_flight_outcome(
    stores,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio
    import sqlite3

    from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS
    from magi.personality.session_state import SessionStateEngine as RealSessionStateEngine
    from dataclasses import replace

    memory = SelfMemory("persona-a", persona_id="persona-a", personality_config=PersonalityConfig(name="A"))
    await memory.init()

    entered = asyncio.Event()
    proceed = asyncio.Event()
    original_apply = RealSessionStateEngine.apply_turn_outcome

    async def paused_apply(self, **kwargs):
        entered.set()
        await proceed.wait()
        return await original_apply(self, **kwargs)

    monkeypatch.setattr(RealSessionStateEngine, "apply_turn_outcome", paused_apply)

    analysis = replace(
        DEFAULT_ANALYSIS,
        session_state_shift=SessionStateShift(
            state_tag="playful",
            reason="和 A 刚开完玩笑",
            ttl_turns=2,
        ),
    )

    write_task = asyncio.create_task(
        memory.process_turn_outcome(
            user_id="u1",
            analysis=analysis,
            outcome_id="outcome-race-1",
            persona_id="persona-a",
            session_id="sess-race",
        )
    )
    await entered.wait()

    # Switch active persona to B while A's write is paused waiting on SQLite
    await memory.reload_personality(
        "persona-b",
        personality_config=PersonalityConfig(name="B"),
        persona_id="persona-b",
    )
    proceed.set()
    assert await write_task is True

    with sqlite3.connect(stores.emotional_db_path) as db:
        state_owners = db.execute("SELECT persona_id, state_tag FROM session_micro_states").fetchall()
        receipt_owners = db.execute("SELECT persona_id, outcome_id FROM persona_outcome_receipts").fetchall()
    assert state_owners == [("persona-a", "playful")]
    assert receipt_owners == [("persona-a", "outcome-race-1")]
    assert await memory.get_session_state("sess-race") is None


@pytest.mark.asyncio
async def test_only_frozen_authored_conditions_can_grant_a_milestone(stores, monkeypatch):
    from dataclasses import replace

    from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS
    from magi.personality.feature_flags import PersonalityFeatureFlags

    config = PersonalityConfig(name="Translated")
    source = PersonalityConfig(name="Original")
    config.translations["zh"] = source
    source.closeness_growth.turning_point = "Resolved a hard disagreement"
    config.closeness_growth.turning_point = "Presentation text"
    memory = SelfMemory("translated", persona_id="one", personality_config=config)
    await memory.init()
    message = "We resolved our disagreement."
    turn = AcceptedL0AttentionTurn("u", "s", "t", message, "OK.", 1, incoming_fact_kind="user_message")
    key = "closeness_turning_point"
    conditions = {key: config.growth_source.closeness_growth.turning_point}
    observations = [
        InteractionObservation("persona_relationship_signal", {
            "signal_type": signal, "milestone_key": key, "evidence_text": message, "confidence": 0.99,
        }) for signal in ("milestone", "turning_point")
    ]
    assert not await apply_interaction_observations(
        observations=observations, outcome_id="side", user_id="u", user_message=message,
        unified_memory=None, self_memory=memory, persona_id="one",
    )
    assert not await memory.get_milestones(user_id="u")

    frozen = {
        "milestone_conditions": conditions, "attention_base": [],
        "analysis": {"turns": [{
            "turn_id": "t", "outcome": "success", "milestone_keys": [key, "invented"],
        }]},
    }
    analysis = decode_interaction_analysis(frozen, batch=(turn,)).turn_analyses["t"]
    assert analysis.milestone_keys == [key]
    assert await memory.process_turn_outcome(
        outcome_id="first", user_id="u", analysis=analysis, milestone_conditions=conditions,
    )
    await memory.process_turn_outcome(
        outcome_id="unconfigured", user_id="u", analysis=replace(DEFAULT_ANALYSIS, milestone_keys=["invented"]),
    )
    milestone, = await memory.get_milestones(MilestoneType.SPECIAL, user_id="u")
    assert milestone["description"].endswith(source.closeness_growth.turning_point)
    monkeypatch.setattr(
        "magi.personality.feature_flags.get_personality_feature_flags",
        lambda: PersonalityFeatureFlags(state_memory_enabled=False, state_transition_enabled=True),
    )
    assert await memory.get_milestones(user_id="u") == []
    assert not await memory.process_turn_outcome(
        outcome_id="later", user_id="u", analysis=analysis, milestone_conditions=conditions,
    )
    engine = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="one")
    assert len(await engine.get_milestones(MilestoneType.SPECIAL, user_id="u")) == 1


@pytest.mark.asyncio
async def test_disabled_relationship_memory_skips_first_use_and_switch_milestones(stores, monkeypatch):
    from magi.personality.feature_flags import PersonalityFeatureFlags

    monkeypatch.setattr(
        "magi.personality.feature_flags.get_personality_feature_flags",
        lambda: PersonalityFeatureFlags(state_memory_enabled=False, state_transition_enabled=True),
    )
    memory = SelfMemory("first", persona_id="one", personality_config=PersonalityConfig(name="First"))
    await memory.init()
    await memory.reload_personality("second", persona_id="two", personality_config=PersonalityConfig(name="Second"))
    for owner in ("one", "two"):
        engine = GrowthMemoryEngine(str(stores.growth_db_path), persona_id=owner)
        assert await engine.get_milestones() == []


@pytest.mark.asyncio
async def test_disabling_state_memory_blocks_relationship_norms_while_keeping_carryover(
    stores,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from dataclasses import replace
    from magi.personality.feature_flags import PersonalityFeatureFlags
    from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS

    monkeypatch.setattr(
        "magi.personality.feature_flags.get_personality_feature_flags",
        lambda: PersonalityFeatureFlags(state_memory_enabled=False, state_transition_enabled=True),
    )

    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()

    analysis = replace(
        DEFAULT_ANALYSIS,
        session_state_shift=SessionStateShift(
            state_tag="focused",
            reason="专注排错中",
            ttl_turns=2,
        ),
    )
    assert await memory.process_turn_outcome(
        user_id="u1",
        analysis=analysis,
        outcome_id="out-switch-1",
        persona_id="seven-id",
        session_id="sess-switch",
    ) is True

    observations = [
        InteractionObservation(
            kind="persona_relationship_signal",
            arguments={
                "signal_type": "shared_norm",
                "category": "style",
                "duration": "ongoing",
                "evidence_text": "以后聊技术先说结论再展开",
                "confidence": 0.92,
            },
        ),
        InteractionObservation(
            kind="persona_relationship_signal",
            arguments={
                "signal_type": "turning_point",
                "evidence_text": "以后聊技术先说结论再展开",
                "confidence": 0.92,
            },
        ),
    ]
    applied = await apply_interaction_observations(
        observations=observations,
        outcome_id="out-switch-1",
        user_id="u1",
        user_message="以后聊技术先说结论再展开",
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-switch",
        turn_id="turn-switch-1",
    )
    assert applied is False
    assert await memory.get_session_state("sess-switch") is not None
    assert await memory.get_relationship("u1") is None
    assert await memory.list_relationship_norms("u1") == []
    assert not any(m["title"] == "closeness_turning_point" for m in await memory.get_milestones())
    session_engine = SessionStateEngine(str(stores.emotional_db_path), persona_id="seven-id")
    assert await session_engine.get_session_state("sess-switch") is not None
    monkeypatch.setattr(
        "magi.personality.feature_flags.get_personality_feature_flags",
        lambda: PersonalityFeatureFlags(state_memory_enabled=True, state_transition_enabled=False),
    )
    assert await memory.get_session_state("sess-switch") is None
    await memory.clear_session_state("sess-switch")
    assert await session_engine.get_session_state("sess-switch") is None


@pytest.mark.asyncio
async def test_forgetting_source_event_removes_relationship_norm_and_scrubs_evidence(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
    ensure_db_schema,
) -> None:
    from _shared.sqlite_privacy import assert_sqlite_fragment_absent
    from unittest.mock import AsyncMock, Mock
    from magi.bootstrap.context import RuntimeBootstrapContext
    from magi.bootstrap.runtime_worker_builder import build_runtime_worker_modules
    from magi.awareness.source_store import SourceStore
    from magi.chat.storage.sqlite_store import SqliteChatRepository
    from magi.config.models import AppConfig
    from magi.events.events import EventTypes
    from magi.memory.l1.storage.events import SqliteMemoryEventRepository

    paths = RuntimePaths(base_dir=tmp_path)
    ensure_db_schema("emotional", paths.emotional_db_path)
    ensure_db_schema("growth_memory", paths.growth_db_path)
    ensure_db_schema("memory_shared", paths.memory_db_path)
    ensure_db_schema("l1", paths.l1_memory_db_path)
    ensure_db_schema("personal_tasks", paths.personal_tasks_db_path)
    ensure_db_schema("chat", paths.chat_db_path)
    monkeypatch.setattr("magi.personality.self_memory.get_runtime_paths", lambda: paths)

    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()

    secret_quote = "以后别拿我周末一个人去城南那家旧医院复诊开玩笑"
    kept_quote = "以后技术讨论先给结论再展开细节"

    assert await apply_interaction_observations(
        observations=[
            InteractionObservation(
                kind="persona_relationship_signal",
                arguments={
                    "signal_type": "shared_norm",
                    "category": "boundary",
                    "duration": "ongoing",
                    "evidence_text": secret_quote,
                    "confidence": 0.9,
                },
            )
        ],
        outcome_id="out-forget-1",
        user_id="u1",
        user_message=secret_quote,
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-forget",
        turn_id="turn-forget-1",
        source_event_ids=("evt-forget-1",),
    ) is True
    assert await apply_interaction_observations(
        observations=[
            InteractionObservation(
                kind="persona_relationship_signal",
                arguments={
                    "signal_type": "shared_norm",
                    "category": "style",
                    "duration": "ongoing",
                    "evidence_text": kept_quote,
                    "confidence": 0.9,
                },
            )
        ],
        outcome_id="out-keep-1",
        user_id="u1",
        user_message=kept_quote,
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-keep",
        turn_id="turn-keep-1",
        source_event_ids=("evt-keep-1",),
    ) is True

    context = RuntimeBootstrapContext()
    context.core.runtime_paths = paths
    context.chat.store = SqliteChatRepository(db_path=str(paths.chat_db_path))
    context.plugins.source_store = SourceStore(paths.runtime_dir / "plugin_sources.db")
    context.core.config = AppConfig()
    context.llm.scenario_llm_pool = Mock()
    context.message_bus.message_bus = Mock(subscribe=AsyncMock(), unsubscribe=AsyncMock())
    context.plugins.plugin_projection_service = Mock()
    context.memory.event_repository = SqliteMemoryEventRepository(str(paths.l1_memory_db_path))
    monkeypatch.setattr("magi.memory.lifecycle.get_llm_usage_store", lambda: AsyncMock())
    module = next(m for m in build_runtime_worker_modules(context) if m.name == "runtime_memory")
    await module.init()
    try:
        runtime_memory = context.memory.unified_memory
        for key, quote in (("forget", secret_quote), ("keep", kept_quote)):
            await runtime_memory.l1.store(projected_event(
                event_type=EventTypes.USER_MESSAGE, source='chat', author_type="user", content=quote,
                user_id='u1', session_id=f'sess-{key}', turn_id=f'turn-{key}-1', event_id=f'evt-{key}-1',
            ))
        assert await runtime_memory.forget_source_event("evt-forget-1")
        remaining = await memory.list_relationship_norms("u1")
        assert [item["content"] for item in remaining] == [kept_quote]
        assert_sqlite_fragment_absent(paths.growth_db_path, secret_quote)

        await runtime_memory.forget_chat_session_sources(user_id="u1", session_id="sess-keep")
        assert await memory.list_relationship_norms("u1") == []
    finally:
        await module.shutdown()


@pytest.mark.asyncio
async def test_ungrounded_or_fabricated_shared_norms_are_rejected(stores) -> None:
    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()

    # Case 1: Model expands a 1-char reply ("好") into a fabricated directive
    applied_expanded = await apply_interaction_observations(
        observations=[
            InteractionObservation(
                kind="persona_relationship_signal",
                arguments={
                    "signal_type": "shared_norm",
                    "category": "style",
                    "duration": "ongoing",
                    "evidence_text": "好，以后都用英文",
                    "confidence": 0.95,
                },
            )
        ],
        outcome_id="out-fab-1",
        user_id="u1",
        user_message="好",
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-1",
        turn_id="turn-fab-1",
    )
    assert applied_expanded is False

    # An authentic substring still cannot authorize a partial rule.
    applied_unrelated = await apply_interaction_observations(
        observations=[
            InteractionObservation(
                kind="persona_relationship_signal",
                arguments={
                    "signal_type": "shared_norm",
                    "category": "style",
                    "duration": "ongoing",
                    "evidence_text": "今天加班好累啊",
                    "confidence": 0.95,
                },
            )
        ],
        outcome_id="out-fab-2",
        user_id="u1",
        user_message="今天加班好累啊，晚点再聊",
        unified_memory=None,
        self_memory=memory,
        persona_id="seven-id",
        session_id="sess-1",
        turn_id="turn-fab-2",
    )
    assert applied_unrelated is False
    assert await memory.list_relationship_norms("u1") == []


@pytest.mark.asyncio
async def test_session_carryover_uses_turn_accepted_at_and_ignores_stale_out_of_order_turns(
    stores,
) -> None:
    from dataclasses import replace
    from magi.personality.interaction_analyzer import DEFAULT_ANALYSIS

    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()

    old_turn_ts = time.time() - SESSION_STATE_IDLE_EXPIRY_SECONDS - 600.0
    stale_analysis = replace(
        DEFAULT_ANALYSIS,
        session_state_shift=SessionStateShift(
            state_tag="playful",
            reason="一小时前开的玩笑",
            ttl_turns=3,
        ),
    )
    await memory.process_turn_outcome(
        user_id="u1",
        analysis=stale_analysis,
        outcome_id="out-backlog-old",
        persona_id="seven-id",
        session_id="sess-backlog",
        accepted_at=old_turn_ts,
    )
    # Because updated_at is anchored to old_turn_ts, reading at wall clock expires immediately
    assert await memory.get_session_state("sess-backlog") is None

    # Newer turn sets state, then an out-of-order older turn arrives and must not overwrite or decay it
    recent_ts = time.time() - 10.0
    newer_analysis = replace(
        DEFAULT_ANALYSIS,
        session_state_shift=SessionStateShift(
            state_tag="focused",
            reason="正在查线上 bug",
            ttl_turns=2,
        ),
    )
    await memory.process_turn_outcome(
        user_id="u1",
        analysis=newer_analysis,
        outcome_id="out-newer",
        persona_id="seven-id",
        session_id="sess-order",
        accepted_at=recent_ts,
    )
    await memory.process_turn_outcome(
        user_id="u1",
        analysis=stale_analysis,
        outcome_id="out-older-late",
        persona_id="seven-id",
        session_id="sess-order",
        accepted_at=recent_ts - 120.0,
    )
    active = await memory.get_session_state("sess-order")
    assert active is not None
    assert active.state_tag == "focused"
    assert active.ttl_turns == 2




def _select_norm(message: str, evidence: str, duration: str | None) -> list[InteractionObservation]:
    proposal = InteractionObservation("persona_relationship_signal", {
        "signal_type": "shared_norm", "category": "style", "evidence_text": evidence,
        "confidence": 0.9, "duration": duration,
    })
    return select_turn_observations([proposal], user_message=message, ordinary_budget=0)


@pytest.mark.parametrize(("message", "evidence", "duration"), [
    ("以后不要用英文回复", "以后用英文回复", "ongoing"),
    ("不是让你以后都用英文回复，我是让你把引用保留原文。", "以后都用英文回复", "ongoing"),
    ("工作邮件用英文，平时用中文。", "平时用英文，工作邮件用中文。", "ongoing"),
    ("只在我问到时给建议。", "每次都给建议。", "ongoing"),
    ("今天别跟我开玩笑。", "今天别跟我开玩笑。", "ongoing"),
    ("I am working.", "I am working.", "session"),
    ("好", "好", "once"),
    ("Okay", "Okay", None),
    ("...", "...", "ongoing"),
    ("Don't save this rule.", "Don't save this rule.", "ongoing"),
])
def test_partial_or_unbounded_shared_norms_are_skipped(message, evidence, duration):
    assert not _select_norm(message, evidence, duration)


@pytest.mark.asyncio
async def test_forgetting_withdraws_only_the_matching_confirmation(stores):
    from _shared.sqlite_privacy import assert_sqlite_fragment_absent
    growth = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="p")
    for number, quote in enumerate(["evidence one", "evidence two"]):
        await growth.upsert_norm(user_id="u", category="style", content="Answer briefly",
                                 evidence_text=quote, confidence=0.8 + number / 10,
                                 source_turn_id=f"turn-{number}", source_session_id=f"session-{number}")
    assert await growth.forget_norm_sources(["turn-1"]) == 1
    norm, = await growth.list_norms("u")
    assert (norm.evidence_text, norm.content, norm.confidence) == ("evidence one", "Answer briefly", 0.8)
    assert_sqlite_fragment_absent(stores.growth_db_path, "evidence two")
    assert await growth.forget_norm_sources(["turn-0"]) == 1
    assert await growth.list_norms("u") == []


@pytest.mark.asyncio
async def test_empty_watermark_and_batches_do_not_resurrect_old_shifts(stores):
    from magi.personality.session_state import SessionStateOutcome
    engine = SessionStateEngine(str(stores.emotional_db_path), persona_id="p")
    shift = SessionStateShift("playful", "a joke", 1)

    def turn(id_, at, value):
        return SessionStateOutcome(id_, "u", "s", at, value, id_)

    await engine.apply_batch((turn("b", 100, None),))
    await engine.apply_batch((turn("a", 100, shift),))
    assert await engine.get_session_state("s", now=100) is None
    batch = (turn("early", 101, shift), turn("later", 102, None), turn("end", 103, None))
    await engine.apply_batch(tuple(reversed(batch)))
    assert await engine.get_session_state("s", now=103) is None
    await engine.apply_batch((turn("late-retry", 101.5, shift),))
    assert await engine.get_session_state("s", now=104) is None
    await engine.apply_batch((turn("now", 105, shift),))
    assert (await engine.get_session_state("s", now=105)).reason == "a joke"
    assert await engine.get_session_state("s", now=2000) is None
    assert not await engine.apply_batch(batch)


@pytest.mark.asyncio
async def test_forget_carryover_uses_origin_not_last_decay(stores):
    from _shared.sqlite_privacy import assert_sqlite_fragment_absent
    from magi.personality.session_state import forget_session_state_sources
    engine = SessionStateEngine(str(stores.emotional_db_path), persona_id="p")
    await engine.apply_turn_outcome(outcome_id="first", user_id="u", session_id="s",
                                   shift=SessionStateShift("gentle", "private origin marker", 3),
                                   source_turn_id="turn-1", source_event_ids=("evt-1",), now=100)
    await engine.apply_turn_outcome(outcome_id="second", user_id="u", session_id="s",
                                   shift=None, source_turn_id="turn-2", now=101)
    await forget_session_state_sources(stores.emotional_db_path, ("turn-2",))
    assert (await engine.get_session_state("s", now=102)).reason == "private origin marker"
    await forget_session_state_sources(stores.emotional_db_path, ("evt-1",))
    assert await engine.get_session_state("s", now=103) is None
    assert_sqlite_fragment_absent(stores.emotional_db_path, "private origin marker")


@pytest.mark.parametrize("statement", [
    "以后不要用英文回复", "工作邮件用英文，平时用中文。", "只在我问到时给建议。",
    "From now on, don’t give advice unless I ask.", "Let’s call this our running joke.",
])
def test_complete_durable_norm_preserves_qualifiers(statement):
    assert _select_norm(statement, statement, "ongoing")


@pytest.mark.asyncio
async def test_boundary_reservation_survives_batch_and_recovery_without_task_leakage(stores):
    from unittest.mock import AsyncMock

    message = "以后我跟你聊我爸的事，别替他猜心思，想知道的我可以自己去问。"
    long_message = "以后别主动跟我提" + "那件事、" * 140 + "\n除非  我自己问起。"
    batch = tuple(
        AcceptedL0AttentionTurn("u", "session", f"turn-{i}", text, "ok", 1)
        for i, text in enumerate(("周报默认用表格", "周报一律分段", "周报都用中文", message, long_message))
    )

    def task(text):
        return dict(kind="task_preference", arguments=dict(
            task_scope="周报", dimension="", operation="set",
            evidence_text=text, confidence=0.9,
        ))

    def norm(text):
        return dict(kind="persona_relationship_signal", arguments=dict(
            signal_type="shared_norm", category="boundary", duration="ongoing", evidence_text=text, confidence=0.9,
        ))

    rows = [
        dict(turn_id=t.turn_id, sentiment=0, engagement="medium", complexity=0.3,
             outcome="success", satisfaction="neutral", memory_observations=[task(t.user_message)])
        for t in batch
    ]
    rows[3]["memory_observations"].extend([norm("以后这条是编造的"), norm(message)])
    rows[4]["memory_observations"].append(norm(long_message))
    parsed = parse_interaction_batch(json.dumps({"turns": rows, "attention_actions": []}),
                                     batch=batch, current_attention=[], require_complete=True)
    assert parsed
    saved = encode_interaction_analysis(parsed, snapshot={"revision": 0, "items": []})
    recovered = decode_interaction_analysis(saved, batch=batch)
    assert [len(v.memory_observations) for v in recovered.turn_analyses.values()] == [1, 1, 1, 1, 1]
    memory = SelfMemory("seven", persona_id="seven-id", personality_config=PersonalityConfig(name="七号"))
    await memory.init()
    unified_memory = AsyncMock()
    for t in batch[3:]:
        items = recovered.turn_analyses[t.turn_id].memory_observations
        assert items[0].kind == "persona_relationship_signal"
        # A caller with unfiltered observations must not bypass the independent slot.
        noise = [InteractionObservation(**task(t.user_message)) for _ in range(3)]
        kwargs = dict(observations=[*noise, *items], outcome_id=t.turn_id, user_id="u",
                      user_message=t.user_message, unified_memory=unified_memory, self_memory=memory,
                      persona_id="seven-id", session_id="session", turn_id=t.turn_id)
        assert await apply_interaction_observations(**kwargs)
        assert not await apply_interaction_observations(**kwargs)
    unified_memory.l4.record_task_preference.assert_not_awaited()
    stored = await memory.list_relationship_norms("u")
    assert {item["content"] for item in stored} == {message, long_message}
    assert all(item["content"] == item["evidence_text"] for item in stored)
    growth = GrowthMemoryEngine(str(stores.growth_db_path), persona_id="seven-id")
    assert not await growth.upsert_norm(user_id="u", category="boundary", content="以后" + "一" * 1600)
