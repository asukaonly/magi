"""Typed provenance shared by domain drivers and background runs."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, get_args
from .endpoints import IngressContext

RunTriggerType = Literal[
    "user_message", "user_steer", "user_retract", "user_command", "external_inbound",
    "scheduled", "batch", "source_event", "agent_self", "child_run", "child_run_completed",
    "background_resume", "unverified",
]
RUN_TRIGGER_TYPES = frozenset(get_args(RunTriggerType))
RUN_TRIGGER_PRIORITIES = frozenset({"foreground", "background", "deferred"})


@dataclass(frozen=True, slots=True)
class RunTrigger:
    """Describes how / why a run was started.

    Carried on ``AgentRun.trigger`` so observability, delivery, and retract
    propagation can preserve provenance.
    """
    trigger_type: RunTriggerType
    source_channel: str | None
    requester: str
    priority: str
    correlation: list[str] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)
    ingress: IngressContext | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.requester, str) or not self.requester.strip():
            raise ValueError("Run trigger requires a requester")
        if self.source_channel is not None and not isinstance(self.source_channel, str):
            raise ValueError("Run trigger source channel must be a string")
        if not isinstance(self.correlation, list) or not all(isinstance(key, str) for key in self.correlation):
            raise ValueError("Run trigger correlation must be a string list")
        if not isinstance(self.payload, dict):
            raise ValueError("Run trigger payload must be an object")
        if not isinstance(self.trigger_type, str) or self.trigger_type not in RUN_TRIGGER_TYPES:
            raise ValueError(
                f"RunTrigger.trigger_type must be one of {sorted(RUN_TRIGGER_TYPES)}, "
                f"got {self.trigger_type!r}"
            )
        if not isinstance(self.priority, str) or self.priority not in RUN_TRIGGER_PRIORITIES:
            raise ValueError(
                f"RunTrigger.priority must be one of {sorted(RUN_TRIGGER_PRIORITIES)}, "
                f"got {self.priority!r}"
            )

    def to_dict(self) -> dict[str, Any]:
        return {
            "trigger_type": self.trigger_type,
            "source_channel": self.source_channel,
            "requester": self.requester,
            "priority": self.priority,
            "correlation": list(self.correlation),
            "payload": dict(self.payload),
            "ingress": self.ingress.to_dict() if self.ingress is not None else None,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> RunTrigger:
        return cls(
            trigger_type=d["trigger_type"],
            source_channel=d.get("source_channel"),
            requester=d["requester"],
            priority=d["priority"],
            correlation=d.get("correlation", []),
            payload=d.get("payload", {}),
            ingress=IngressContext.from_dict(d["ingress"]) if d.get("ingress") is not None else None,
        )


__all__ = ["RUN_TRIGGER_PRIORITIES", "RUN_TRIGGER_TYPES", "RunTrigger", "RunTriggerType"]
