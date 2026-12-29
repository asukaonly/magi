"""Tool execution helpers for ToolRegistry."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from dataclasses import dataclass
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool
from magi_plugin_sdk.deadline import Deadline
from magi_plugin_sdk.tools import Tool, ToolErrorCode, ToolResult, ToolSchema
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext

from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import EXTERNAL_SEND_NAMES, binds_approval_to_tool, has_delivery_identity, run_allows_tool, runs_project_code
from ..utils.diagnostic_logging import full_content_logging_enabled
from ..utils.workspace_access import workspace_error
from .catalog_context import execution_schema
from .registry_stats import ToolExecutionStats

logger = logging.getLogger(__name__)

_tool_invocation_lineage: contextvars.ContextVar[tuple[int, str] | None] = (
    contextvars.ContextVar("tool_invocation_lineage", default=None)
)


@dataclass(frozen=True)
class _ToolInvocation:
    registration: object
    requested_name: str
    canonical_name: str
    tool: Tool
    schema: ToolSchema
    stats: ToolExecutionStats


def _normalize_tool_name(tool_name: str) -> str:
    return str(tool_name or "").strip()


def _failure_result(
    *,
    error: str,
    error_code: ToolErrorCode,
    execution_time: float | None = None,
) -> ToolResult:
    result_kwargs: dict[str, Any] = {
        "success": False,
        "error": error,
        "error_code": error_code.value,
    }
    if execution_time is not None:
        result_kwargs["execution_time"] = execution_time
    return ToolResult(**result_kwargs)


def _tool_not_found_result(tool_name: str) -> ToolResult:
    return _failure_result(
        error=f"Tool {tool_name} not found",
        error_code=ToolErrorCode.TOOL_NOT_FOUND,
    )


def _invalid_parameters_result(error_msg: str) -> ToolResult:
    return _failure_result(
        error=error_msg,
        error_code=ToolErrorCode.INVALID_PARAMETERS,
    )


def _timeout_result(deadline: Deadline, declared: float, effective: float, execution_time: float) -> ToolResult:
    return ToolResult(
        success=False,
        error=f"Tool timed out after {execution_time:.3f}s (limit {effective:.3f}s, source {deadline.source})",
        error_code=ToolErrorCode.TIMEOUT.value,
        execution_time=execution_time,
        metadata={
            "timeout_source": deadline.source,
            "declared_timeout_seconds": declared,
            "effective_timeout_seconds": effective,
        },
    )


def _execution_error_result(error: Exception, execution_time: float) -> ToolResult:
    return _failure_result(
        error=str(error),
        error_code=ToolErrorCode.EXECUTION_ERROR,
        execution_time=execution_time,
    )


def _schema_permission_result(
    schema: ToolSchema,
    tool_name: str,
    context: ToolExecutionContext,
) -> ToolResult | None:
    if schema.dangerous and "dangerous_tools" not in context.permissions:
        logger.warning("Tool %s requires dangerous_tools permission", tool_name)
        return _failure_result(
            error=f"Tool {tool_name} requires 'dangerous_tools' permission",
            error_code=ToolErrorCode.PERMISSION_DENIED,
        )

    if schema.requires_auth and "authenticated" not in context.permissions:
        logger.warning("Tool %s requires authentication", tool_name)
        return _failure_result(
            error=f"Tool {tool_name} requires authentication",
            error_code=ToolErrorCode.AUTH_REQUIRED,
        )

    if schema.allowed_roles:
        agent_role = context.env_vars.get("role", "guest")
        if agent_role not in schema.allowed_roles:
            logger.warning("Tool %s requires one of roles: %s", tool_name, schema.allowed_roles)
            return _failure_result(
                error=f"Tool {tool_name} requires one of roles: {schema.allowed_roles}",
                error_code=ToolErrorCode.ROLE_NOT_ALLOWED,
            )

    if schema.feature_flags:
        enabled = set(context.enabled_features)
        missing = [flag for flag in schema.feature_flags if flag not in enabled]
        if missing:
            logger.warning("Tool %s requires feature flags: %s", tool_name, missing)
            return _failure_result(
                error=f"Tool {tool_name} requires feature flags: {missing}",
                error_code=ToolErrorCode.PERMISSION_DENIED,
            )

    return None


class ToolRegistryExecutionMixin(ABC):
    """Execute registered tools and record execution statistics."""

    _tool_registration_tokens: dict[str, object]
    _tool_package_ids: dict[str, str | None]
    _tool_instances: dict[str, Tool]
    _stats: dict[str, ToolExecutionStats]
    _user_content_clear_condition: asyncio.Condition
    _user_content_clear_active: bool
    _active_tool_invocations: int
    _active_tool_invocation_lineages: dict[str, int]

    @abstractmethod
    def _bind_capability(
        self, tool: CapabilityTool, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> AbstractContextManager[CapabilityContext]: ...

    @abstractmethod
    def get_tool(self, tool_name: str) -> Tool | None: ...

    @abstractmethod
    def resolve_tool_name(self, tool_name: str) -> str: ...

    @abstractmethod
    def _is_tool_enabled(self, tool_name: str) -> bool: ...

    async def execute(
        self, tool_name: str, parameters: dict[str, Any], context: ToolExecutionContext
    ) -> ToolResult:
        """
        Execute a tool.

        Args:
            tool_name: Tool name.
            parameters: Tool parameters.
            context: Execution context.

        Returns:
            Execution result.

        Only ToolInvocationService should dispatch a registered business call.
        The service owns hooks, authorization, effect admission and the single
        tool_invocation span. The registry validates and executes the target.
        """
        lineage_id, lineage_token = await self._enter_user_content_invocation()
        try:
            requested_tool_name = _normalize_tool_name(tool_name)
            invocation = self._build_invocation(requested_tool_name)
            if invocation is None:
                return _tool_not_found_result(requested_tool_name)

            blocked = self._check_execution_policy(invocation, tool_name, context)
            if blocked:
                return blocked

            return await self._run_invocation(invocation, parameters, context, tool_name)
        finally:
            await self._leave_user_content_invocation(
                lineage_id=lineage_id,
                lineage_token=lineage_token,
            )

    async def _enter_user_content_invocation(
        self,
    ) -> tuple[str, contextvars.Token[tuple[int, str] | None] | None]:
        inherited = _tool_invocation_lineage.get()
        inherited_lineage = (
            inherited[1]
            if inherited is not None and inherited[0] == id(self)
            else None
        )
        async with self._user_content_clear_condition:
            if (
                inherited_lineage is None
                or inherited_lineage not in self._active_tool_invocation_lineages
            ):
                await self._user_content_clear_condition.wait_for(
                    lambda: not self._user_content_clear_active
                )
                lineage_id = uuid.uuid4().hex
                lineage_token = _tool_invocation_lineage.set((id(self), lineage_id))
            else:
                lineage_id = inherited_lineage
                lineage_token = None
            self._active_tool_invocations += 1
            self._active_tool_invocation_lineages[lineage_id] = (
                self._active_tool_invocation_lineages.get(lineage_id, 0) + 1
            )
        return lineage_id, lineage_token

    async def _leave_user_content_invocation(
        self,
        *,
        lineage_id: str,
        lineage_token: contextvars.Token[tuple[int, str] | None] | None,
    ) -> None:
        try:
            async with self._user_content_clear_condition:
                self._active_tool_invocations = max(
                    0,
                    self._active_tool_invocations - 1,
                )
                lineage_count = max(
                    0,
                    self._active_tool_invocation_lineages.get(lineage_id, 0) - 1,
                )
                if lineage_count == 0:
                    self._active_tool_invocation_lineages.pop(lineage_id, None)
                else:
                    self._active_tool_invocation_lineages[lineage_id] = lineage_count
                if self._active_tool_invocations == 0:
                    self._user_content_clear_condition.notify_all()
        finally:
            if lineage_token is not None:
                _tool_invocation_lineage.reset(lineage_token)

    @asynccontextmanager
    async def user_content_clear_boundary(self) -> AsyncIterator[None]:
        """Seal tool execution and clear every registered user-content cache."""
        async with self._user_content_clear_condition:
            await self._user_content_clear_condition.wait_for(
                lambda: not self._user_content_clear_active
            )
            self._user_content_clear_active = True
        try:
            async with self._user_content_clear_condition:
                await self._user_content_clear_condition.wait_for(
                    lambda: self._active_tool_invocations == 0
                )
            await self._clear_registered_user_content()
            yield
        finally:
            async with self._user_content_clear_condition:
                self._user_content_clear_active = False
                self._user_content_clear_condition.notify_all()

    async def _clear_registered_user_content(self) -> None:
        results = await asyncio.gather(
            *(tool.clear_user_content() for tool in self._tool_instances.values()),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if not failures:
            return
        first_failure = failures[0]
        if isinstance(first_failure, asyncio.CancelledError):
            raise first_failure
        raise RuntimeError(
            f"Failed to clear user content from {len(failures)} registered tool(s)"
        ) from first_failure

    def _build_invocation(self, requested_tool_name: str) -> _ToolInvocation | None:
        canonical_tool_name = self.resolve_tool_name(requested_tool_name)
        tool = self.get_tool(canonical_tool_name)
        if not tool:
            return None

        return _ToolInvocation(
            registration=self._tool_registration_tokens[canonical_tool_name],
            requested_name=requested_tool_name,
            canonical_name=canonical_tool_name,
            tool=tool,
            schema=execution_schema(tool),
            stats=self._stats[canonical_tool_name],
        )

    def _check_execution_policy(
        self,
        invocation: _ToolInvocation,
        display_tool_name: str,
        context: ToolExecutionContext,
    ) -> ToolResult | None:
        if not run_allows_tool(
            context.execution_preset, invocation.canonical_name, memory=context.allow_memory_lookup,
        ) or (
            context.execution_preset != "chat"
            and self._tool_package_ids.get(invocation.canonical_name) not in (None, "core-tools")
        ):
            return _failure_result(
                error="This tool is not allowed in this run", error_code=ToolErrorCode.POLICY_BLOCKED,
            )
        if not self._is_tool_enabled(invocation.canonical_name):
            logger.warning("Tool %s is disabled by configuration", invocation.canonical_name)
            return _failure_result(
                error=f"Tool {invocation.canonical_name} is disabled by configuration",
                error_code=ToolErrorCode.POLICY_BLOCKED,
            )

        return _schema_permission_result(invocation.schema, display_tool_name, context)

    async def _validate_invocation_parameters(
        self,
        invocation: _ToolInvocation,
        parameters: dict[str, Any],
    ) -> ToolResult | None:
        valid, error_msg = await invocation.tool.validate_parameters(parameters)
        if valid:
            return None
        return _invalid_parameters_result(error_msg or "Invalid tool parameters")

    def _check_approval(
        self, invocation: _ToolInvocation, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult | None:
        """Reject a stale source, destination, implementation or payload before dispatch."""
        name = invocation.canonical_name
        # The remote adapter consumes its own approval at the server boundary.
        if name.startswith("mcp__"):
            return None
        if not context.consume_confirmation(name, parameters, target=invocation.tool):
            return _failure_result(
                error="This operation requires approval of the exact target and arguments.",
                error_code=ToolErrorCode.POLICY_BLOCKED,
            )
        if name in EXTERNAL_SEND_NAMES and not has_delivery_identity(parameters, context.caller_session_id):
            return _invalid_parameters_result(
                "Delivery requires a session, channel_id, recipient and delivery_id for a receipt."
            )
        return None

    async def _run_invocation(
        self,
        invocation: _ToolInvocation,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
        display_tool_name: str,
    ) -> ToolResult:
        async def execute() -> ToolResult:
            invalid = await self._validate_invocation_parameters(invocation, parameters)
            if invalid is not None:
                return invalid
            name = invocation.canonical_name
            # Validation can suspend after approval. Check the live source
            # and audience again at the last boundary before any invocation.
            if context.before_dispatch is not None:
                try:
                    await context.before_dispatch()
                except (PermissionError, RuntimeError):
                    return _failure_result(
                        error="The source or audience could not be revalidated before dispatch.",
                        error_code=ToolErrorCode.POLICY_BLOCKED,
                    )
            if self._tool_registration_tokens.get(name) is not invocation.registration:
                return _failure_result(error="The registered tool changed.", error_code=ToolErrorCode.POLICY_BLOCKED)
            blocked = self._check_execution_policy(invocation, display_tool_name, context)
            if blocked is not None:
                return blocked
            scope_error = workspace_error(invocation.canonical_name, parameters, context.workspace)
            if scope_error:
                return _failure_result(error=scope_error.message, error_code=scope_error.code)

            if not context.consume_input(name, parameters):
                return _failure_result(
                    error="The evidence or proposed input changed before dispatch.",
                    error_code=ToolErrorCode.POLICY_BLOCKED,
                )
            if runs_project_code(name, parameters) and context.execution_preset != "chat":
                return _failure_result(
                    error="Project checks require an interactive conversation.", error_code=ToolErrorCode.POLICY_BLOCKED,
                )
            if binds_approval_to_tool(name, parameters):
                blocked = self._check_approval(invocation, parameters, context)
                if blocked is not None:
                    return blocked
            deadline.remaining()
            tool = invocation.tool
            binding: AbstractContextManager[PublicToolExecutionContext]
            if isinstance(tool, CapabilityTool):
                binding = self._bind_capability(tool, parameters, context)
            else:
                binding = nullcontext(context)
            with binding as projected:
                result = await tool.execute(parameters, projected)
                deadline.remaining()
                return await tool.after_execution(result, projected)

        start_time = time.monotonic()
        declared = invocation.schema.timeout
        deadline = Deadline.after(declared, source="tool")
        effective = max(0.0, min(declared, deadline.expires_at - start_time))
        try:
            result = await deadline.run(execute)
            invocation.stats.record_call(result.success, time.monotonic() - start_time)
            return result
        except asyncio.TimeoutError:
            execution_time = time.monotonic() - start_time
            invocation.stats.record_call(False, execution_time)
            return _timeout_result(deadline, declared, effective, execution_time)
        except Exception as e:
            execution_time = time.monotonic() - start_time
            invocation.stats.record_call(False, execution_time)
            if full_content_logging_enabled():
                logger.exception("Tool %s execution failed", display_tool_name)
            else:
                logger.warning(
                    "Tool %s execution failed | error_type=%s",
                    display_tool_name,
                    type(e).__name__,
                )
            return _execution_error_result(e, execution_time)

    async def execute_batch(
        self, commands: list[dict[str, Any]], context: ToolExecutionContext, parallel: bool = False
    ) -> list[ToolResult]:
        """
        Execute multiple tools in batch.

        Args:
            commands: Command list [{"tool": name, "parameters": {...}}, ...].
            context: Execution context.
            parallel: Whether to execute in parallel.

        Returns:
            List of results.
        """
        if parallel:
            tasks = [
                self.execute(cmd["tool"], cmd.get("parameters", {}), context) for cmd in commands
            ]
            return await asyncio.gather(*tasks, return_exceptions=True)  # type: ignore[return-value]

        else:
            results = []
            for cmd in commands:
                result = await self.execute(cmd["tool"], cmd.get("parameters", {}), context)
                results.append(result)

                if not result.success:
                    break

            return results


__all__ = ["ToolRegistryExecutionMixin"]
