"""Typed contracts for the chat task-agent pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.storage_models.delivery_plan import DeliveryPlan

from ....agent.runtime.contracts import FactRecord
from magi.control.run_control import RunControl, null_run_control
from ..common import (
    BaseAdmissionDecision,
    BaseRuntimeContext,
    ExecutionRequest,
    GenericFactPayload,
    IncomingFactKind,
    TaskFactPayload,
)
from .run_contracts import AgentRun
from ...execution.capability_resolver import CapabilityResolution
from ...execution.reasoning import ReasoningPolicy, ReasoningPreference
from magi.skills.allowed_tools_rules import ToolRule


if TYPE_CHECKING:
    from magi.context.schema import PromptAssemblyContext
    from magi.personality.communication import ConversationLanguage


class AssistantSurfaceMode(str, Enum):
    """How the assistant should surface this turn in chat UI."""

    NONE = "none"
    REACTION_ONLY = "reaction_only"
    FINAL_ONLY = "final_only"
    INTERIM_THEN_FINAL = "interim_then_final"


class ThinkingIndicatorMode(str, Enum):
    """How prominently chat should show an in-progress indicator."""

    HIDDEN = "hidden"
    SUBTLE = "subtle"
    VISIBLE = "visible"


class TraceDisplayMode(str, Enum):
    """How tool-chain and execution trace should appear in chat."""

    NONE = "none"
    COLLAPSIBLE = "collapsible"
    PROMINENT = "prominent"


@dataclass(slots=True)
class TurnUXPlan:
    """Presentation-facing policy for one admitted turn."""

    assistant_surface_mode: AssistantSurfaceMode = AssistantSurfaceMode.FINAL_ONLY
    thinking_indicator: ThinkingIndicatorMode = ThinkingIndicatorMode.HIDDEN
    trace_display_mode: TraceDisplayMode = TraceDisplayMode.NONE
    allow_trace_collapse: bool = False
    interim_text: str | None = None
    reaction_emoji: str | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize the UX plan for notifications and transport payloads."""
        payload: dict[str, Any] = {
            "assistant_surface_mode": self.assistant_surface_mode.value,
            "thinking_indicator": self.thinking_indicator.value,
            "trace_display_mode": self.trace_display_mode.value,
            "allow_trace_collapse": self.allow_trace_collapse,
        }
        if self.interim_text is not None:
            payload["interim_text"] = self.interim_text
        if self.reaction_emoji is not None:
            payload["reaction_emoji"] = self.reaction_emoji
        return payload


@dataclass(slots=True, kw_only=True)
class ChatRuntimeContext(BaseRuntimeContext):
    """Fully built runtime context for a chat task-agent turn."""

    conversation_history: list[dict[str, Any]]
    sticker_catalog: list[dict[str, str]] = field(default_factory=list)
    recent_tool_errors: list[dict[str, Any]] = field(default_factory=list)
    recent_tool_state: list[dict[str, Any]] = field(default_factory=list)
    active_run: AgentRun | None = None
    session_run_id: str | None = None
    session_run_revision: int = 0
    session_run_disposition: str | None = None
    planner_fact: FactRecord | None = None
    planner_fact_kind: IncomingFactKind = IncomingFactKind.OTHER_FACT
    planner_payload: TaskFactPayload = field(default_factory=GenericFactPayload)
    reply_context: "ChatReplyContext | None" = None
    recall_feedback: "RecallFeedbackContext | None" = None
    owner_recall_delivery_plan: DeliveryPlan | None = None
    origin_owner_ref: str | None = None
    session_summary: str | None = None
    model_context_revision: int = 0
    current_turn_in_model_context: bool = False
    active_persona_id: str | None = None
    conversation_language: ConversationLanguage | None = None
    streaming_chat_enabled: bool = False
    allow_media_grounding_for_conversation: bool = False
    core_model_supports_vision: bool = False
    core_model_supports_tool_calls: bool = True
    control: RunControl = field(default_factory=null_run_control)


@dataclass(slots=True)
class ChatReplyContext:
    """Compact runtime context for one replied-to message."""

    message_id: str
    role: str
    content_excerpt: str
    is_explicit_reply: bool
    references_prior_turn: bool
    structured_payload: dict[str, Any] | None = None


@dataclass(slots=True)
class RecallFeedbackContext:
    """Resolved evidence and target for one turn-local recall correction."""

    kind: str
    target_message_id: str
    original_question: str
    previous_answer_excerpt: str
    recalled_memories: list[dict[str, Any]] = field(default_factory=list)
    recalled_memory_summary: dict[str, Any] | None = None
    finding_ref: str | None = None
    valid: bool = True
    error_code: str | None = None


@dataclass(slots=True, kw_only=True)
class TurnAdmissionDecision(BaseAdmissionDecision):
    """Domain admission plus unified-run policy for one chat fact."""

    ux_plan: TurnUXPlan = field(default_factory=TurnUXPlan)
    tools: list[str] = field(default_factory=list)
    task_hint: dict[str, Any] = field(default_factory=dict)
    reasoning_preference: ReasoningPreference = ReasoningPreference.AUTO
    capability_resolution: CapabilityResolution | None = None
    required_memory_query: str | None = None
    verify_personal_fact: bool = False
    reported_incident: bool = False
    allow_memory_lookup: bool = True

    @property
    def requires_memory_evidence(self) -> bool:
        """Whether an explicit lookup or a personal fact must ground the response."""
        return self.required_memory_query is not None or self.verify_personal_fact


@dataclass(slots=True)
class ChatExecutionRequest(ExecutionRequest):
    """The ordinary agent handler consumes a chat admission and its live controls."""

    context: ChatRuntimeContext
    admission: TurnAdmissionDecision


@dataclass(slots=True)
class PreparedAgentRunRequest(ChatExecutionRequest):
    """Chat-prepared inputs used to build the engine-level AgentRunRequest."""

    prompt_context: PromptAssemblyContext | None = None
    system_prompt: str = ""
    runtime_world_state: str = ""
    working_context: str = ""
    selected_tools: list[str] = field(default_factory=list)
    reasoning_policy: ReasoningPolicy = field(default_factory=ReasoningPolicy)
    context_sources: tuple[dict[str, Any], ...] = ()
    skill_preapproval_rules: tuple[ToolRule, ...] = ()


@dataclass(slots=True)
class ChatParseOutcome:
    """Post-processing outcome for emitted chat results."""

    emitted: bool
    stored_history: bool
    memory_updated: bool
    tool_loop_recorded: bool
