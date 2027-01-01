"""Phase 2A north star: LLM-produced evidence_focus drives allowed_evidence_classes
directly, bypassing the static (predicate_family, subject_scope) rule that Phase 1
relied on. Validates the LLMIntentDecider.apply priority chain end-to-end.
"""

from __future__ import annotations

import pytest


from magi.memory.evidence import EvidenceClass
from magi.memory.hybrid_retrieval.llm_intent import (
    LLMIntentDecider,
    LLMRefinement,
)
from magi.memory.hybrid_retrieval.models import (
    L2SemanticFrame,
    IntentDecision,
    L2Conditions,
    LayerQueryPlan,
)


def _make_l2_plan(conditions: L2Conditions) -> IntentDecision:
    return IntentDecision(
        query_mode="exact_fact",
        plans=[LayerQueryPlan(layer="L2", conditions=conditions)],
        reasoning="",
        source="rule",
    )


def test_llm_evidence_focus_directly_sets_allowed_evidence_classes():
    """When LLM produced evidence_focus='observed', the apply step must set
    allowed_evidence_classes to {EXTERNAL_OBSERVATION} regardless of what
    the predicate family and subject scope say."""
    decider = LLMIntentDecider(provider_bridge=None)
    conditions = L2Conditions(
        content_query="我浏览过哪些公司",
        semantic_frame=L2SemanticFrame("affinity", "self", "unknown"),
        predicate_family="preference",  # Phase 1 rule would say {USER_SELF_REPORT}
    )
    decision = _make_l2_plan(conditions)
    refinement = LLMRefinement(content_query="我浏览过哪些公司", evidence_focus="observed")

    decider.apply(
        rule_decision=decision,
        refinement=refinement,
    )

    assert conditions.allowed_evidence_classes == {
        EvidenceClass.EXTERNAL_OBSERVATION.label
    }, (
        f"expected LLM evidence_focus to override family rule; got "
        f"{conditions.allowed_evidence_classes!r}"
    )


@pytest.mark.parametrize(
    "response,expected",
    [
        ('{"content_query":"q"}', None),
        ('{"content_query":"q","evidence_focus":"garbage"}', None),
        ('{"content_query":"q","evidence_focus":"declared"}', "declared"),
        ('{"content_query":"q","evidence_focus":"observed"}', "observed"),
        ('{"content_query":"q","evidence_focus":"both"}', "both"),
    ],
)
def test_evidence_focus_response_boundary_preserves_valid_focus(response, expected):
    parsed = LLMIntentDecider(provider_bridge=None)._parse_response(response, query="q")
    assert parsed is not None
    assert parsed.content_query == "q"
    assert parsed.evidence_focus == expected
