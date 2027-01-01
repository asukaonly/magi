"""Tests for shared post-turn batch understanding."""

from __future__ import annotations

import json

import pytest

from magi.memory.l0.attention_update_scheduler import AcceptedL0AttentionTurn
from magi.personality import interaction_batch_analyzer as subject


def _turn(turn_id: str) -> AcceptedL0AttentionTurn:
    return AcceptedL0AttentionTurn(
        user_id="user-1",
        session_id="session-1",
        turn_id=turn_id,
        user_message=f"用户消息 {turn_id}",
        assistant_response=f"回复 {turn_id}",
        epoch=1,
    )


def test_parse_batch_constrains_turns_observations_and_attention_targets() -> None:
    batch = (_turn("turn-1"), _turn("turn-2"))
    raw = json.dumps(
        {
            "turns": [
                {
                    "turn_id": "turn-1",
                    "sentiment": 0.5,
                    "engagement": "high",
                    "complexity": 0.7,
                    "outcome": "success",
                    "satisfaction": "high",
                    "memory_observations": [
                        {
                            "kind": "persona_relationship_signal",
                            "arguments": {
                                "signal_type": "trust_delta",
                                "trust_delta": 0.05,
                                "evidence_text": "用户消息 turn-1",
                                "confidence": 0.9,
                            },
                        }
                    ],
                },
                {
                    "turn_id": "unknown",
                    "sentiment": -1,
                    "engagement": "none",
                    "complexity": 0,
                    "outcome": "failure",
                    "satisfaction": "very_low",
                },
            ],
            "attention_actions": [
                {
                    "action": "reinforce",
                    "target_item_id": "attention-existing",
                    "summary": "继续讨论现有关注",
                    "salience": 0.9,
                    "confidence": 0.9,
                    "evidence_mode": "direct",
                    "source_turn_ids": ["turn-1", "unknown"],
                },
                {
                    "action": "resolve",
                    "target_item_id": "attention-missing",
                    "source_turn_ids": ["turn-1"],
                },
            ],
        }
    )

    parsed = subject.parse_interaction_batch(
        raw,
        batch=batch,
        current_attention=[{"item_id": "attention-existing"}],
    )

    assert parsed is not None
    assert list(parsed.turn_analyses) == ["turn-1", "turn-2"]
    assert parsed.turn_analyses["turn-1"].satisfaction.value == "high"
    assert len(parsed.turn_analyses["turn-1"].memory_observations) == 1
    assert parsed.turn_analyses["turn-2"] is subject.DEFAULT_ANALYSIS
    assert len(parsed.attention_actions) == 1
    assert parsed.attention_actions[0].source_turn_ids == ("turn-1",)


def test_parse_batch_rejects_raw_or_unproven_attention_actions() -> None:
    batch = (_turn("turn-1"),)
    raw = json.dumps(
        {
            "turns": [],
            "attention_actions": [
                {
                    "action": "add",
                    "kind": "not-a-kind",
                    "summary": "bad",
                    "source_turn_ids": ["turn-1"],
                },
                {
                    "action": "add",
                    "kind": "focus",
                    "summary": "missing provenance",
                    "source_turn_ids": None,
                },
                {
                    "action": "add",
                    "kind": "focus",
                    "summary": "保留当前关注",
                    "source_turn_ids": ["turn-1"],
                },
            ],
        }
    )

    parsed = subject.parse_interaction_batch(
        raw,
        batch=batch,
        current_attention=[],
    )

    assert parsed is not None
    assert len(parsed.attention_actions) == 1
    assert parsed.attention_actions[0].summary == "保留当前关注"


def test_scheduling_hint_is_bound_to_the_last_turn_and_never_replayed() -> None:
    from magi.personality.interaction_persistence import (
        decode_interaction_analysis,
        encode_interaction_analysis,
    )

    batch = (_turn("one"), _turn("two"))
    payload = {"turns": [
        {"turn_id": "one", "sentiment": 0},
        {"turn_id": "two", "sentiment": 0, "memory_processing_priority": "interactive"},
    ]}
    analysis = subject.parse_interaction_batch(json.dumps(payload), batch=batch, current_attention=[])

    assert analysis is not None
    assert analysis.interactive_turn_id == "two"
    assert not analysis.turn_analyses["two"].memory_observations
    persisted = encode_interaction_analysis(analysis, snapshot={})
    assert "memory_processing_priority" not in json.dumps(persisted)
    assert decode_interaction_analysis(persisted, batch=batch).interactive_turn_id is None


