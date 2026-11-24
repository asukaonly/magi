"""Personality layer data models."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List


class InteractionOutcome(Enum):
    """Interaction result classification from post-turn analysis."""

    SUCCESS = "success"
    PARTIAL_SUCCESS = "partial"
    FAILURE = "failure"
    REJECTED = "rejected"
    ERROR = "error"
    TIMEOUT = "timeout"


class EngagementLevel(Enum):
    """User engagement level from post-turn analysis."""

    NONE = "none"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    VERY_HIGH = "very_high"


class SatisfactionLevel(Enum):
    """User satisfaction signal from post-turn interaction analysis."""

    VERY_LOW = "very_low"
    LOW = "low"
    NEUTRAL = "neutral"
    HIGH = "high"
    VERY_HIGH = "very_high"


class AmbiguityTolerance(Enum):
    """Ambiguity tolerance."""

    IMPATIENT = "impatient"
    CAUTIOUS = "cautious"
    ADAPTIVE = "adaptive"


@dataclass
class TaskBehaviorProfile:
    """Static task behavior defaults, without stored-interaction inference."""

    task_category: str
    information_density: str = "medium"
    ambiguity_tolerance: AmbiguityTolerance = AmbiguityTolerance.ADAPTIVE
    response_prefers: List[str] = field(default_factory=list)
    response_avoids: List[str] = field(default_factory=list)
    error_tolerance: float = 0.5
    proactivity: str = "reactive"
