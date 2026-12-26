"""Typed checkpoint for resuming a unified agent run at a loop boundary."""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from ...utils.message_images import with_image_references
from .evidence import ToolExecutionEvidence
from .reasoning import ReasoningPolicy, ReasoningState


@dataclass(slots=True)
class AgentRunCheckpoint:
    """Complete model-facing and governance state captured between steps."""

    run_id: str
    user_id: str
    session_id: str | None
    turn_id: str | None
    requires_authorization: bool
    allow_memory_lookup: bool
    messages: list[dict[str, Any]]
    effective_system_prompt: str
    iteration: int
    reasoning_policy: ReasoningPolicy
    reasoning_state: ReasoningState
    run_plan_id: str | None = None
    run_plan_version: int = 0
    instruction_version: int = 0
    active_instruction_count: int = 1
    owner_input: str = field(default="", repr=False)
    selected_tool_names: list[str] = field(default_factory=list)
    required_tool_names: set[str] = field(default_factory=set)
    pending_tool_names: set[str] = field(default_factory=set)
    repair_iterations: int = 0
    tool_evidence: list[ToolExecutionEvidence] = field(default_factory=list)
    tool_failures: list[dict[str, Any]] = field(default_factory=list)
    chat_attachments: list[dict[str, Any]] = field(default_factory=list)
    message_payload: dict[str, Any] = field(default_factory=dict)
    tool_expansion_count: int = 0
    consecutive_failed_tool_iterations: int = 0
    all_tools_failed: bool = False
    failed_tool_call_fingerprints: set[str] = field(default_factory=set)
    failure_signature_counts: dict[str, int] = field(default_factory=dict)
    repeated_blocker_tool_names: set[str] = field(default_factory=set)
    suppressed_tool_names: set[str] = field(default_factory=set)
    reason: str = "checkpoint"
    note: str = ""

    def verify_origin(
        self, user_id: str, session_id: str | None, turn_id: str | None, *, authorized: bool,
    ) -> None:
        """Require the same authenticated origin and a live check for protected snapshots."""
        if (self.user_id, self.session_id, self.turn_id) != (user_id, session_id, turn_id):
            raise PermissionError("Checkpoint origin changed")
        if self.requires_authorization and not authorized:
            raise PermissionError("Checkpoint authorization is no longer available")

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "user_id": self.user_id,
            "session_id": self.session_id,
            "turn_id": self.turn_id,
            "requires_authorization": self.requires_authorization,
            "allow_memory_lookup": self.allow_memory_lookup,
            "messages": [with_image_references(message) for message in deepcopy(self.messages)],
            "effective_system_prompt": self.effective_system_prompt,
            "iteration": self.iteration,
            "reasoning_policy": self.reasoning_policy.to_dict(),
            "reasoning_state": self.reasoning_state.to_dict(),
            "run_plan_id": self.run_plan_id,
            "run_plan_version": self.run_plan_version,
            "instruction_version": self.instruction_version,
            "active_instruction_count": self.active_instruction_count,
            "owner_input": self.owner_input,
            "selected_tool_names": list(self.selected_tool_names),
            "required_tool_names": sorted(self.required_tool_names),
            "pending_tool_names": sorted(self.pending_tool_names),
            "repair_iterations": self.repair_iterations,
            "tool_evidence": [item.to_dict() for item in self.tool_evidence],
            "tool_failures": deepcopy(self.tool_failures),
            "chat_attachments": deepcopy(self.chat_attachments),
            "message_payload": deepcopy(self.message_payload),
            "tool_expansion_count": self.tool_expansion_count,
            "consecutive_failed_tool_iterations": self.consecutive_failed_tool_iterations,
            "all_tools_failed": self.all_tools_failed,
            "failed_tool_call_fingerprints": sorted(self.failed_tool_call_fingerprints),
            "failure_signature_counts": dict(self.failure_signature_counts),
            "repeated_blocker_tool_names": sorted(self.repeated_blocker_tool_names),
            "suppressed_tool_names": sorted(self.suppressed_tool_names),
            "reason": self.reason,
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "AgentRunCheckpoint":
        return cls(
            run_id=str(value["run_id"]),
            user_id=str(value["user_id"]),
            session_id=value["session_id"],
            turn_id=value["turn_id"],
            requires_authorization=value["requires_authorization"] is not False,
            allow_memory_lookup=value["allow_memory_lookup"] is True,
            messages=[with_image_references(message) for message in deepcopy(value["messages"])],
            effective_system_prompt=str(value["effective_system_prompt"]),
            iteration=int(value["iteration"]),
            reasoning_policy=ReasoningPolicy.from_dict(dict(value["reasoning_policy"])),
            reasoning_state=ReasoningState.from_dict(dict(value["reasoning_state"])),
            run_plan_id=(
                str(value["run_plan_id"]) if value.get("run_plan_id") is not None else None
            ),
            run_plan_version=int(value.get("run_plan_version") or 0),
            instruction_version=int(value["instruction_version"]),
            active_instruction_count=int(value["active_instruction_count"]),
            owner_input=str(value["owner_input"]),
            selected_tool_names=[str(item) for item in value["selected_tool_names"]],
            required_tool_names={str(item) for item in value["required_tool_names"]},
            pending_tool_names={str(item) for item in value["pending_tool_names"]},
            repair_iterations=int(value["repair_iterations"]),
            tool_evidence=[
                ToolExecutionEvidence.from_dict(dict(item)) for item in value["tool_evidence"]
            ],
            tool_failures=deepcopy(value["tool_failures"]),
            chat_attachments=deepcopy(value["chat_attachments"]),
            message_payload=deepcopy(value["message_payload"]),
            tool_expansion_count=int(value["tool_expansion_count"]),
            consecutive_failed_tool_iterations=int(value["consecutive_failed_tool_iterations"]),
            all_tools_failed=bool(value["all_tools_failed"]),
            failed_tool_call_fingerprints=set(value["failed_tool_call_fingerprints"]),
            failure_signature_counts={
                str(key): int(count)
                for key, count in dict(value["failure_signature_counts"]).items()
            },
            repeated_blocker_tool_names=set(value["repeated_blocker_tool_names"]),
            suppressed_tool_names=set(value["suppressed_tool_names"]),
            reason=str(value["reason"]),
            note=str(value["note"]),
        )


__all__ = ["AgentRunCheckpoint"]
