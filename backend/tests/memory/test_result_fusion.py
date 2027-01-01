"""Tests for ResultFusion."""

from __future__ import annotations

import pytest

from magi.memory.hybrid_retrieval.heuristic_reranker import HeuristicRetrievalReranker
from magi.memory.hybrid_retrieval.models import RetrievalConfig, RetrievalPayload, RetrievalQuery
from magi.memory.hybrid_retrieval.result_fusion import (
    ResultFusion,
    estimate_tokens,
    truncate_to_budget,
)
from magi.memory.retrieval_projection import project_historical_recall


@pytest.mark.asyncio
async def test_l1_window_order_survives_token_and_answer_limits():
    config = RetrievalConfig(l1_budget_ratio=1.0)
    ids = [f"event-{index:02d}" for index in range(1, config.reranker_top_k + 2)]
    raw = [
        {
            "event_id": key,
            "content": f"Retained observation {key}",
            "evidence_class": "external_observation",
            "timestamp": 1_000_000_000,
        }
        for key in ids
    ]
    ranked = await HeuristicRetrievalReranker(config).rerank(
        layer="L1",
        results=raw,
        query="换一种说法",
        fused_scores={key: 1 / (config.rrf_k + index) for index, key in enumerate(ids, 1)},
    )
    head, tail = ranked[0], ranked[-1]
    assert [item["event_id"] for item in ranked] == ids
    # A refill can supply an uncalibrated score above the reranked head.
    tail["retrieval_score"] = head["retrieval_score"] + 0.1
    supplement = {
        "evidence_class": "external_observation", "event_id": "context", "content": "Additional source context",
        "retrieval_score": (tail["retrieval_score"] + head["retrieval_score"]) / 2,
    }
    fusion = ResultFusion(config)
    budget = estimate_tokens([head], config.char_per_token_ratio)
    tight = fusion.apply(RetrievalPayload(l1_events=ranked), max_tokens=budget)
    assert [event["event_id"] for event in tight.l1_events] == [ids[0]]
    # Refill from multiple plans can encounter an earlier plan's tail first.
    refill = ResultFusion(RetrievalConfig(l1_budget_ratio=0.0)).apply(
        RetrievalPayload(l1_events=[tail, head]), max_tokens=budget,
    )
    assert [event["event_id"] for event in refill.l1_events] == [ids[0]]

    payload = fusion.apply(RetrievalPayload(l1_events=[*ranked, supplement]), max_tokens=100_000)
    expected = [ids[0], "context", *ids[1:]]
    assert [event["event_id"] for event in payload.l1_events] == expected
    recall = project_historical_recall(
        payload=payload, request=RetrievalQuery(query="换一种说法", user_id="local_user", limit=3),
    )
    assert [finding["memory_ref"] for finding in recall.findings] == expected[:3]

    # A separate session can still claim a budget slot using a tail candidate.
    first_session = [{**item, "session_id": "first"} for item in ranked[:-1]]
    second_session = {**tail, "session_id": "second"}
    two_anchors = [first_session[0], second_session]
    covered = fusion.apply(
        RetrievalPayload(l1_events=[*first_session, second_session]),
        max_tokens=estimate_tokens(two_anchors, config.char_per_token_ratio),
    )
    assert [item["event_id"] for item in covered.l1_events] == [ids[0], ids[-1]]


# -----------------------------------------------------------------------
# estimate_tokens
# -----------------------------------------------------------------------


class TestEstimateTokens:
    @pytest.mark.parametrize(
        "items,ratio,expected",
        [
            ([], 3.0, 0),
            ([{"content": "abcdef"}], 3.0, 2),
            ([{"content": "abcdef"}], 2.0, 3),
            ([{"a": "xy"}, {"b": "abcde"}], 2.0, 3),
            ([{"long-key-is-not-content": "xy", "number": 123}], 1.0, 5),
        ],
    )
    def test_estimates_value_characters_across_items(self, items, ratio, expected):
        assert estimate_tokens(items, char_per_token=ratio) == expected


# -----------------------------------------------------------------------
# truncate_to_budget
# -----------------------------------------------------------------------