@pytest.mark.parametrize(("ids", "target", "priority"), [
    (["one", "two"], "one", "interactive"),
    (["one", "two"], "two", True),
    (["one", "two"], "two", "high"),
    (["two", "one"], "two", "interactive"),
    (["one", "two", "two"], "two", "interactive"),
    (["foreign", "two"], "two", "interactive"),
    (["two"], "two", "interactive"),
])
def test_bad_hint_or_ambiguous_binding_preserves_regular_analysis(ids, target, priority) -> None:
    rows = [
        {"turn_id": key, "sentiment": 0, "memory_processing_priority": priority if key == target else None}
        for key in ids
    ]
    parsed = subject.parse_interaction_batch(
        json.dumps({"turns": rows}), batch=(_turn("one"), _turn("two")), current_attention=[],
    )
    assert parsed is not None
    assert parsed.interactive_turn_id is None


def test_scheduling_hint_alone_cannot_validate_a_turn() -> None:
    payload = {"turns": [{"turn_id": "one", "memory_processing_priority": "interactive"}]}
    assert subject.parse_interaction_batch(
        json.dumps(payload), batch=(_turn("one"),), current_attention=[],
    ) is None


@pytest.mark.parametrize("raw_observations", [None, {}, "invalid", 1])
def test_parse_batch_ignores_non_list_memory_observations(raw_observations) -> None:
    batch = (_turn("turn-1"),)
    raw = json.dumps(
        {
            "turns": [
                {
                    "turn_id": "turn-1",
                    "sentiment": 0.0,
                    "engagement": "medium",
                    "complexity": 0.5,
                    "outcome": "success",
                    "satisfaction": "neutral",
                    "memory_observations": raw_observations,
                }
            ],
            "attention_actions": [],
        }
    )

    parsed = subject.parse_interaction_batch(
        raw,
        batch=batch,
        current_attention=[],
    )

    assert parsed is not None
    assert parsed.turn_analyses["turn-1"].memory_observations == []


def test_batch_prompt_has_a_fixed_total_turn_budget() -> None:
    batch = tuple(
        AcceptedL0AttentionTurn(
            user_id="user-1",
            session_id="session-1",
            turn_id=f"turn-{index}",
            user_message=f"user-{index}:" + "u" * 10_000,
            assistant_response=f"assistant-{index}:" + "a" * 10_000,
            epoch=1,
        )
        for index in range(20)
    )

    prompt = subject._build_batch_prompt(
        batch,
        current_attention=[],
        stp_rules=None,
        milestone_conditions=None,
    )
    payload = json.loads(prompt)
    total_turn_chars = sum(
        len(turn["user_message"]) + len(turn["assistant_response"]) for turn in payload["turns"]
    )

    assert total_turn_chars <= subject._TURN_INPUT_BUDGET_CHARS
    assert [turn["turn_id"] for turn in payload["turns"]] == [
        f"turn-{index}" for index in range(20)
    ]
    for index, turn in enumerate(payload["turns"]):
        assert turn["user_message"].startswith(f"user-{index}:")
        assert turn["assistant_response"].startswith(f"assistant-{index}:")


@pytest.mark.asyncio
async def test_missing_model_leaves_analysis_unavailable(
    monkeypatch,
) -> None:
    monkeypatch.setattr(subject, "_resolve_analysis_bridge", lambda: None)

    parsed = await subject.analyze_interaction_batch(
        (_turn("turn-1"), _turn("turn-2")),
        current_attention=[],
    )

    assert parsed is None


@pytest.mark.parametrize("turns", [
    [], [{"turn_id": "turn-1"}], [{"turn_id": "turn-1", "outcome": "unknown", "engagement": None}],
    [{"turn_id": "other", "outcome": "success"}],
])
def test_empty_or_unrelated_batch_results_remain_unavailable(turns) -> None:
    assert subject.parse_interaction_batch(
        json.dumps({"turns": turns, "attention_actions": []}),
        batch=(_turn("turn-1"),), current_attention=[],
    ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("family", "trait"), [
    ("identity_profile", "name"),
    ("communication_profile", "response_style"),
    ("preference_profile", "communication.address.preferred"),
    ("preference_profile", "preference.affinity"),
    ("state_profile", "state.current"),
    ("routine_profile", "identity.location.home"),
    ("state_profile", "health.diagnosis"),
])
async def test_post_turn_observer_cannot_write_profile_fields(family, trait):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from magi.personality.interaction_analyzer import InteractionObservation
    from magi.personality.interaction_observation_router import apply_interaction_observations

    upsert = AsyncMock()
    changed = await apply_interaction_observations(
        observations=[InteractionObservation("profile_signal", {
            "trait_family": family, "trait_name": trait, "trait_value": "sample",
            "confidence": 1.0, "evidence_text": "sample",
        })],
        user_id="local_user", user_message="sample", outcome_id="outcome",
        unified_memory=SimpleNamespace(l2=SimpleNamespace(upsert_assertion_candidate=upsert)),
        self_memory=None, turn_id="turn",
    )
    assert not changed
    upsert.assert_not_awaited()


