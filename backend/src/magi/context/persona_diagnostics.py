"""Opt-in checks of persona cues at the assembled prompt boundary."""

from __future__ import annotations

from dataclasses import dataclass

from ..personality.loader import PersonalityConfig
from ..personality.register_examples import parse_register_example
from ..personality.turn_planner import PersonaTurnPlan
from .contracts import PromptPackage
from .renderer import PromptContextRenderer, is_cjk_persona_plan


@dataclass(frozen=True, slots=True)
class PersonaPromptDiagnostics:
    """Counts and presence flags only. Never retain personal content or examples."""

    identity_rendered: bool
    steer_rendered: bool
    hard_clamp: bool
    available_examples: int
    usable_examples: int
    selected_examples: int
    rendered_examples: int
    available_shifts: int
    selected_shifts: int
    rendered_shifts: int
    selected_clamps: int
    rendered_clamps: int


def inspect_persona_prompt(
    package: PromptPackage, config: PersonalityConfig
) -> PersonaPromptDiagnostics | None:
    """Compare the active register, planner selection and delivered prompt offline."""
    plan: PersonaTurnPlan | None = package.prompt_context.self_memory.persona_turn_plan
    if plan is None:
        return None
    if plan.conversation_language:
        config = plan.conversation_language.project(config)
    register = config.registers.get(plan.register)
    examples = register.examples if register else []
    renderer = PromptContextRenderer()
    cjk = is_cjk_persona_plan(plan)
    identity = "\n".join(renderer._render_persona_identity(plan, cjk=cjk)).strip()
    steer = "\n".join(renderer._render_persona_turn_steer(plan, cjk=cjk)).strip()
    working = package.working_context
    return PersonaPromptDiagnostics(
        identity_rendered=bool(identity) and identity in package.system_prompt,
        steer_rendered=bool(steer) and steer in working,
        hard_clamp=plan.register_is_hard_clamp,
        available_examples=len(examples),
        usable_examples=sum(parse_register_example(item) is not None for item in examples),
        selected_examples=len(plan.selected_examples),
        rendered_examples=sum(item.strip() in working for item in plan.selected_examples),
        available_shifts=sum(
            not item.serious_clamp and bool(item.when.strip() and item.shift.strip())
            for item in config.situational_shifts
        ),
        selected_shifts=len(plan.active_shifts),
        rendered_shifts=sum(
            item.when in working and item.shift in working for item in plan.active_shifts
        ),
        selected_clamps=len(plan.quiet_hours),
        rendered_clamps=sum(
            (item.get("condition") or "active") in working and (item.get("shift") or "") in working
            for item in plan.quiet_hours
        ),
    )
