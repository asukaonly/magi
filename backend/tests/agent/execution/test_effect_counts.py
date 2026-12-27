"""Validate the content-free view of an execution receipt."""

import pytest

from magi.agent.execution.evidence import EffectCounts


@pytest.mark.parametrize("bad", [True, -1, 2.0, "0", None])
def test_malformed_effect_counts_are_never_coerced(bad):
    counters = {"applied": 0, "failed_no_effect": 2, "uncertain": 1}
    for key in counters:
        assert EffectCounts.from_payload({**counters, key: bad}) is None


def test_only_expected_counters_cross_the_projection_boundary():
    assert EffectCounts.from_payload({"applied": 2}) is None
    assert EffectCounts.from_payload({
        "applied": 0, "failed_no_effect": 2, "uncertain": 1, "private": "ignored",
    }) == EffectCounts(applied=0, failed_no_effect=2, uncertain=1)