class TestTruncateToBudget:
    @pytest.mark.parametrize(
        "budget,indices", [(-1, []), (0, []), (2, [2]), (3, [0]), (6, [0, 2]), (7, [0, 1]), (8, [0, 1, 2]), (100, [0, 1, 2])]
    )
    def test_skips_oversized_records_without_starving_later_evidence(self, budget, indices):
        items = [{"content": "abc"}, {"content": "defg"}, {"content": "h"}]
        assert (
            truncate_to_budget(items, budget_tokens=budget, char_per_token=1.0)
            == [items[index] for index in indices]
        )


# -----------------------------------------------------------------------
# ResultFusion.dedup
# -----------------------------------------------------------------------


class TestDedup:
    @pytest.mark.parametrize(
        "section,key",
        [
            ("l1_events", "event_id"),
            ("l2_entity_cards", "entity_id"),
            ("l2_assertions", "assertion_id"),
            ("l2_experiences", "experience_id"),
            ("l3_reflections", "summary_id"),
            ("l3_reflections", "id"),
            ("l4_procedures", "id"),
        ],
    )
    def test_dedup_keeps_first_record_and_distinct_or_unidentified_records(self, section, key):
        first = {key: "a", "content": "first"}
        duplicate = {key: "a", "content": "must not replace first"}
        other = {key: "b", "content": "second"}
        no_id = [{"content": "no id 1"}, {"content": "no id 2"}]
        payload = RetrievalPayload(**{section: [first, duplicate, other, *no_id]})
        result = ResultFusion().apply(payload, max_tokens=100000)
        assert getattr(result, section) == [first, other, *no_id]


# -----------------------------------------------------------------------
# Token budget
# -----------------------------------------------------------------------


class TestTokenBudget:
    @pytest.mark.parametrize(
        "configured,override,expected_count",
        [(100, None, 6), (40, None, 4), (100, 40, 4), (40, 100, 6)],
    )
    def test_l1_selection_honors_configured_or_explicit_budget(
        self, configured, override, expected_count
    ):
        # Each record costs ten characters; empty layers release their allocations.
        rows = [{"event_id": f"e{i}", "content": "abcdefgh"} for i in range(6)]
        config = RetrievalConfig(default_max_tokens=configured, char_per_token_ratio=1.0)
        result = ResultFusion(config).apply(RetrievalPayload(l1_events=rows), max_tokens=override)
        assert result.l1_events == rows[:expected_count]

    @pytest.mark.parametrize(
        "with_l0,with_l2,l1_count,l3_count",
        [
            (False, False, 6, 3),
            (True, False, 6, 2),
            (False, True, 6, 2),
            (True, True, 5, 1),
        ],
    )
    def test_layers_share_unused_budget_without_exceeding_total(
        self, with_l0, with_l2, l1_count, l3_count
    ):
        l0 = [{"session": "x" * 20}] if with_l0 else []
        l1 = [{"event_id": f"e{i}", "content": "abcdefgh"} for i in range(6)]
        l2 = [{"entity_id": "p1", "content": "abcdefghij"}] if with_l2 else []
        l3 = [{"summary_id": f"s{i}", "content": "abcdefgh"} for i in range(3)]
        payload = RetrievalPayload(l0_workbench=l0, l1_events=l1, l2_entity_cards=l2, l3_reflections=l3)
        result = ResultFusion(RetrievalConfig(default_max_tokens=100, char_per_token_ratio=1.0)).apply(
            payload
        )
        assert result.l0_workbench == l0
        assert result.l1_events == l1[:l1_count]
        assert result.l2_entity_cards == l2
        assert result.l3_reflections == l3[:l3_count]
        assert estimate_tokens([*result.l0_workbench, *result.l1_events, *result.l2_entity_cards, *result.l3_reflections], 1.0) <= 100

    def test_large_l0_is_soft_capped_before_it_starves_other_layers(self):
        fusion = ResultFusion(RetrievalConfig(default_max_tokens=120, l0_budget_ratio=0.3))
        payload = RetrievalPayload(
            l0_workbench=[
                {"session": "x" * 180},
                {"session": "y" * 180},
                {"session": "z" * 180},
            ],
            l1_events=[{"event_id": "e1", "content": "useful evidence" * 8}],
        )

        result = fusion.apply(payload)

        assert len(result.l0_workbench) < 3
        assert len(result.l1_events) == 1


    def test_budget_preserves_top_l1_event_per_session_when_possible(self):
        fusion = ResultFusion(RetrievalConfig(default_max_tokens=100000))
        session_one_first = {
            "event_id": "s1-a",
            "session_id": "session-1",
            "content": "first session event about workshop",
            "retrieval_score": 0.9,
        }
        session_one_second = {
            "event_id": "s1-b",
            "session_id": "session-1",
            "content": "second session event about workshop",
            "retrieval_score": 0.8,
        }
        session_two_first = {
            "event_id": "s2-a",
            "session_id": "session-2",
            "content": "other session event about webinar",
            "retrieval_score": 0.85,
        }
        payload = RetrievalPayload(
            l1_events=[session_one_first, session_one_second, session_two_first],
        )

        # L1 gets 50% of remaining budget, so we need 2x the token count
        # to ensure both session anchors fit within the L1 slice.
        budget = estimate_tokens([session_one_first, session_two_first]) * 2 + 1
        result = fusion.apply(payload, max_tokens=budget)

        assert [item["event_id"] for item in result.l1_events] == ["s1-a", "s2-a", "s1-b"]

    def test_budget_prefers_best_scored_user_anchor_within_session(self):
        fusion = ResultFusion(RetrievalConfig(default_max_tokens=100000))
        assistant_guidance = {
            "event_id": "assistant-generic",
            "session_id": "session-1",
            "content": "Here are some tips and suggestions for comparing workshop notes and webinar reminders.",
            "author_type": "assistant",
            "retrieval_score": 0.4,
        }
        user_anchor = {
            "event_id": "user-anchor",
            "session_id": "session-1",
            "content": "I attended the Effective Time Management workshop last Saturday.",
            "author_type": "user",
            "retrieval_score": 0.9,
        }
        payload = RetrievalPayload(
            l1_events=[assistant_guidance, user_anchor],
        )

        # L1 gets 50% of budget, so provide enough room.
        budget = estimate_tokens([user_anchor]) * 2 + 1
        result = fusion.apply(payload, max_tokens=budget)

        assert [item["event_id"] for item in result.l1_events] == ["user-anchor"]


