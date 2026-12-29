"""Single front-door request for every unified agent run."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from ...turn_input import UserTurnInput
from ....runtime_trace.context_sent import InputPrivacy
from ....context.prompt_lifecycle import (
    require_stable_system_prompt,
    resolve_headless_system_prompt,
)
from magi.agent.execution.initial_read import InitialRead
from magi.control.run_control import RunControl
from magi.skills.allowed_tools_rules import ToolRule

from ..completion_policy import CompletionPolicy
from ..checkpoint import AgentRunCheckpoint
from ..model_capabilities import ModelCapabilityProfile
from ..model_context_port import ModelContextPort
from ..reasoning import ReasoningPolicy, ReasoningState
from ..run_plan_port import NullRunPlanReader, RunPlanReader


@dataclass(slots=True)
class AgentRunRequest:
    """A complete bounded run, independent of semantic route classification."""

    turn: UserTurnInput
    system_prompt: str
    selected_tools: list[str]
    user_id: str

    run_id: str = field(default_factory=lambda: uuid4().hex)
    parent_run_id: str | None = None
    checkpoint: AgentRunCheckpoint | None = None
    session_id: str | None = None
    run_revision: int = 0
    turn_id: str | None = None
    conversation_history: list[dict[str, Any]] | None = None
    session_summary: str | None = None
    session_origin: str | None = None
    reply_context: Any | None = None
    runtime_world_state: str = ""
    working_context: str = ""
    ephemeral_context: str | None = None

    max_iterations: int | None = None
    execution_preset: str = "chat"
    execution_agent_id: str = "chat_agent"
    execution_workspace: str | None = None
    llm_timeout_seconds: float | None = None
    final_response_json_mode: bool = False
    reasoning_policy: ReasoningPolicy = field(default_factory=ReasoningPolicy)
    reasoning_state: ReasoningState | None = None
    completion_policy: CompletionPolicy = field(default_factory=CompletionPolicy)
    context_sources: tuple[dict[str, Any], ...] = ()
    capability_resolution: dict[str, Any] = field(default_factory=dict)
    run_plan_reader: RunPlanReader = field(default_factory=NullRunPlanReader)
    model_capabilities: ModelCapabilityProfile | None = None
    skill_preapproval_rules: tuple[ToolRule, ...] = ()
    model_context_port: ModelContextPort | None = None
    current_turn_in_model_context: bool = False
    initial_read: InitialRead | None = None
    model_audience: tuple[str, str] | None = None
    allow_memory_lookup: bool = True
    input_privacy: InputPrivacy = field(default_factory=InputPrivacy)

    control: RunControl | None = None
    before_dispatch: Callable[[], Awaitable[None]] | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        self.system_prompt = require_stable_system_prompt(self.system_prompt)
        if ((self.turn.user_id and self.turn.user_id != self.user_id)
                or (self.turn.session_id and self.turn.session_id != self.session_id)):
            raise PermissionError("Turn identity does not match the requesting run")
        if self.max_iterations is not None and (type(self.max_iterations) is not int or self.max_iterations < 1):
            raise ValueError("The iteration limit must be a positive integer")
        if self.checkpoint is None:
            return
        self.checkpoint.verify_origin(
            self.user_id, self.session_id, self.turn_id, authorized=self.before_dispatch is not None,
        )
        self.max_iterations = min(self.max_iterations or self.checkpoint.step_limit, self.checkpoint.step_limit)
        self.allow_memory_lookup = self.allow_memory_lookup and self.checkpoint.allow_memory_lookup
        require_stable_system_prompt(self.checkpoint.effective_system_prompt)
        self.run_id = self.checkpoint.run_id
        self.run_revision = self.checkpoint.instructions.base_revision
        self.reasoning_policy = self.checkpoint.reasoning_policy
        self.reasoning_state = self.checkpoint.reasoning_state
        plan = self.run_plan_reader.current()
        if self.checkpoint.run_plan_id is None:
            return
        if plan is None or plan.plan_id != self.checkpoint.run_plan_id:
            raise RuntimeError("Checkpoint run plan is unavailable for the canonical run")
        if plan.version < self.checkpoint.run_plan_version:
            raise RuntimeError("Checkpoint run plan version is newer than the plan store")

    @property
    def is_root_chat(self) -> bool:
        """Only the foreground root can own chat handoff controls."""
        return self.execution_preset == "chat" and self.parent_run_id is None

    @classmethod
    def headless(
        cls,
        *,
        turn: UserTurnInput,
        selected_tools: list[str],
        user_id: str,
        session_id: str | None = None,
        system_prompt: str | None = None,
        turn_id: str | None = None,
        conversation_history: list[dict[str, Any]] | None = None,
        max_iterations: int | None = None,
        execution_preset: str = "background",
        execution_agent_id: str = "chat_agent",
        execution_workspace: str | None = None,
        control: RunControl | None = None,
        before_dispatch: Callable[[], Awaitable[None]] | None = None,
        model_audience: tuple[str, str] | None = None,
        allow_memory_lookup: bool = True,
        reasoning_policy: ReasoningPolicy | None = None,
        reasoning_state: ReasoningState | None = None,
        llm_timeout_seconds: float | None = None,
        final_response_json_mode: bool = False,
        runtime_world_state: str = "",
        working_context: str = "",
        ephemeral_context: str | None = None,
        context_sources: tuple[dict[str, Any], ...] = (),
        checkpoint: AgentRunCheckpoint | None = None,
        run_id: str | None = None,
        parent_run_id: str | None = None,
        run_revision: int = 0,
        run_plan_reader: RunPlanReader | None = None,
        skill_preapproval_rules: tuple[ToolRule, ...] = (),
        model_context_port: ModelContextPort | None = None,
        current_turn_in_model_context: bool = False,
        model_capabilities: ModelCapabilityProfile | None = None,
    ) -> "AgentRunRequest":
        return cls(
            turn=turn,
            system_prompt=resolve_headless_system_prompt(system_prompt),
            selected_tools=selected_tools,
            user_id=user_id,
            run_id=run_id or uuid4().hex,
            parent_run_id=parent_run_id,
            checkpoint=checkpoint,
            session_id=session_id,
            run_revision=run_revision,
            turn_id=turn_id,
            conversation_history=conversation_history,
            max_iterations=max_iterations,
            execution_preset=execution_preset,
            execution_agent_id=execution_agent_id,
            execution_workspace=execution_workspace,
            control=control,
            before_dispatch=before_dispatch,
            model_audience=model_audience,
            allow_memory_lookup=allow_memory_lookup,
            reasoning_policy=reasoning_policy or ReasoningPolicy(),
            reasoning_state=reasoning_state,
            llm_timeout_seconds=llm_timeout_seconds,
            final_response_json_mode=final_response_json_mode,
            runtime_world_state=runtime_world_state,
            working_context=working_context,
            ephemeral_context=ephemeral_context,
            context_sources=context_sources,
            run_plan_reader=run_plan_reader or NullRunPlanReader(),
            skill_preapproval_rules=skill_preapproval_rules,
            model_context_port=model_context_port,
            current_turn_in_model_context=current_turn_in_model_context,
            model_capabilities=model_capabilities,
        )


__all__ = ["AgentRunRequest"]
