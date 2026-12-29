"""Connection-bound operations executed by the canonical tool invocation service.

This module adapts contribution contracts to the existing tool registry. The
tool invocation service remains the sole owner of durable effect admission,
tracing and replay governance; operations do not maintain a second ledger.
"""

from __future__ import annotations

import asyncio
import time
import inspect
import json
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Protocol

from jsonschema import Draft202012Validator, ValidationError
from magi.core.json_schema import compile_local_schema, validate_json
from magi_plugin_sdk.runtime import (
    InvocationIdentity,
    InvocationTrigger,
    OperationResult,
    OperationSpec,
    PluginConnection,
    ResourceRef,
)
from magi_plugin_sdk.tools import Tool, ToolResult, ToolSchema
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext
from magi_plugin_sdk.capabilities import HOST_METHODS, HostMethod

from .operation_progress import publish_operation_progress
from ..core.async_cleanup import finish_cleanup
from .host_services import HostServiceAuthorizer
from ..core.tool_context import ToolExecutionContext
from ..events.domain_payloads import TaskContext


class OperationTools(Protocol):
    """Host registry functions required for installing and revoking operations."""

    def register(
        self, tool_class: type[Tool], *, owner_id: object, plugin_id: str, tool_instance: Tool,
    ) -> Callable[[], None]: ...

    def get_tool(self, tool_name: str) -> Tool | None: ...


OperationInvoker = Callable[[str, dict[str, Any], InvocationIdentity, ToolExecutionContext], Awaitable[ToolResult]]
OperationHandler = Callable[[dict[str, Any], ToolExecutionContext], Awaitable[OperationResult]]


def _failure(code: str, message: str, *, uncertain: bool = False) -> OperationResult:
    return OperationResult(
        status="uncertain" if uncertain else "failed", error_code=code, message=message
    )


def _refusal(result: OperationResult) -> ToolResult:
    """Only a host rejection before the handler starts proves no effect."""
    refusal = ToolResult.from_operation(result)
    refusal.metadata["effect_state"] = "none"
    return refusal


@dataclass(frozen=True, eq=False)
class _OperationBinding:
    plugin_id: str
    connection_id: str
    spec: OperationSpec
    handler: OperationHandler
    registered_name: str
    input_validator: Draft202012Validator
    output_validator: Draft202012Validator
    source_tool: Tool | None = None
    allow_disabled: bool = False


