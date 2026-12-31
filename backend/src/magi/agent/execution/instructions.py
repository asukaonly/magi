"""Owner-authored inputs at one execution boundary, independent of model history."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Any

from magi.control.actions.assertions import requires_claim_review
from magi.control.actions.goals import ActionGoal
from magi.control.actions.requirements import ActionRequirements, action_conditions, action_requirements, requested_actions


@dataclass(frozen=True)
class RunInstructions:
    """Count actual inbox entries. Line breaks and model messages do not revise a run."""

    initial: str = field(repr=False)
    base_revision: int = 0
    follow_ups: tuple[str, ...] = field(default=(), repr=False)

    def __post_init__(self) -> None:
        if type(self.base_revision) is not int or self.base_revision < 0 or not isinstance(self.initial, str):
            raise ValueError("Invalid initial owner instruction")
        if not isinstance(self.follow_ups, tuple) or not all(
            isinstance(item, str) and item.strip() for item in self.follow_ups
        ):
            raise ValueError("Invalid owner follow-ups")

    def append(self, text: str) -> RunInstructions:
        """Return a new snapshot without revising an already admitted decision."""
        return replace(self, follow_ups=(*self.follow_ups, text))

    @property
    def version(self) -> int:
        return self.base_revision + len(self.follow_ups)

    @property
    def count(self) -> int:
        return 1 + len(self.follow_ups)

    @property
    def current(self) -> str:
        """Only a complete, current message can identify a property for exact reuse."""
        return self.follow_ups[-1] if self.follow_ups else self.initial

    @property
    def text(self) -> str:
        return "\n".join((self.initial, *self.follow_ups))

    @cached_property
    def actions(self) -> ActionRequirements:
        """Share constraints within this revision only. Never cache owner text globally."""
        return action_requirements(self.text)

    @cached_property
    def conditions(self) -> str:
        return action_conditions(self.text)

    @cached_property
    def hold_answer(self) -> bool:
        return requires_claim_review(self.text, self.actions.required)

    @cached_property
    def current_goals(self) -> tuple[ActionGoal, ...]:
        """Only the current message may independently supply a verbatim payload."""
        return requested_actions(self.current) if self.follow_ups else self.actions.required

    @cached_property
    def action_goal_ids(self) -> tuple[str, ...]:
        return tuple(goal.fingerprint() for goal in self.actions.required)

    def to_dict(self) -> dict[str, Any]:
        return {"initial": self.initial, "base_revision": self.base_revision, "follow_ups": list(self.follow_ups)}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RunInstructions:
        if not isinstance(data, dict) or not isinstance(data.get("follow_ups"), list):
            raise ValueError("Invalid owner instruction snapshot")
        return cls(data["initial"], data["base_revision"], tuple(data["follow_ups"]))
