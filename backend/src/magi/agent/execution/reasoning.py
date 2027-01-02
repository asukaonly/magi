"""Evidence-driven reasoning policy for unified agent steps."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ...config.models import ThinkingDepth
from ...core.reasoning import FixedReasoning, ReasoningEffort


def _fixed_depth(choice: FixedReasoning) -> ThinkingDepth:
    if choice.effort is ReasoningEffort.OFF:
        return ThinkingDepth.NONE
    if choice.effort is ReasoningEffort.ON:
        return ThinkingDepth.HIGH
    return ThinkingDepth(choice.effort.value)


class ReasoningPreference(str, Enum):
    """Product-level user preference, independent of provider dialects."""

    AUTO = "auto"
    FAST = "fast"
    DEEP = "deep"


@dataclass(frozen=True, slots=True)
class ReasoningPolicy:
    """Immutable bounds for one parent run."""

    preference: ReasoningPreference = ReasoningPreference.AUTO
    initial_depth: ThinkingDepth = ThinkingDepth.LOW
    maximum_depth: ThinkingDepth = ThinkingDepth.MAX
    max_escalations: int = 2
    escalation_step: int = 2
    fixed: FixedReasoning | None = None

    def __post_init__(self) -> None:
        if self.fixed is not None and (
            self.preference is not ReasoningPreference.AUTO
            or self.initial_depth is not _fixed_depth(self.fixed)
            or self.maximum_depth is not self.initial_depth
            or self.max_escalations != 0
        ):
            raise ValueError("A fixed reasoning choice must bind exactly one depth")
        if _rank(self.initial_depth) > _rank(self.maximum_depth):
            raise ValueError("initial reasoning depth must not exceed the maximum")
        if self.max_escalations < 0:
            raise ValueError("reasoning escalation budget must not be negative")
        if self.escalation_step < 1:
            raise ValueError("reasoning escalation step must be positive")

    @classmethod
    def from_preference(
        cls, preference: ReasoningPreference, *, fixed: FixedReasoning | None = None,
    ) -> "ReasoningPolicy":
        if fixed is not None:
            depth = _fixed_depth(fixed)
            return cls(
                preference=preference, fixed=fixed, initial_depth=depth, maximum_depth=depth,
                max_escalations=0,
            )
        if preference is ReasoningPreference.FAST:
            return cls(
                preference=preference,
                initial_depth=ThinkingDepth.NONE,
                maximum_depth=ThinkingDepth.LOW,
                max_escalations=1,
                escalation_step=1,
            )
        if preference is ReasoningPreference.DEEP:
            return cls(
                preference=preference,
                initial_depth=ThinkingDepth.MEDIUM,
                maximum_depth=ThinkingDepth.MAX,
                max_escalations=2,
                escalation_step=1,
            )
        return cls(preference=preference)

    def to_dict(self) -> dict[str, object]:
        return {
            "preference": self.preference.value,
            **({"fixed": self.fixed.model_dump(mode="json")} if self.fixed else {}),
            "initial_depth": self.initial_depth.value,
            "maximum_depth": self.maximum_depth.value,
            "max_escalations": self.max_escalations,
            "escalation_step": self.escalation_step,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ReasoningPolicy":
        return cls(
            preference=ReasoningPreference(str(value["preference"])),
            fixed=FixedReasoning.model_validate(value["fixed"]) if "fixed" in value else None,
            initial_depth=ThinkingDepth(str(value["initial_depth"])),
            maximum_depth=ThinkingDepth(str(value["maximum_depth"])),
            max_escalations=int(value["max_escalations"]),
            escalation_step=int(value["escalation_step"]),
        )


@dataclass(slots=True)
class ReasoningState:
    """Monotonic reasoning state persisted with a run checkpoint."""

    requested_depth: ThinkingDepth
    effective_depth: ThinkingDepth
    escalation_count: int = 0
    last_reason: str = "initial_policy"

    @classmethod
    def start(cls, policy: ReasoningPolicy) -> "ReasoningState":
        return cls(
            requested_depth=policy.initial_depth,
            effective_depth=policy.initial_depth,
        )

    def next_target(
        self, policy: ReasoningPolicy, resolve: Callable[[ThinkingDepth], ThinkingDepth],
    ) -> ThinkingDepth | None:
        """Offer one policy step only if a deeper setting is reachable.

        Adjacent targets may map to the same setting. Look ahead without
        granting later steps or consuming their independent approvals.
        """
        if self.escalation_count >= policy.max_escalations:
            return None
        current = resolve(self.requested_depth)
        candidate = self.requested_depth
        first = None
        for _ in range(self.escalation_count, policy.max_escalations):
            if _rank(candidate) >= _rank(policy.maximum_depth):
                break
            # Exact-only levels never add steps to the three automatic strategies.
            choices = [d for d in _DEPTHS if _rank(candidate) < _rank(d) <= _rank(policy.maximum_depth)]
            if not choices:
                break
            candidate = choices[min(policy.escalation_step, len(choices)) - 1]
            first = first or candidate
            effective = resolve(candidate)
            if effective != current:
                return first if _rank(effective) > _rank(current) else None
        return None

    def escalate(
        self, policy: ReasoningPolicy, *, reason: str, resolve: Callable[[ThinkingDepth], ThinkingDepth],
    ) -> bool:
        """Apply one approved target and record the effective provider setting."""
        target = self.next_target(policy, resolve)
        if target is None:
            return False
        self.requested_depth = target
        self.effective_depth = resolve(target)
        self.escalation_count += 1
        self.last_reason = reason
        return True

    def to_dict(self) -> dict[str, object]:
        return {
            "requested_depth": self.requested_depth.value,
            "effective_depth": self.effective_depth.value,
            "escalation_count": self.escalation_count,
            "last_reason": self.last_reason,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "ReasoningState":
        return cls(
            requested_depth=ThinkingDepth(str(value["requested_depth"])),
            effective_depth=ThinkingDepth(str(value["effective_depth"])),
            escalation_count=int(value["escalation_count"]),
            last_reason=str(value["last_reason"]),
        )


_DEPTHS = (
    ThinkingDepth.NONE,
    ThinkingDepth.LOW,
    ThinkingDepth.MEDIUM,
    ThinkingDepth.HIGH,
    ThinkingDepth.MAX,
)


_DEPTH_RANK = {depth: rank for rank, depth in enumerate(ThinkingDepth)}


def _rank(depth: ThinkingDepth) -> int:
    return _DEPTH_RANK[depth]


__all__ = ["ReasoningPolicy", "ReasoningPreference", "ReasoningState"]