class PluginOperationRegistry:
    """Register operations once for model, settings, scheduler and ingress callers."""

    def __init__(
        self,
        tool_registry: OperationTools,
        *,
        get_connection: Callable[[str], PluginConnection | None],
        invoke_tool: OperationInvoker | None = None,
        authorize: Callable[..., Any] | None = None,
        publish_progress: (
            Callable[[InvocationIdentity, dict[str, Any]], Awaitable[None]] | None
        ) = None,
        validate_resource: Callable[[InvocationIdentity, ResourceRef], Any] | None = None,
        resolve_acceptance: Callable[[ToolExecutionContext], Awaitable[int | None]] | None = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        self._tools = tool_registry
        self._invoke_tool = invoke_tool
        self._get_connection = get_connection
        self._authorize = authorize
        self._publish_progress = publish_progress or publish_operation_progress
        self._validate_resource = validate_resource
        self._resolve_acceptance = resolve_acceptance
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._entries: dict[tuple[str, str], _OperationBinding] = {}

    def register(
        self,
        *,
        plugin_id: str,
        connection_id: str,
        spec: OperationSpec,
        handler: OperationHandler,
        registered_name: str | None = None,
        source_tool: Tool | None = None,
        allow_disabled: bool = False,
    ) -> Callable[[], None]:
        """Bind a handler and return a disposer tied to this exact registration."""
        spec = OperationSpec.model_validate(spec.model_dump(mode="json"))
        key = (connection_id, spec.operation_id)
        if key in self._entries:
            raise ValueError(
                f"Operation is already registered: {connection_id}:{spec.operation_id}"
            )
        if spec.input_schema.get("type") != "object":
            raise ValueError("Operation input schema must describe an object")
        if allow_disabled and spec.triggers != ["user"]:
            raise ValueError("Setup operations require the host user trigger")
        binding = _OperationBinding(
            plugin_id,
            connection_id,
            spec,
            handler,
            registered_name or f"{connection_id}:{spec.operation_id}",
            compile_local_schema(spec.input_schema),
            compile_local_schema(spec.output_schema),
            source_tool,
            allow_disabled,
        )
        dispose_tool = self._tools.register(
            BoundOperationTool, owner_id=connection_id, plugin_id=plugin_id,
            tool_instance=BoundOperationTool(self, binding),
        )
        self._entries[key] = binding

        def dispose() -> None:
            dispose_tool()
            if self._entries.get(key) is binding:
                del self._entries[key]

        return dispose

    def register_tool(
        self,
        *,
        plugin_id: str,
        connection_id: str,
        tool_class: type[Tool],
        tool_instance: Tool | None = None,
        registered_name: str | None = None,
    ) -> Callable[[], None]:
        """Project the SDK tool authoring surface onto an operation."""
        tool = tool_instance if tool_instance is not None else tool_class()
        schema = tool.get_schema()
        if "read_only_actions" in schema.metadata:
            raise ValueError("Plugin reads and writes must be registered as distinct operations")
        if schema.effect_class == "unknown" or schema.effect_replay_policy == "unknown":
            raise ValueError(f"Plugin tool {schema.name} must declare its effect and replay policy")
        spec = OperationSpec(
            operation_id=schema.name,
            description=schema.description,
            input_schema=schema.json_input_schema(),
            output_schema=schema.output_schema,
            triggers=["user", "model", "schedule", "ingress", "system"],
            effect=schema.effect_class,
            replay=schema.effect_replay_policy,
            timeout_seconds=schema.timeout,
            idempotency_key_parameter=schema.effect_idempotency_key_parameter,
        )

        async def handler(
            parameters: dict[str, Any], context: ToolExecutionContext
        ) -> OperationResult:
            result = await tool.after_execution(await tool.execute(parameters, context), context)
            status = result.operation_status or ("succeeded" if result.success else "failed")
            if (
                status == "failed"
                and spec.effect != "read_only"
                and result.metadata.get("effect_state") != "none"
            ):
                status = "uncertain"
            return OperationResult(
                status=status,
                value=result.data,
                model_text=result.model_text,
                resources=result.resources,
                error_code=result.error_code,
                message=result.error,
            )

        return self.register(
            plugin_id=plugin_id,
            connection_id=connection_id,
            spec=spec,
            handler=handler,
            registered_name=registered_name,
            source_tool=tool,
        )

    async def invoke(
        self,
        connection_id: str,
        operation_id: str,
        parameters: dict[str, Any],
        *,
        identity: InvocationIdentity,
        context: ToolExecutionContext | None = None,
    ) -> OperationResult:
        """Invoke through the same host authorization, effect and trace boundary."""
        binding = self._entries.get((connection_id, operation_id))
        if binding is None:
            return _failure("OPERATION_NOT_FOUND", "Operation is not registered")
        if not self._installed(binding):
            return _failure("OPERATION_REVOKED", "Operation registration was revoked")
        execution = context or ToolExecutionContext(agent_id=identity.principal_id)
        execution = execution.model_copy(
            update={
                "invocation": identity,
                "connection": None,
                "env_vars": {
                    **(execution.env_vars or {}),
                    "trace_tool_call_id": identity.invocation_id,
                },
            }
        )
        if self._invoke_tool is None:
            return _failure("OPERATION_RUNTIME_UNAVAILABLE", "Operation execution is not bound")
        try:
            result = await self._invoke_tool(
                binding.registered_name, parameters, identity, execution,
            )
        except asyncio.CancelledError:
            return OperationResult(
                status=("cancelled" if binding.spec.effect == "read_only" else "uncertain"),
                error_code="CANCELLED",
                message="Operation was cancelled",
            )
        return OperationResult(
            status=result.operation_status or ("succeeded" if result.success else "failed"),
            value=result.data,
            model_text=result.model_text,
            resources=result.resources,
            error_code=result.error_code,
            message=result.error,
        )

    def _installed(self, binding: _OperationBinding) -> bool:
        tool = self._tools.get_tool(binding.registered_name)
        return (
            self._entries.get((binding.connection_id, binding.spec.operation_id)) is binding
            and isinstance(tool, BoundOperationTool) and tool.binding is binding
        )

    def _current(self, binding: _OperationBinding, connection: PluginConnection) -> bool:
        return (
            connection.plugin_id == binding.plugin_id
            and connection.connection_id == binding.connection_id
            and (connection.enabled or binding.allow_disabled)
            and self._installed(binding)
            and self._get_connection(binding.connection_id) == connection
        )

    async def check_access(
        self, binding: _OperationBinding, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> OperationResult | None:
        """Recheck the original principal, registration, connection revision and live grants."""
        identity, connection = context.invocation, context.connection
        if (
            identity is None or connection is None
            or identity.plugin_id != binding.plugin_id or identity.connection_id != binding.connection_id
        ):
            return _failure("INVOCATION_IDENTITY_INVALID", "Invocation does not own this operation")
        if identity.trigger not in binding.spec.triggers:
            return _failure("TRIGGER_NOT_ALLOWED", "Operation does not allow this trigger")
        if await context.is_cancelled():
            return OperationResult(status="cancelled", error_code="CANCELLED")
        if not self._current(binding, connection):
            return _failure("OPERATION_REVOKED", "Operation or connection was replaced")
        authorize = self._authorize if connection.enabled else getattr(self._authorize, "authorize_setup", None)
        if not callable(authorize):
            return _failure("PERMISSION_DENIED", "Operation requires host authorization")
        decision = authorize(identity, connection, binding.spec, deepcopy(parameters))
        if inspect.isawaitable(decision):
            decision = await decision
            if not self._current(binding, connection):
                return _failure("OPERATION_REVOKED", "Operation or connection was replaced")
        if decision is not True:
            return _failure("PERMISSION_DENIED", "Operation is not authorized")
        return self._check_freshness(binding, identity)

    async def admit(
        self, binding: _OperationBinding, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult | None:
        """Validate final arguments and resolve the original acceptance time before the ledger."""
        try:
            validate_json(binding.input_validator, parameters)
        except (ValidationError, ValueError, TypeError):
            return _refusal(_failure("INVALID_PARAMETERS", "Operation input does not match its JSON schema"))
        identity = context.invocation
        if identity is not None and binding.spec.max_request_age_seconds is not None and self._resolve_acceptance:
            accepted = await self._resolve_acceptance(context)
            context.invocation = identity.model_copy(update={"accepted_at_ms": accepted})
        rejection = await self.check_access(binding, parameters, context)
        return _refusal(rejection) if rejection is not None else None

    def _check_freshness(self, binding: _OperationBinding, identity: InvocationIdentity) -> OperationResult | None:
        max_age = binding.spec.max_request_age_seconds
        if max_age is None:
            return None
        accepted = identity.accepted_at_ms
        now = self._clock_ms()
        if accepted is None or accepted > now:
            return _failure(
                "COMMAND_ORIGIN_UNAVAILABLE", "Operation requires a trusted request acceptance time")
        if now - accepted >= max_age * 1000:
            return _failure(
                "COMMAND_EXPIRED", "The request is too old to execute this operation")
        return None

    async def execute(
        self,
        binding: _OperationBinding,
        parameters: dict[str, Any],
        context: ToolExecutionContext,
    ) -> ToolResult:
        """Execute a validated handler and preserve output uncertainty."""
        if context.invocation is None or context.connection is None:
            return _refusal(_failure("INVOCATION_REQUIRED", "Operation requires a host invocation"))
        active = True
        entered = False
        identity = context.invocation.model_copy(deep=True)
        connection = context.connection.model_copy(deep=True)
        turn_id = context.env_vars.get("turn_id")

        def original_invocation() -> bool:
            return (
                active and context.invocation == identity and context.connection == connection
                and context.env_vars.get("turn_id") == turn_id and self._current(binding, connection)
            )

        def authorize_host_service(method: HostMethod) -> bool:
            return (
                binding.source_tool is not None
                and original_invocation()
                and isinstance(self._authorize, HostServiceAuthorizer)
                and self._authorize.authorize_host_service(
                    identity, connection, binding.spec, parameters, method,
                ) is True
            )

        async def progress(payload: dict[str, Any]) -> None:
            if await context.is_cancelled() or not original_invocation():
                raise PermissionError("Operation progress publisher is no longer active")
            json.dumps(payload, allow_nan=False)
            if len(json.dumps(payload)) > 65536:
                raise ValueError("Operation progress exceeds the size limit")
            if self._publish_progress is not None:
                await self._publish_progress(identity, payload)

        context = context.model_copy(update={
            "progress": progress,
            "host_service_grants": frozenset(method for method in HOST_METHODS if authorize_host_service(method)),
            "host_service_authorize": authorize_host_service,
        })

        async def dispatch() -> OperationResult:
            nonlocal entered
            rejection = await self.check_access(binding, parameters, context)
            if rejection is not None:
                return rejection
            if not original_invocation():
                return _failure("OPERATION_REVOKED", "The invocation identity changed before dispatch")
            entered = True
            return await binding.handler(deepcopy(parameters), context)

        async def invoke_handler() -> OperationResult:
            task = asyncio.create_task(dispatch())

            watcher = (
                asyncio.create_task(context.cancellation.wait())
                if context.cancellation is not None
                else None
            )
            try:
                if watcher is not None:
                    done, _ = await asyncio.wait(
                        {task, watcher}, return_when=asyncio.FIRST_COMPLETED
                    )
                    if watcher in done:
                        raise asyncio.CancelledError
                return await asyncio.shield(task)
            finally:
                tasks = [task] + ([watcher] if watcher is not None else [])
                for pending in tasks:
                    if not pending.done():
                        pending.cancel()
                await finish_cleanup(asyncio.gather(*tasks, return_exceptions=True))

        handler_task = asyncio.create_task(invoke_handler())
        try:
            result = await asyncio.wait_for(
                asyncio.shield(handler_task), binding.spec.timeout_seconds
            )
            if not entered:
                return _refusal(result)
            result = OperationResult.model_validate(result)
            if result.status == "succeeded":
                validate_json(binding.output_validator, result.value)
            for resource in result.resources:
                if (
                    resource.connection_id != binding.connection_id
                    or self._validate_resource is None
                ):
                    raise ValueError("Operation returned an unauthorized resource")
                valid = self._validate_resource(identity, resource)
                valid = await valid if inspect.isawaitable(valid) else valid
                if valid is not True:
                    raise ValueError("Operation resource is unavailable")
            if result.status in {"failed", "cancelled"} and binding.spec.effect != "read_only":
                result = result.model_copy(update={"status": "uncertain"})
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            result = _failure(
                "TIMEOUT",
                "Operation timed out",
                uncertain=entered and binding.spec.effect != "read_only",
            )
        except (ValidationError, ValueError, TypeError):
            result = _failure(
                "INVALID_OPERATION_OUTPUT",
                "Operation output does not match its contract",
                uncertain=entered and binding.spec.effect != "read_only",
            )
        except Exception:
            result = _failure(
                "OPERATION_EXECUTION_ERROR",
                "Operation execution failed",
                uncertain=entered and binding.spec.effect != "read_only",
            )
        finally:
            active = False
            if not handler_task.done():
                handler_task.cancel()
            await finish_cleanup(asyncio.gather(handler_task, return_exceptions=True))
        return ToolResult.from_operation(result) if entered else _refusal(result)


class BoundOperationTool(Tool):
    """Carry the installed operation and its exact connection through one invocation."""

    def __init__(self, registry: PluginOperationRegistry, binding: _OperationBinding) -> None:
        self._operation_registry = registry
        self.binding = binding
        super().__init__()

    def _init_schema(self) -> None:
        binding = self.binding
        spec = binding.spec
        source = binding.source_tool
        self.schema = (
            source.get_schema().model_copy(deep=True)
            if source
            else ToolSchema(
                name=binding.registered_name,
                description=spec.description,
                category="plugin_operation",
            )
        )
        self.schema.name = binding.registered_name
        self.schema.input_schema = spec.input_schema
        self.schema.output_schema = spec.output_schema
        self.schema.timeout = spec.timeout_seconds + 1
        self.schema.effect_class = spec.effect
        self.schema.effect_replay_policy = spec.replay
        self.schema.effect_idempotency_key_parameter = spec.idempotency_key_parameter
        self.schema.metadata = {
            **self.schema.metadata,
            "invocation_triggers": list(spec.triggers),
        }

    def prepare_invocation(
        self, execution: ToolExecutionContext, task: TaskContext, trigger: InvocationTrigger,
    ) -> ToolExecutionContext | ToolResult:
        """Pin host identity and connection before any hook or permission suspension."""
        from .operation_authorization import build_host_invocation

        connection = self._operation_registry._get_connection(self.binding.connection_id)
        if (
            connection is None or connection.plugin_id != self.binding.plugin_id
            or connection.connection_id != self.binding.connection_id
            or (not connection.enabled and not self.binding.allow_disabled)
        ):
            return ToolResult.from_operation(_failure(
                "CONNECTION_DISABLED", "Operation connection is unavailable",
            ))
        identity = execution.invocation or build_host_invocation(
            connection, trigger=trigger, task_id=task.task_id, session_id=task.session_id,
        )
        if (
            identity.plugin_id != self.binding.plugin_id or identity.connection_id != self.binding.connection_id
            or (task.user_id and identity.principal_id != task.user_id)
            or identity.trigger != trigger or identity.session_id != task.session_id or identity.task_id != task.task_id
        ):
            return ToolResult.from_operation(_failure(
                "INVOCATION_IDENTITY_INVALID", "Invocation does not match the caller and operation",
            ))
        if identity.trigger not in self.binding.spec.triggers:
            return ToolResult.from_operation(_failure(
                "TRIGGER_NOT_ALLOWED", "Operation does not allow this trigger",
            ))
        return execution.model_copy(update={
            "invocation": identity,
            "connection": connection.model_copy(deep=True),
            "env_vars": {
                **execution.env_vars,
                "user_id": identity.principal_id,
                "session_id": task.session_id or "",
                "turn_id": task.turn_id or "",
            },
        })

    async def admit_operation(
        self, parameters: dict[str, Any], execution: ToolExecutionContext,
    ) -> ToolResult | None:
        return await self._operation_registry.admit(self.binding, parameters, execution)

    async def validate_source(
        self, parameters: dict[str, Any], context: ToolExecutionContext,
    ) -> ToolResult | None:
        """Admit any call to a contributed validator under the original identity."""
        from .process_proxies import ProcessTool

        source = self.binding.source_tool
        if source is None:
            return None
        rejection = await self._operation_registry.check_access(self.binding, parameters, context)
        if rejection is not None:
            return _refusal(rejection)
        if isinstance(source, ProcessTool):
            valid, reason = await source.validate_invocation(parameters, context)
        else:
            valid, reason = await source.validate_parameters(parameters)
        if not valid:
            return _refusal(_failure("INVALID_PARAMETERS", reason or "Invalid tool parameters"))
        return None

    async def execute(
        self, parameters: dict[str, Any], context: PublicToolExecutionContext,
    ) -> ToolResult:
        if not isinstance(context, ToolExecutionContext):
            return _refusal(
                _failure(
                    "INVOCATION_REQUIRED",
                    "Operation requires the host invocation service",
                )
            )
        return await self._operation_registry.execute(self.binding, parameters, context)

    async def clear_user_content(self) -> None:
        source = self.binding.source_tool
        if source:
            await source.clear_user_content()


__all__ = ["BoundOperationTool", "PluginOperationRegistry", "OperationHandler"]