@pytest.mark.asyncio
async def test_live_batch_requires_complete_bindings_and_exact_effect_keys(monkeypatch):
    from unittest.mock import AsyncMock

    batch = (_turn("one:accepted"), _turn("two:accepted"))
    rows = [
        dict(turn_id=t.turn_id, sentiment=0.1, engagement="medium", complexity=0.3,
             outcome="partial", satisfaction="neutral", milestone_keys=["known", "invented"])
        for t in batch
    ]
    rows[0]["memory_observations"] = [
        {"kind": "profile_signal", "arguments": {
            "trait_name": "fruit", "confidence": 1.0, "evidence_text": batch[0].user_message,
        }},
        {"kind": "persona_relationship_signal", "arguments": {
            "signal_type": "trust_delta", "trust_delta": 0.1, "confidence": 0.9,
            "evidence_text": batch[0].user_message,
        }},
    ]
    patch = {
        "action": "resolve", "target_item_id": "attention", "source_turn_ids": ["one:accepted"],
    }
    bridge = AsyncMock()
    monkeypatch.setattr(subject, "_resolve_analysis_bridge", lambda: bridge)

    async def analyze(turns):
        bridge.chat.return_value = json.dumps({"turns": turns, "attention_actions": [patch]})
        return await subject.analyze_interaction_batch(
            batch, current_attention=[{"item_id": "attention"}], milestone_conditions={"known": "known"},
        )

    parsed = await analyze(rows)
    assert parsed is not None
    assert bridge.chat.await_args.kwargs["priority"] is subject.LLMRequestPriority.MEDIUM
    assert parsed.attention_actions[0].target_item_id == "attention"
    observation, = parsed.turn_analyses["one:accepted"].memory_observations
    assert observation.kind == "persona_relationship_signal"
    assert observation.arguments["evidence_text"] == batch[0].user_message
    assert parsed.turn_analyses["two:accepted"].milestone_keys == ["known"]
    prompt = bridge.chat.await_args.kwargs["system_prompt"]
    for key in ('"action"', '"target_item_id"', '"source_turn_ids"', '"kind"', '"arguments"'):
        assert key in prompt

    for bad_rows in (
        rows[:1], rows[::-1], [rows[0], rows[0]],
        [rows[0], dict(rows[1], turn_id="two")],
        [rows[0], dict(rows[1], outcome="maybe")],
        [rows[0], dict(rows[1], sentiment=True)],
        [rows[0], dict(rows[1], complexity=float("nan"))],
    ):
        assert await analyze(bad_rows) is None


@pytest.mark.parametrize("message,duration,allowed", [
    ("这次别跟我开玩笑。", "once", False),
    ("Always do that.", None, False),
    ("We agreed.", "unsure", False),
    ("这次聊天请别讲笑话。", "ongoing", False),
    ("这次聊天请别讲笑话。", "session", True),
    ("今天请别讲笑话。", "today", True),
    ("以后叫我七七。", "ongoing", True),
    ("我吐槽的时候，先听我说完。", "ongoing", True),
    ("以后我提到‘雾灯’，请只问我想不想散步。", "ongoing", True),
    ("今後は私が愚痴を言っている時はまず話を聞いて。", "ongoing", True),
    ("Please let me finish when I vent about work.", "ongoing", True),
])
def test_private_feedback_preserves_only_a_complete_actionable_convention(message, duration, allowed):
    from dataclasses import replace
    from magi.personality.interaction_persistence import decode_interaction_analysis, encode_interaction_analysis

    batch = (replace(_turn("private"), relationship_feedback=True, user_message=message),)
    rows = [{
        "turn_id": "private", "outcome": "success", "memory_observations": [
            {"kind": "profile_signal", "arguments": {"evidence_text": message, "confidence": 0.99}},
            {"kind": "persona_relationship_signal", "arguments": {
                "signal_type": "shared_norm", "category": "style", "duration": duration,
                "evidence_text": message, "confidence": 0.98,
            }},
            {"kind": "task_preference", "arguments": {"evidence_text": message, "confidence": 0.95}},
        ],
    }]
    parsed = subject.parse_interaction_batch(json.dumps({"turns": rows}), batch=batch, current_attention=[])
    replay = decode_interaction_analysis(encode_interaction_analysis(parsed, snapshot={}), batch=batch)
    for result in [parsed, replay]:
        observations = result.turn_analyses["private"].memory_observations
        assert len(observations) == int(allowed)
        if allowed:
            assert observations[0].is_shared_norm
            assert observations[0].arguments["evidence_text"] == message
