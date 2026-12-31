"""Host-only tool context shared by operation admission and bundled tools."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import Field, InstanceOf, PrivateAttr
from magi_plugin_sdk.capabilities import HostMethod
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext

from .recall_dialogue import ConversationTurn
from .tool_capabilities import PrivateToolCaller, ToolCapabilities
from .tool_scope import run_allows_tool


PlanTargetBinder = Callable[[str, str, tuple[str, ...]], str | None]


def _spent_input(name: str, arguments: dict[str, Any]) -> bool:
    return False


class ToolExecutionContext(PublicToolExecutionContext):
    """Keep live service handles and authorization outside the public SDK."""

    capabilities: InstanceOf[ToolCapabilities] | None = Field(default=None, exclude=True)
    before_dispatch: Callable[[], Awaitable[None]] | None = Field(default=None, exclude=True, repr=False, frozen=True)
    call_trigger: Literal["model", "user"] = Field(default="model", exclude=True, frozen=True)
    execution_preset: str = Field(default="chat", exclude=True, frozen=True)
    recall_dialogue: tuple[ConversationTurn, ...] = Field(default=(), exclude=True, repr=False, frozen=True)
    allow_memory_lookup: bool = Field(default=True, exclude=True, frozen=True)
    discovery_exclusions: frozenset[str] = Field(default=frozenset(), exclude=True, repr=False, frozen=True)
    may_request_tool: Callable[[str], bool] | None = Field(default=None, exclude=True, repr=False, frozen=True)
    bind_plan_target: PlanTargetBinder | None = Field(
        default=None, exclude=True, repr=False, frozen=True,
    )
    cancellation: Any = Field(default=None, exclude=True)
    trace_context: Any = Field(default=None, exclude=True)
    host_service_grants: frozenset[HostMethod] = Field(default_factory=frozenset, exclude=True)
    host_service_authorize: Callable[[HostMethod], bool] | None = Field(default=None, exclude=True)

    _confirmation: tuple[str, ...] | None = PrivateAttr(default=None)
    _approved_target: object | None = PrivateAttr(default=None)
    _input_check: Callable[[str, dict[str, Any]], bool] | None = PrivateAttr(default=None)

    @property
    def caller_user_id(self) -> str:
        """Resolve the principal from the host invocation or built-in run context."""
        if self.invocation is not None:
            return self.invocation.principal_id.strip()
        return (self.env_vars.get("user_id") or "").strip()

    def require_private_caller(self, tool_name: str) -> PrivateToolCaller:
        """Bind owner-only operations to the authenticated invocation and active turn grant."""
        owner = self.caller_user_id
        if not owner or not run_allows_tool(self.execution_preset, tool_name, memory=self.allow_memory_lookup):
            raise ValueError("A private owner conversation is required")
        if not self.capabilities or not self.capabilities.private_caller:
            raise ValueError("A live private turn is required")
        return self.capabilities.private_caller(owner)

    @property
    def caller_session_id(self) -> str:
        """Never supplement a sessionless invocation from a different context."""
        if self.invocation is not None:
            return (self.invocation.session_id or "").strip()
        return (self.env_vars.get("session_id") or "").strip()

    def _approval_key(self, name: str, arguments: dict[str, Any]) -> tuple[str, ...]:
        return (
            name, self.workspace, self.caller_user_id, self.caller_session_id,
            self.env_vars.get("turn_id", ""), self.invocation.invocation_id if self.invocation else "",
            json.dumps(arguments, sort_keys=True, allow_nan=False),
        )

    def protect_input(self, name: str, arguments: dict[str, Any], verify: Callable[[], bool]) -> None:
        """Keep an observed input bound to the exact invocation through validation."""
        key = self._approval_key(name, arguments)
        previous = self._input_check

        def consume(tool: str, params: dict[str, Any]) -> bool:
            self._input_check = _spent_input
            return (
                key == self._approval_key(tool, params)
                and (previous is None or previous(tool, params))
                and verify()
            )

        self._input_check = consume

    def consume_input(self, name: str, arguments: dict[str, Any]) -> bool:
        """Recheck the version and value exactly once at dispatch."""
        return self._input_check is None or self._input_check(name, arguments)

    def confirm_invocation(
        self, name: str, arguments: dict[str, Any], *, target: object | None = None,
    ) -> None:
        """Bind fresh user approval to a snapshot of this invocation only."""
        self._confirmation = self._approval_key(name, arguments)
        self._approved_target = target

    def consume_confirmation(
        self, name: str, arguments: dict[str, Any], *, target: object | None = None,
    ) -> bool:
        """Reject missing, changed and reused approvals."""
        confirmed, self._confirmation = self._confirmation, None
        original, self._approved_target = self._approved_target, None
        return target is original and confirmed == self._approval_key(name, arguments)

    async def is_cancelled(self) -> bool:
        """Poll the host stop signal before an operation crosses an effect boundary."""
        if self.cancellation is None:
            return False
        if isinstance(self.cancellation, asyncio.Event):
            return self.cancellation.is_set()
        return bool(await self.cancellation.is_cancelled())


__all__ = ["ToolExecutionContext"]
