"""Closeness stage selection regresses cleanly when relationship state degrades."""

from __future__ import annotations

import pytest

from magi.personality.loader import ClosenessGrowth, PersonalityConfig, Register
from magi.personality.turn_planner import PersonaTurnPlanner


def _closeness_config(*, turning_point: str = "Mutual trust built through honest disagreement.") -> PersonalityConfig:
    return PersonalityConfig(
        name="layered",
        registers={"chat": Register(description="chat", behavior="b")},
        closeness_growth=ClosenessGrowth(
            familiar="Relaxed and natural banter.",
            close="Candid and quietly protective.",
            turning_point=turning_point,
        ),
    )


def _plan(
    *,
    config: PersonalityConfig,
    trust: float,
    interactions: int = 0,
    active_days: int | None = None,
    milestone_keys: list[str] | None = None,
):
    relationship = {"trust_level": trust, "total_interactions": interactions}
    if active_days is not None:
        relationship["active_days"] = active_days
    return PersonaTurnPlanner().build_plan(
        config=config,
        user_message="hi",
        scenario="chat",
        task_category="chat",
        relationship=relationship,
        milestones=[{"key": key} for key in (milestone_keys or [])],
    )


def test_low_trust_selects_initial() -> None:
    plan = _plan(config=_closeness_config(), trust=0.2)
    assert plan.closeness_stage == "initial"
    assert plan.closeness_guidance == ""


@pytest.mark.parametrize(
    "case_expected_stage,case_trust,case_interaction_count",
    [
        pytest.param("familiar", 0.6, 50, id="mid_trust_selects_familiar"),
        pytest.param("familiar", 0.8, 80, id="high_trust_without_turning_point_stays_at_familiar"),
        pytest.param("initial", 0.6, 5, id="interaction_count_breach_regresses"),
    ],
)
def test_breach_selection_requires_trust_and_interaction_thresholds(
    case_expected_stage, case_trust, case_interaction_count
) -> None:
    plan = _plan(config=_closeness_config(), trust=case_trust, interactions=case_interaction_count)
    assert plan.closeness_stage == case_expected_stage


@pytest.mark.parametrize(
    "case_expected_stage,case_trust",
    [
        pytest.param("familiar", 0.5, id="trust_drop_regresses_from_close_to_familiar"),
        pytest.param("initial", 0.2, id="trust_drop_regresses_all_the_way_to_initial"),
    ],
)
def test_trust_loss_regresses_to_the_supported_stage(case_expected_stage, case_trust) -> None:
    config = _closeness_config()
    high = _plan(
        config=config,
        trust=0.8,
        interactions=80,
        milestone_keys=["closeness_turning_point"],
    )
    breached = _plan(
        config=config,
        trust=case_trust,
        interactions=80,
        milestone_keys=["closeness_turning_point"],
    )
    assert high.closeness_stage == "close"
    assert high.closeness_guidance == "Candid and quietly protective."
    assert breached.closeness_stage == case_expected_stage


def test_close_stage_without_configured_turning_point_advances_on_thresholds() -> None:
    config = _closeness_config(turning_point="")
    plan = _plan(config=config, trust=0.8, interactions=60, active_days=3)
    assert plan.closeness_stage == "close"
    assert plan.closeness_guidance == "Candid and quietly protective."


def test_empty_closeness_growth_emits_no_guidance() -> None:
    config = PersonalityConfig(
        name="minimal",
        registers={"chat": Register(description="chat", behavior="b")},
    )
    plan = _plan(config=config, trust=0.99, interactions=999)
    assert plan.closeness_stage == "close"
    assert plan.closeness_guidance == ""