# -----------------------------------------------------------------------
# Full integration
# -----------------------------------------------------------------------


class TestResultFusionIntegration:
    @pytest.mark.parametrize("populated", [False, True])
    def test_generous_budget_preserves_every_payload_section(self, populated):
        from copy import deepcopy
        from dataclasses import fields

        payload = RetrievalPayload()
        if populated:
            for field in fields(payload):
                value = {"content": f"content for {field.name}"}
                setattr(payload, field.name, value if field.name == "trace" else [value])
        expected = deepcopy(payload)
        result = ResultFusion(RetrievalConfig(default_max_tokens=10000)).apply(payload)
        assert result == expected


@pytest.mark.parametrize("same_time", [True, False])
def test_truncated_observation_window_never_decides_the_latest_value(tmp_path, same_time):
    config = RetrievalConfig(l1_budget_ratio=1.0)
    observations = [
        {"event_id": "wrong-place", "timestamp": 40, "retrieval_score": 0.9,
         "content": "The power gauge at East Court showed 750 kWh."},
        {"event_id": "old", "timestamp": 30 if same_time else 20, "retrieval_score": 0.8,
         "content": "The electricity meter at West Court was 612 kWh."},
        {"event_id": "new", "timestamp": 30, "retrieval_score": 0.1,
         "content": "At West Court the power gauge showed 688 kWh."},
    ]
    payload = RetrievalPayload(l1_events=observations, trace={"recall_shape": {"operation": "latest_observation"}})
    budget = max(estimate_tokens([event], config.char_per_token_ratio) for event in observations)
    from magi.memory.hybrid_retrieval.service import HybridRetrievalService

    config.default_max_tokens = budget
    from _shared.memory_stores import build_memory_store

    service = HybridRetrievalService(build_memory_store(persist_dir=str(tmp_path)), config=config)
    result, audit = service._apply_result_fusion(
        payload, request=RetrievalQuery(query="What was the latest electricity meter reading at West Court?"),
        host=service,
    )
    assert len(result.l1_events) == 1
    assert len(audit.dropped_l1_events) == 2
    assert result.trace["observation_window_incomplete"]
    assert "latest_observation" not in result.trace
