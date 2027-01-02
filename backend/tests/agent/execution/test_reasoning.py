from __future__ import annotations

import pytest

from magi.agent.execution.reasoning import (
    ReasoningPolicy,
    ReasoningPreference,
    ReasoningState,
)
from magi.config.models import ThinkingDepth
from magi.core.reasoning import FixedReasoning, ReasoningEffort


def _identity(depth: ThinkingDepth) -> ThinkingDepth:
    return depth


@pytest.mark.parametrize("effort", list(ReasoningEffort))
def test_fixed_depth_survives_checkpoint_without_escalation(effort):
    fixed = FixedReasoning(model_key="a" * 64, effort=effort)
    policy = ReasoningPolicy.from_preference(ReasoningPreference.AUTO, fixed=fixed)
    restored = ReasoningPolicy.from_dict(policy.to_dict())
    assert restored == policy
    expected = {"off": "none", "on": "high"}.get(effort.value, effort.value)
    assert restored.initial_depth.value == expected == restored.maximum_depth.value
    state = ReasoningState.from_dict(ReasoningState.start(restored).to_dict())
    assert state.next_target(restored, _identity) is None
    assert not state.escalate(restored, reason="validation_failed", resolve=_identity)
    assert state.requested_depth == state.effective_depth == restored.initial_depth
    with pytest.raises(ValueError):
        ReasoningPolicy.from_dict({**policy.to_dict(), "max_escalations": 1})
    with pytest.raises(ValueError):
        ReasoningPolicy.from_preference(ReasoningPreference.DEEP, fixed=fixed)


def test_auto_moves_from_low_to_high_to_max() -> None:
    policy = ReasoningPolicy.from_preference(ReasoningPreference.AUTO)
    state = ReasoningState.start(policy)

    assert state.requested_depth.value == "low"
    assert state.escalate(policy, resolve=_identity, reason="task_complexity") is True
    assert state.requested_depth.value == "high"
    assert state.escalate(policy, resolve=_identity, reason="validation_failed") is True
    assert state.requested_depth.value == "max"
    assert state.escalate(policy, resolve=_identity, reason="stalled_reasoning") is False
    assert state.escalation_count == 2


def test_fast_and_deep_keep_single_level_escalations() -> None:
    fast_policy = ReasoningPolicy.from_preference(ReasoningPreference.FAST)
    fast_state = ReasoningState.start(fast_policy)
    assert fast_state.escalate(fast_policy, resolve=_identity, reason="task_complexity") is True
    assert fast_state.requested_depth.value == "low"
    assert fast_state.escalate(fast_policy, resolve=_identity, reason="stalled_reasoning") is False

    deep_policy = ReasoningPolicy.from_preference(ReasoningPreference.DEEP)
    deep_state = ReasoningState.start(deep_policy)
    assert deep_state.escalate(deep_policy, resolve=_identity, reason="task_complexity") is True
    assert deep_state.requested_depth.value == "high"
    assert deep_state.escalate(deep_policy, resolve=_identity, reason="validation_failed") is True
    assert deep_state.requested_depth.value == "max"


def test_persisted_nondefault_reasoning_policy_controls_escalation_after_restore():
    import json

    policy = ReasoningPolicy(
        preference=ReasoningPreference.FAST,
        initial_depth=ThinkingDepth.NONE,
        maximum_depth=ThinkingDepth.HIGH,
        max_escalations=3,
        escalation_step=1,
    )
    expected = {
        "preference": "fast",
        "initial_depth": "none",
        "maximum_depth": "high",
        "max_escalations": 3,
        "escalation_step": 1,
    }
    assert policy.to_dict() == expected
    restored = ReasoningPolicy.from_dict(json.loads(json.dumps(expected)))
    assert restored == policy
    state = ReasoningState.start(restored)
    assert state.requested_depth is ThinkingDepth.NONE
    for expected_depth in (ThinkingDepth.LOW, ThinkingDepth.MEDIUM, ThinkingDepth.HIGH):
        assert state.escalate(restored, resolve=_identity, reason="validation_failed") is True
        assert state.requested_depth is expected_depth
    assert state.escalate(restored, resolve=_identity, reason="validation_failed") is False
    assert state.escalation_count == 3

def test_effective_depth_does_not_spend_unreachable_escalations() -> None:
    policy = ReasoningPolicy()
    state = ReasoningState(ThinkingDepth.LOW, ThinkingDepth.NONE)

    def unavailable(_: ThinkingDepth) -> ThinkingDepth:
        return ThinkingDepth.NONE

    assert state.next_target(policy, unavailable) is None
    assert not state.escalate(policy, resolve=unavailable, reason="validation_failed")
    assert state.escalation_count == 0
    assert state.requested_depth is ThinkingDepth.LOW
    assert state.effective_depth is ThinkingDepth.NONE


def test_collapsed_levels_require_separate_approvals_and_record_effective_depth() -> None:
    policy = ReasoningPolicy.from_preference(ReasoningPreference.DEEP)
    state = ReasoningState(ThinkingDepth.MEDIUM, ThinkingDepth.HIGH)

    def collapsed(depth: ThinkingDepth) -> ThinkingDepth:
        return ThinkingDepth.MAX if depth == ThinkingDepth.MAX else ThinkingDepth.HIGH

    assert state.next_target(policy, collapsed) is ThinkingDepth.HIGH
    assert state.escalation_count == 0
    assert state.escalate(policy, resolve=collapsed, reason="validation_failed")
    assert state.effective_depth is ThinkingDepth.HIGH
    assert state.escalation_count == 1
    resumed = ReasoningState.from_dict(state.to_dict())
    assert resumed.escalate(policy, resolve=collapsed, reason="validation_failed")
    assert resumed.effective_depth is ThinkingDepth.MAX
    assert resumed.escalation_count == 2
    assert resumed.next_target(policy, collapsed) is None
