"""Shared DTOs for function-calling execution."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from ..evidence import EffectCounts
from ..task_budget import TaskCallUsage

if TYPE_CHECKING:
    from ..action_binding import ActionReceipt
    from ..checkpoint import AgentRunCheckpoint
    from magi.tools.effect_ledger import ToolEffectState
    from ..tool_metadata import ToolCapabilityMetadata


@dataclass
class ToolCall:
    """Represents a single tool call from LLM."""

    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ToolCallResult:
    """Result of a tool call execution."""

    tool_call_id: str
    tool_name: str
    success: bool
    data: Any = None
    error: str | None = None
    error_code: str | None = None
    execution_time: float = 0.0
    model_text: str | None = None
    effect_metadata: ToolCapabilityMetadata | None = None
    effect_state: ToolEffectState | None = None
    file_read_scope: str | None = field(default=None, repr=False)
    action_receipts: tuple[ActionReceipt, ...] = ()
    delegated_reads: tuple[ActionReceipt, ...] = field(default=(), repr=False)
    dispatched_arguments: dict[str, Any] | None = field(default=None, repr=False)

    @property
    def execution_time_ms(self) -> int:
        return max(0, round(self.execution_time * 1000))


@dataclass(frozen=True, slots=True)
class ToolObservation:
    """Transient result for the caller's prompt projection, without instruction or arguments."""

    user_id: str
    session_id: str
    turn_id: str | None
    tool_name: str
    success: bool
    execution_time_ms: int
    error_code: str | None = None
    error: str | None = field(default=None, repr=False)
    data: dict[str, Any] = field(default_factory=dict, repr=False)


DeliveryStatus = Literal["unknown", "completed", "partial", "uncertain", "none", "pending"]


@dataclass
class ExecutionOutcome:
    """Structured result for function-calling execution."""

    status: str
    content: str
    failure_reason: str | None = None
    error_text: str | None = None
    tool_failures: list[dict[str, Any]] = field(default_factory=list)
    attachments: list[dict[str, Any]] = field(default_factory=list)
    message_payload: dict[str, Any] = field(default_factory=dict)
    context_usage: dict[str, Any] | None = None
    iterations: int = 0
    snapshot: "AgentRunCheckpoint | None" = None
    stop_reason: str | None = None
    delivery_status: DeliveryStatus = "unknown"
    effects: EffectCounts = field(default_factory=EffectCounts)
    call_usage: TaskCallUsage | None = None
    streaming_held: bool = False
    observed_reads: tuple[ActionReceipt, ...] = field(default=(), repr=False)

    @property
    def resumable(self) -> bool:
        return self.snapshot is not None and self.status in {"suspended", "detached"}

    @property
    def succeeded(self) -> bool:
        return self.status == "completed" and self.delivery_status == "completed" and not self.effects.uncertain

    @property
    def partially_delivered(self) -> bool:
        return self.status == "completed" and self.delivery_status == "partial" and not self.effects.uncertain

    @property
    def rejection_reason(self) -> str:
        if self.effects.uncertain or self.delivery_status == "uncertain":
            return "uncertain_effect"
        return self.failure_reason or (self.status if self.status != "completed" else "incomplete_delivery")

    @property
    def detached(self) -> bool:
        return self.status == "detached"

    def receipt(self) -> dict[str, Any]:
        """Return terminal metadata without answers, inputs, checkpoints or tool payloads."""
        return {
            "status": self.status,
            "stop_reason": self.stop_reason,
            "delivery_status": self.delivery_status,
            "resumable": self.resumable,
            "iterations": self.iterations,
            "effects": asdict(self.effects),
            "call_usage": asdict(self.call_usage) if self.call_usage is not None else None,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.receipt(),
            "content": self.content,
            "failure_reason": self.failure_reason,
            "error_text": self.error_text,
            "tool_failures": list(self.tool_failures),
            "attachments": list(self.attachments),
            "message_payload": dict(self.message_payload),
            "context_usage": (
                dict(self.context_usage)
                if isinstance(self.context_usage, dict)
                else None
            ),
            "snapshot": self.snapshot.to_dict() if self.snapshot is not None else None,
        }
