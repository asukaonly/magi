"""Shared models for one function-calling execution step."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..action_receipts import ActionCoverage
from ..instructions import RunInstructions
from ..plan_evidence import plan_reference
from ..tool_metadata import ToolEffectClass
from ..task_budget import task_step_limit
from ..tool_progress import ToolProgress
from ..evidence import ToolExecutionEvidence
from ..journal import AgentRunJournal
from ..model_attempt import ModelDecision
from ..reasoning import ReasoningPolicy, ReasoningState
from ..run_plan_port import RunPlanReader
from ..model_context_port import ModelContextPort
from ..model_capabilities import ModelCapabilityProfile
from magi.runtime_trace.context_sent import InputPrivacy
from magi.skills.allowed_tools_rules import ToolRule


@dataclass(slots=True)
class FunctionCallingStepState:
    """Mutable loop state shared across bounded function-calling steps."""

    messages: list[dict[str, Any]]
    effective_system_prompt: str
    tools: list[dict[str, Any]]
    instructions: RunInstructions
    selected_tool_names: list[str] = field(default_factory=list)
    required_tool_names: set[str] = field(default_factory=set)
    pending_tool_names: set[str] = field(default_factory=set)
    iteration: int = 0
    step_limit: int = field(default_factory=task_step_limit)
    owner_id: str = ""
    execution_preset: str = "chat"
    execution_agent_id: str = "chat_agent"
    session_id: str | None = None
    requires_authorization: bool = False
    allow_memory_lookup: bool = True
    stop_reason: str | None = None
    tool_failures: list[dict[str, Any]] = field(default_factory=list)
    chat_attachments: list[dict[str, Any]] = field(default_factory=list)
    message_payload: dict[str, Any] = field(default_factory=dict)
    allow_attachment_grounding: bool = False
    tool_expansion_count: int = 0
    tool_progress: ToolProgress = field(default_factory=ToolProgress)
    blocked_attempts: dict[str, str | None] = field(default_factory=dict)
    suppressed_tool_names: set[str] = field(default_factory=set)
    contextual_resident_tools: set[str] = field(default_factory=set)
    model_capabilities: ModelCapabilityProfile | None = None
    latest_context_usage: dict[str, Any] | None = None
    tool_evidence: list[ToolExecutionEvidence] = field(default_factory=list)
    final_actions: ActionCoverage | None = field(default=None, repr=False)
    repair_iterations: int = 0
    journal: AgentRunJournal | None = None
    input_privacy: InputPrivacy | None = None
    run_id: str = ""
    reasoning_policy: ReasoningPolicy | None = None
    reasoning_state: ReasoningState | None = None
    run_plan_reader: RunPlanReader | None = None
    model_context_port: ModelContextPort | None = None
    model_context_turn_id: str | None = None

    def observe(self, evidence: ToolExecutionEvidence, message: dict[str, Any]) -> None:
        """Keep the model citation and the evidence admitted for the next decision together."""
        if "todo_write" in self.selected_tool_names:
            message = {**message, "content": plan_reference(evidence) + message["content"]}
        self.tool_evidence.append(evidence)
        self.messages.append(message)

    @property
    def hold_answer(self) -> bool:
        """Hold private results for authorization and stateful results for claim review."""
        return self.instructions.hold_answer or any(
            item.tool_name == "memory_query" or item.uncertain or item.effect_class != ToolEffectClass.READ_ONLY.value
            for item in self.tool_evidence
        )

    def decision(self, reason: str) -> ModelDecision:
        """Capture the active instruction revision before any provider attempt."""
        return ModelDecision(
            self.journal, self.iteration, self.instructions.version, reason, input_privacy=self.input_privacy,
        )


@dataclass(slots=True)
class FunctionCallingStepOutcome:
    """Result of executing one bounded function-calling step."""

    status: str
    iteration: int
    content: str = ""
    failure_reason: str | None = None
    error_text: str | None = None


@dataclass(slots=True)
class StepExecutionContext:
    """Stable context for one function-calling loop step."""

    instructions: RunInstructions
    user_id: str
    session_id: str | None
    run_id: str
    run_revision: int
    turn_id: str | None
    execution_preset: str
    execution_agent_id: str
    execution_workspace: str | None
    skill_preapproval_rules: tuple[ToolRule, ...] = ()
    observed_evidence: tuple[ToolExecutionEvidence, ...] = ()
