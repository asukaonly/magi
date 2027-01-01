"""Tests for LLMIntentDecider (refinement contract).

The LLM is no longer responsible for layer routing — that is the rule
engine's job (driven by ``query_mode``). ``LLMIntentDecider.evaluate``
returns a flat :class:`LLMRefinement` object that ``IntentDecider``
overlays onto the rule-routed plans via ``LLMIntentDecider.apply``.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest

from magi.config.models import ThinkingDepth
from magi.llm.output_limit import OutputLimitReached
from magi.memory.hybrid_retrieval.llm_intent import IntentFallback
from magi.memory.hybrid_retrieval.intent_decider import (
    LLMIntentDecider,
    LLMRefinement,
)
from magi.memory.hybrid_retrieval.models import (
    IntentDecision,
    IntentDeciderInput,
    L1Conditions,
    L2Conditions,
    L2SemanticFrame,
    L3Conditions,
    L4Conditions,
    LayerQueryPlan,
)


@pytest.fixture
def mock_bridge():
    return AsyncMock()


@pytest.fixture
def decider(mock_bridge):
    return LLMIntentDecider(mock_bridge, timeout_seconds=3.0)


def _make_l1_rule_plan(query: str) -> IntentDecision:
    return IntentDecision(
        query_mode="event_stream",
        plans=[LayerQueryPlan(layer="L1", conditions=L1Conditions(content_query=query))],
        reasoning="rule",
        source="rule",
    )


def _make_l2_rule_plan(query: str) -> IntentDecision:
    return IntentDecision(
        query_mode="exact_fact",
        plans=[LayerQueryPlan(layer="L2", conditions=L2Conditions(content_query=query))],
        reasoning="rule",
        source="rule",
    )


# -----------------------------------------------------------------------
# Successful parsing → LLMRefinement
# -----------------------------------------------------------------------


class TestLLMParsing:
    @pytest.mark.asyncio
    async def test_minimal_content_query(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({
            "content_query": "browsing history",
            "reasoning": "user asked about browsing",
        })

        result = await decider.evaluate(IntentDeciderInput(query="what did I browse"))

        assert isinstance(result, LLMRefinement)
        assert result.content_query == "browsing history"
        assert result.semantic_frame is None

    @pytest.mark.asyncio
    async def test_flat_l2_keys_cannot_supply_a_missing_frame(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({
            "content_query": "Alice 和 Bob 的关系",
            "entities": ["Alice", "Bob"],
            "subject_hint": "explicit",
            "predicate_family": "relationship",
            "reasoning": "relationship query",
        })

        result = await decider.evaluate(IntentDeciderInput(query="Alice和Bob什么关系"))

        assert result is not None
        assert result.semantic_frame is None
        decision = decider.apply(rule_decision=_make_l2_rule_plan("asked"), refinement=result)
        assert not decision.plans[0].conditions.entities

    @pytest.mark.asyncio
    async def test_l2_semantic_frame_creator(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({
            "content_query": "B站 喜欢的 up 主",
            "entities": ["B站"],
            "subject_hint": "self",
            "predicate_family": "preference",
            "semantic_frame": {
                "query_family": "affinity",
                "subject_scope": "self",
                "answer_kind": "creator",
                "answer_unit": "identity",
                "constraints": [
                    {
                        "scope": "target",
                        "facet": "platform",
                        "raw_value": "B站",
                        "resolved_entity_id": "software:bilibili",
                    }
                ],
            },
            "reasoning": "creator affinity query",
        })

        result = await decider.evaluate(IntentDeciderInput(query="我B站喜欢哪些up主"))

        assert result is not None
        assert isinstance(result.semantic_frame, L2SemanticFrame)
        assert result.semantic_frame.answer_kind == "creator"
        assert result.semantic_frame.constraints[0].resolved_entity_id == "software:bilibili"

    @pytest.mark.asyncio
    async def test_l2_semantic_frame_place(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({
            "content_query": "杭州 喜欢去的 咖啡馆",
            "subject_hint": "self",
            "predicate_family": "preference",
            "semantic_frame": {
                "query_family": "affinity",
                "subject_scope": "self",
                "answer_kind": "place",
                "answer_unit": "place",
                "constraints": [
                    {
                        "scope": "target",
                        "facet": "located_in",
                        "raw_value": "杭州",
                        "resolved_entity_id": "place:hangzhou",
                    },
                    {
                        "scope": "target",
                        "facet": "category",
                        "raw_value": "咖啡馆",
                        "resolved_facet_value": "coffee_shop",
                    },
                ],
            },
            "reasoning": "place affinity",
        })

        result = await decider.evaluate(IntentDeciderInput(query="我在杭州喜欢去哪些咖啡馆"))

        assert result is not None
        frame = result.semantic_frame
        assert isinstance(frame, L2SemanticFrame)
        assert frame.answer_kind == "place"
        assert frame.constraints[0].resolved_entity_id == "place:hangzhou"
        assert frame.constraints[1].resolved_facet_value == "coffee_shop"

    @pytest.mark.asyncio
    async def test_l2_semantic_frame_preserves_subject_roles(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({
            "content_query": "animal Nate and Joanna both like",
            "relation_intent": "likes / is fond of",
            "semantic_frame": {
                "query_family": "affinity",
                "subject_scope": "multi",
                "subject_mode": "multi",
                "relation_shape": "shared_fact",
                "subject_mentions": ["Nate", "Joanna"],
                "object_mentions": [],
                "entity_mentions": ["Nate", "Joanna"],
                "answer_kind": "topic",
                "constraints": [],
            },
            "reasoning": "shared preference query",
        })

        result = await decider.evaluate(
            IntentDeciderInput(query="What animal do both Nate and Joanna like?")
        )

        assert result is not None
        frame = result.semantic_frame
        assert isinstance(frame, L2SemanticFrame)
        assert frame.subject_scope == "multi"
        assert frame.subject_mode == "multi"
        assert frame.relation_shape == "shared_fact"
        assert frame.subject_mentions == ["Nate", "Joanna"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "field, invalid",
        [("subject_hint", "garbage"), ("predicate_family", "garbage"), ("semantic_frame", ["invalid"])],
    )
    async def test_invalid_optional_field_preserves_useful_query(
        self, decider, mock_bridge, field, invalid
    ):
        mock_bridge.chat.return_value = json.dumps(
            {"content_query": "Quiet Cafe opening", field: invalid, "reasoning": "lookup"}
        )
        refinement = await decider.evaluate(IntentDeciderInput(query="When does Quiet Cafe open?"))
        assert refinement is not None
        assert refinement.semantic_frame is None
        result = decider.apply(
            rule_decision=_make_l2_rule_plan("original"),
            refinement=refinement,
        )
        assert result.plans[0].conditions.content_query == "Quiet Cafe opening"


# -----------------------------------------------------------------------
# Failure diagnostics
# -----------------------------------------------------------------------


class TestLLMFailures:
    @pytest.mark.parametrize(("error", "reason"), [
        (TimeoutError("timeout"), "timeout"),
        (OutputLimitReached(), "output_limit"),
        (RuntimeError("private provider payload"), "error"),
    ])
    @pytest.mark.asyncio
    async def test_llm_exception_returns_safe_reason(self, decider, mock_bridge, error, reason, caplog):
        mock_bridge.chat.side_effect = error
        result = await decider.evaluate(IntentDeciderInput(query="private user query"))
        assert result == IntentFallback(reason)
        assert "private provider payload" not in caplog.text
        assert "private user query" not in caplog.text

    @pytest.mark.parametrize("raw", ["not valid json", "{}", '{"reasoning":"no info"}', '["not","object"]'])
    @pytest.mark.asyncio
    async def test_model_response_requires_useful_retrieval_fields(self, decider, mock_bridge, raw):
        mock_bridge.chat.return_value = raw
        result = await decider.evaluate(IntentDeciderInput(query="hello"))
        assert result == IntentFallback("invalid_output")


# -----------------------------------------------------------------------
# LLM call parameters
# -----------------------------------------------------------------------


class TestLLMCallParams:
    @pytest.mark.asyncio
    async def test_chat_called_with_correct_params(self, decider: LLMIntentDecider, mock_bridge):
        mock_bridge.chat.return_value = json.dumps({"content_query": "x", "reasoning": "ok"})

        await decider.evaluate(
            IntentDeciderInput(
                query="test query",
                query_mode_hint="exact_fact",
                source_filters=["chat"],
                domain_filters=["music"],
            )
        )

        mock_bridge.chat.assert_awaited_once()
        call_kwargs = mock_bridge.chat.call_args
        assert call_kwargs.kwargs["max_tokens"] == 768
        assert call_kwargs.kwargs["temperature"] == 0.3
        assert call_kwargs.kwargs["thinking_depth"] is ThinkingDepth.NONE
        assert call_kwargs.kwargs["json_mode"] is True
        assert call_kwargs.kwargs["timeout_seconds"] == 3.0
        assert call_kwargs.kwargs["messages"] == [
            {
                "role": "user",
                "content": 'user query: test query\nquery_mode_hint: exact_fact\nsource_filters_hint: ["chat"]\ndomain_filters_hint: ["music"]',
            }
        ]


# -----------------------------------------------------------------------
# apply(): overlays refinement onto rule-routed plans
# -----------------------------------------------------------------------


class TestApplyRefinement:
    def test_overlays_content_query_on_l1_plan(self, decider: LLMIntentDecider):
        rule_decision = _make_l1_rule_plan(query="raw user query")
        refinement = LLMRefinement(content_query="refined query")

        result = decider.apply(
            rule_decision=rule_decision,
            refinement=refinement,
        )

        assert result.plans[0].conditions.content_query == "refined query"
        assert result.source == "llm"

    def test_derives_l2_flat_fields_from_semantic_frame(self, decider: LLMIntentDecider):
        from dataclasses import asdict

        rule_decision = _make_l2_rule_plan(query="What animal do both Nate and Joanna like?")
        frame = L2SemanticFrame(
            query_family="affinity",
            subject_scope="multi",
            subject_mode="multi",
            relation_shape="shared_fact",
            subject_mentions=["Nate", "Joanna"],
            object_mentions=[],
            entity_mentions=["Nate", "Joanna"],
            answer_kind="topic",
        )
        expected_frame = asdict(frame)
        refinement = LLMRefinement(
            content_query="animal Nate and Joanna both like",
            semantic_frame=frame,
        )

        result = decider.apply(
            rule_decision=rule_decision,
            refinement=refinement,
        )

        l2_conditions = result.plans[0].conditions
        assert isinstance(l2_conditions, L2Conditions)
        assert l2_conditions.entities == ["Nate", "Joanna"]
        assert l2_conditions.subject_hint == "explicit"
        assert l2_conditions.predicate_family == "preference"

        assert asdict(l2_conditions.semantic_frame) == expected_frame

    @pytest.mark.asyncio
    async def test_model_response_cannot_replace_routes_or_apply_l2_fields_to_other_layers(
        self, decider, mock_bridge
    ):
        mock_bridge.chat.return_value = json.dumps(
            {
                "content_query": "refined",
                "reasoning": "r",
                "query_mode": "exact_fact",
                "layers": ["L2"],
                "plans": [{"layer": "L2", "conditions": {"limit": 999}}],
                "entities": ["Alice"],
                "subject_hint": "explicit",
                "predicate_family": "relationship",
                "relation_intent": "works with",
                "hop2_target_type": "person",
                "evidence_focus": "observed",
                "semantic_frame": {
                    "query_family": "relationship",
                    "subject_scope": "explicit",
                    "answer_kind": "person",
                },
            }
        )
        refinement = await decider.evaluate(IntentDeciderInput(query="orig", query_mode_hint="summary"))
        assert refinement is not None
        assert refinement.semantic_frame.query_family == "relationship"
        rule_decision = IntentDecision(
            plans=[
                LayerQueryPlan(
                    layer="L3",
                    conditions=L3Conditions(
                        content_query="orig",
                        summary_types=["thematic"],
                        summary_categories=["episodic"],
                        limit=2,
                    ),
                ),
                LayerQueryPlan(
                    layer="L4",
                    conditions=L4Conditions(
                        content_query="orig", skill_categories=["workflow"], limit=3
                    ),
                    is_fallback=True,
                ),
            ],
            query_mode="summary",
            source="rule",
        )
        result = decider.apply(
            rule_decision=rule_decision, refinement=refinement
        )
        assert result.query_mode == "summary"
        assert [(plan.layer, plan.is_fallback) for plan in result.plans] == [
            ("L3", False),
            ("L4", True),
        ]
        assert vars(result.plans[0].conditions) == {
            "content_query": "refined",
            "summary_types": ["thematic"],
            "summary_categories": ["episodic"],
            "limit": 2,
        }
        assert vars(result.plans[1].conditions) == {
            "content_query": "refined",
            "skill_categories": ["workflow"],
            "limit": 3,
        }

    def test_model_terms_can_retrieve_a_paraphrase_without_a_shared_prefix(self, decider):
        rule = _make_l1_rule_plan(query="My bike?")
        suggestion = "commuting by bicycle to work"
        result = decider.apply(rule_decision=rule, refinement=LLMRefinement(content_query=suggestion))
        assert result.plans[0].conditions.content_query == suggestion

    def test_empty_content_query_keeps_rule_query_for_l1(self, decider: LLMIntentDecider):
        rule_decision = _make_l1_rule_plan(query="rule query")
        refinement = LLMRefinement(content_query="")

        result = decider.apply(
            rule_decision=rule_decision,
            refinement=refinement,
        )

        assert result.plans[0].conditions.content_query == "rule query"


def test_static_prompt_budget_includes_the_registered_predicate_catalog():
    from magi.memory.hybrid_retrieval.llm_intent import _LLM_SYSTEM_PROMPT

    # The previous complete UTF-8 system prefix, including catalog entries, was 12,271 bytes.
    assert len(_LLM_SYSTEM_PROMPT.encode("utf-8")) <= 12_271 // 2
    assert "Registered assertion predicates" in _LLM_SYSTEM_PROMPT
