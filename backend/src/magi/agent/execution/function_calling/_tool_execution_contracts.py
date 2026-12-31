"""Internal contracts shared by function-calling tool executors."""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from magi.control.cancel import CancelToken
from magi.control.permission.contracts import EMPTY_PERMISSION_EVIDENCE, PermissionEvidence
from ..instructions import RunInstructions
from ..evidence import ToolExecutionEvidence
from ..reasoning import ReasoningPolicy, ReasoningState
from ..tool_invocation_service import ToolInvocationService
from .types import ToolCall, ToolCallResult
from magi.core.recall_dialogue import ConversationTurn
from magi.core.tool_context import PlanTargetBinder, ToolExecutionContext
from magi.skills.allowed_tools_rules import ToolRule
from magi.tools.registry_index import SKILL_TOOL_PREFIX
from magi.utils.workspace_access import WorkspaceViolation


class _ToolRegistryProtocol(Protocol):
    def resolve_tool_name(self, tool_name: str) -> str: ...

    def get_skill_metadata(self, name: str) -> Any | None: ...

    def get_tool_info(self, tool_name: str) -> dict[str, Any] | None: ...


class _FunctionCallingToolExecutionHostProtocol(Protocol):
    skill_runner: Any
    tool_registry: _ToolRegistryProtocol
    _tool_invocation_service: ToolInvocationService
    _SLOW_SCAN_WARNING_SECONDS: float

    def instruction_current(self) -> bool: ...

    @property
    def dispatch_check(self) -> Callable[[], Awaitable[None]] | None: ...

    def _resolve_execution_workspace(self, execution_workspace: str | None) -> str: ...

    def _apply_execution_guardrails(
        self,
        *,
        execution_preset: str,
        tool_name: str,
        arguments: dict[str, Any],
        execution_workspace: str | None,
    ) -> dict[str, Any] | WorkspaceViolation: ...

    def _resolve_permission_gateway(self) -> Any: ...

    async def _gate_tool_call(
        self,
        *,
        tool_call: ToolCall,
        tool_name: str,
        arguments: dict[str, Any],
        agent_id: str,
        session_id: str | None,
        turn_id: str | None,
        workspace: str | None,
        execution_preset: str,
        start_time: float,
        skill_preapproval_rules: tuple[ToolRule, ...],
        execution_context: ToolExecutionContext | None = None,
        evidence: PermissionEvidence = EMPTY_PERMISSION_EVIDENCE,
    ) -> ToolCallResult | None: ...

    def _resolve_scan_root_path(self, path_value: Any, execution_workspace: str | None) -> str: ...


@dataclass(slots=True)
class _RegisteredToolExecutionRequest:
    tool_call: ToolCall
    tool_name: str
    arguments: dict[str, Any]
    user_id: str
    session_id: str | None
    turn_id: str | None
    execution_preset: str
    execution_agent_id: str
    execution_workspace: str | None
    run_id: str
    run_revision: int
    reasoning_policy: ReasoningPolicy | None
    reasoning_state: ReasoningState | None
    instructions: RunInstructions
    iteration: int | None
    start_time: float
    token: CancelToken
    workspace_root: str
    skill_preapproval_rules: tuple[ToolRule, ...]
    input_source: object = None
    evidence: tuple[ToolExecutionEvidence, ...] = ()
    recall_dialogue: tuple[ConversationTurn, ...] = ()
    parent_dialogue: str = ""
    allow_memory_lookup: bool = False
    discovery_exclusions: frozenset[str] = frozenset()
    bind_plan_target: PlanTargetBinder | None = None

    @property
    def skill_name(self) -> str:
        return self.tool_name.removeprefix(SKILL_TOOL_PREFIX)


@dataclass(slots=True)
class _SkillTraceContext:
    trace_id: str | None
    parent_span_id: str | None
    args_list: list[str]
    args_summary: str | None
    started_at: float
    started_mono: float


@dataclass(slots=True)
class _SkillResultSnapshot:
    duration_ms: float
    finished_at: float
    success: bool
    content: str | None
    error: str | None
    result_summary: str | None
    fork_mode: bool
    allowed_tools: tuple[str, ...] | None


def _cancelled_tool_call_result(request: _RegisteredToolExecutionRequest) -> ToolCallResult:
    return ToolCallResult(
        tool_call_id=request.tool_call.id,
        tool_name=request.tool_name,
        success=False,
        error="Run cancelled before tool execution",
        error_code="CANCELLED",
        execution_time=time.time() - request.start_time,
    )


def _failed_tool_call_result(
    request: _RegisteredToolExecutionRequest,
    exc: Exception,
) -> ToolCallResult:
    return ToolCallResult(
        tool_call_id=request.tool_call.id,
        tool_name=request.tool_name,
        success=False,
        error=str(exc),
        execution_time=time.time() - request.start_time,
    )
