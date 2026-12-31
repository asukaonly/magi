"""Tool execution helpers for ToolRegistry."""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
import uuid
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, asynccontextmanager, nullcontext
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityTool, unavailable
from magi_plugin_sdk.deadline import Deadline
from magi_plugin_sdk.tools import ToolErrorCode, ToolResult, ToolSchema
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext

from magi.core.tool_context import ToolExecutionContext
from magi.core.tool_scope import EXTERNAL_SEND_NAMES, binds_approval_to_tool, has_delivery_identity, run_allows_tool, runs_project_code
from ..utils.diagnostic_logging import full_content_logging_enabled
from ..utils.workspace_access import workspace_error
from .catalog_context import execution_schema
from .effect_ledger import ToolEffectLedger
from .registry_index import ToolRegistration

logger = logging.getLogger(__name__)

_tool_invocation_lineage: contextvars.ContextVar[tuple[int, str] | None] = (
    contextvars.ContextVar("tool_invocation_lineage", default=None)
)


@dataclass(frozen=True, slots=True)
class ToolDispatch:
    """The exact implementation and, for writes, the ledger admitting it."""

    registration: ToolRegistration
    ledger: ToolEffectLedger | None
    on_invoke: Callable[[], None] | None = field(default=None, compare=False, repr=False)

    @property
    def name(self) -> str:
        return self.registration.name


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


def _stale_dispatch_result() -> ToolResult:
    return _failure_result(
        error="The registered tool or admitting ledger changed.", error_code=ToolErrorCode.POLICY_BLOCKED,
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

    _registrations: dict[str, ToolRegistration]
    _user_content_clear_condition: asyncio.Condition
    _user_content_clear_active: bool
    _active_tool_invocations: int
    _active_tool_invocation_lineages: dict[str, int]

    @abstractmethod
    def _bind_capability(
        self, tool: CapabilityTool, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> AbstractContextManager[CapabilityContext | None]: ...

    @property
    @abstractmethod
    def effect_ledger(self) -> ToolEffectLedger | None: ...

    @abstractmethod
    def _is_tool_enabled(self, tool_name: str) -> bool: ...

    def _current(self, dispatch: ToolDispatch) -> bool:
        return (
            self._registrations.get(dispatch.name) is dispatch.registration
            and (dispatch.ledger is None or dispatch.ledger is self.effect_ledger)
        )

    async def execute(
        self, dispatch: ToolDispatch, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult:
        """Validate and execute only the target admitted by ToolInvocationService."""
        lineage_id, lineage_token = await self._enter_user_content_invocation()
        try:
            if not self._current(dispatch):
                return _stale_dispatch_result()
            schema = execution_schema(dispatch.registration.tool)
            blocked = self._check_execution_policy(dispatch, schema, context)
            if blocked:
                return blocked
            return await self._run_invocation(dispatch, parameters, context, schema)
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
            *(entry.tool.clear_user_content() for entry in tuple(self._registrations.values())),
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

    def _check_execution_policy(
        self,
        dispatch: ToolDispatch,
        schema: ToolSchema,
        context: ToolExecutionContext,
    ) -> ToolResult | None:
        if not run_allows_tool(
            context.execution_preset, dispatch.name, memory=context.allow_memory_lookup,
        ) or (
            context.execution_preset != "chat"
            and dispatch.registration.package_id not in (None, "core-tools")
        ):
            return _failure_result(
                error="This tool is not allowed in this run", error_code=ToolErrorCode.POLICY_BLOCKED,
            )
        if not self._is_tool_enabled(dispatch.name):
            logger.warning("Tool %s is disabled by configuration", dispatch.name)
            return _failure_result(
                error=f"Tool {dispatch.name} is disabled by configuration",
                error_code=ToolErrorCode.POLICY_BLOCKED,
            )

        return _schema_permission_result(schema, dispatch.name, context)

    async def _validate_invocation_parameters(
        self,
        dispatch: ToolDispatch,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult | None:
        from magi.plugins.operations import BoundOperationTool

        candidate = deepcopy(parameters)
        tool = dispatch.registration.tool
        if isinstance(tool, BoundOperationTool):
            if context.before_dispatch is not None:
                try:
                    await context.before_dispatch()
                except (PermissionError, RuntimeError):
                    return _failure_result(
                        error="The original source is unavailable.", error_code=ToolErrorCode.POLICY_BLOCKED,
                    )
            if not self._current(dispatch):
                return _stale_dispatch_result()
            rejection = await tool.validate_source(candidate, context)
            if rejection is not None:
                return rejection
        else:
            valid, error_msg = await tool.validate_parameters(candidate)
            if not valid:
                return _invalid_parameters_result(error_msg or "Invalid tool parameters")
        if candidate != parameters:
            return _invalid_parameters_result("Validation must not change authorized arguments")
        return None

    def _check_approval(
        self, dispatch: ToolDispatch, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult | None:
        """Reject a stale source, destination, implementation or payload before dispatch."""
        name = dispatch.name
        # The remote adapter consumes its own approval at the server boundary.
        if name.startswith("mcp__"):
            return None
        if not context.consume_confirmation(name, parameters, target=dispatch.registration.tool):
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
        dispatch: ToolDispatch,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
        schema: ToolSchema,
    ) -> ToolResult:
        async def execute() -> ToolResult:
            invalid = await self._validate_invocation_parameters(dispatch, parameters, context)
            if invalid is not None:
                return invalid
            name = dispatch.name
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
            if not self._current(dispatch):
                return _stale_dispatch_result()
            blocked = self._check_execution_policy(dispatch, schema, context)
            if blocked is not None:
                return blocked
            scope_error = workspace_error(dispatch.name, parameters, context.workspace)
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
                blocked = self._check_approval(dispatch, parameters, context)
                if blocked is not None:
                    return blocked
            deadline.remaining()
            tool = dispatch.registration.tool
            binding: AbstractContextManager[PublicToolExecutionContext | None]
            if isinstance(tool, CapabilityTool):
                binding = self._bind_capability(tool, parameters, context)
            else:
                binding = nullcontext(context)
            with binding as projected:
                if projected is None:
                    return unavailable()
                if dispatch.on_invoke is not None:
                    dispatch.on_invoke()
                result = await tool.execute(parameters, projected)
                deadline.remaining()
                return await tool.after_execution(result, projected)

        start_time = time.monotonic()
        declared = schema.timeout
        deadline = Deadline.after(declared, source="tool")
        effective = max(0.0, min(declared, deadline.expires_at - start_time))
        try:
            result = await deadline.run(execute)
            dispatch.registration.stats.record_call(result.success, time.monotonic() - start_time)
            return result
        except asyncio.TimeoutError:
            execution_time = time.monotonic() - start_time
            dispatch.registration.stats.record_call(False, execution_time)
            return _timeout_result(deadline, declared, effective, execution_time)
        except Exception as e:
            execution_time = time.monotonic() - start_time
            dispatch.registration.stats.record_call(False, execution_time)
            if full_content_logging_enabled():
                logger.exception("Tool %s execution failed", dispatch.name)
            else:
                logger.warning(
                    "Tool %s execution failed | error_type=%s",
                    dispatch.name,
                    type(e).__name__,
                )
            return _execution_error_result(e, execution_time)


__all__ = ["ToolDispatch", "ToolRegistryExecutionMixin"]
