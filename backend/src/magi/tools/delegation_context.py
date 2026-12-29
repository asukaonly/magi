"""Bind external coding to an approved recipient and one artifact lifecycle."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from copy import deepcopy
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from magi_plugin_sdk.capability_tools import CapabilityServices
from magi_plugin_sdk.storage_models.chat_artifacts import CodeAgentArtifactPathError
from magi_plugin_sdk.tools import Tool, ToolErrorCode, ToolResult

from magi.core.tool_capabilities import DelegationArtifactPort, DelegationEventPort
from magi.core.tool_context import ToolExecutionContext
from magi.identity import CANONICAL_LOCAL_USER
from magi.plugins.operation_authorization import build_host_invocation
from magi.plugins.providers import PluginProviderRegistry, SelectedProvider

from .builtin.delegate_to_external_coder_tool import LOCAL_ADAPTERS, DelegateToExternalCoderTool
from .code_agent.adapters.plugin import PluginExternalAgentAdapter
from .code_agent.contracts import AdapterName, DelegateRequest, DelegateResult, RunEvent
from .code_agent.probe import binary_paths_from_settings
from .code_agent.service import CodeAgentService, DelegationLifecycle
from .code_agent.settings import CodeAgentSettings, load_settings

if TYPE_CHECKING:
    from .invocation_context import InvocationScope

logger = logging.getLogger(__name__)


class DelegationRegistry(Protocol):
    def get_tool(self, tool_name: str) -> object | None: ...
    def registration_guard(self, tool: Tool) -> Callable[[], bool]: ...
    def providers_for(self, tool: Tool) -> PluginProviderRegistry | None: ...


def _selection(
    registry: DelegationRegistry, tool: DelegateToExternalCoderTool, adapter: str,
) -> SelectedProvider | None:
    providers = registry.providers_for(tool)
    return providers.select("external_agent", adapter) if providers is not None else None


def pin_recipient(
    registry: DelegationRegistry, name: str, arguments: dict[str, Any], host: ToolExecutionContext,
) -> None:
    """Bind a pending permission decision to a concrete implementation and connection."""
    tool = registry.get_tool(name)
    if type(tool) is not DelegateToExternalCoderTool:
        return
    active = registry.registration_guard(tool)
    adapter = arguments.get("adapter", "auto")
    local = adapter in ("auto", *LOCAL_ADAPTERS)
    target = _selection(registry, tool, adapter) if isinstance(adapter, str) and not local else None

    def current() -> bool:
        return active() and (local or (target is not None and target.current()))

    host.protect_input(name, arguments, current)


def resolve_adapter(
    requested: str, settings: CodeAgentSettings, binaries: dict[AdapterName, str | None],
) -> AdapterName:
    if requested != "auto":
        return requested
    if settings.default_adapter != "auto":
        return settings.default_adapter
    return next((name for name in LOCAL_ADAPTERS if binaries.get(name)), LOCAL_ADAPTERS[0])


def bind_external_agent(
    selected: SelectedProvider, request: DelegateRequest, *, trigger: str,
) -> PluginExternalAgentAdapter:
    identity = build_host_invocation(
        selected.connection, trigger=trigger, task_id=request.delegation_id, session_id=request.session_id,
    )
    return PluginExternalAgentAdapter(selected.implementation, identity, selected.current)


def bind_lifecycle(
    req: DelegateRequest, *, artifact_registry: DelegationArtifactPort,
    user_id: str | None = None, delegation_events: DelegationEventPort | None = None, cancellation: Any = None,
) -> DelegationLifecycle:
    """The service never selects a workspace, session or recipient for host writes."""
    async def register() -> None:
        await artifact_registry.register(
            session_id=req.session_id, turn_id=req.turn_id,
            delegation_id=req.delegation_id, workspace_path=req.workspace_root,
        )

    async def emit(event: RunEvent) -> None:
        if user_id and delegation_events:
            try:
                await delegation_events.broadcast_event(
                    user_id=user_id, session_id=req.session_id, turn_id=req.turn_id,
                    delegation_id=req.delegation_id, event=event,
                )
            except Exception as exc:
                logger.warning("Delegation event delivery failed error_type=%s", type(exc).__name__)

    async def update(state: str, summary: dict[str, Any]) -> None:
        if user_id and delegation_events:
            try:
                await delegation_events.broadcast_state(
                    user_id=user_id, session_id=req.session_id, turn_id=req.turn_id,
                    delegation_id=req.delegation_id, state=state, summary=summary,
                )
            except Exception as exc:
                logger.warning("Delegation state delivery failed error_type=%s", type(exc).__name__)

    async def wait_cancelled() -> str:
        await cancellation.wait()
        return str(getattr(cancellation, "reason", None) or "runtime_cancelled")

    return DelegationLifecycle(register, emit, update, wait_cancelled if cancellation is not None else None)


def _invalid(error: str) -> ToolResult:
    return ToolResult(success=False, error=error, error_code=ToolErrorCode.INVALID_PARAMETERS.value)


def _delivery(request: DelegateRequest, result: DelegateResult) -> ToolResult:
    data = result.model_dump()
    if result.artifact_registered:
        data["assistant_payload"] = {
            "code_agent_delegations": [{
                "delegation_id": result.delegation_id, "turn_id": request.turn_id,
                "workspace_path": request.workspace_root,
            }],
        }
    return ToolResult(
        success=result.success, data=data, error=result.error,
        error_code=None if result.success else ToolErrorCode.EXECUTION_ERROR.value,
    )


def delegation_service(
    scope: InvocationScope, registry: DelegationRegistry, tool: DelegateToExternalCoderTool,
    host: ToolExecutionContext, parameters: dict[str, Any],
) -> CapabilityServices:
    active = registry.registration_guard(tool)
    payload = deepcopy(parameters)
    adapter = payload.get("adapter", "auto")
    local = adapter in ("auto", *LOCAL_ADAPTERS)
    selected = None if local else _selection(registry, tool, adapter)
    session = host.caller_session_id
    owner = host.caller_user_id
    workspace = host.workspace
    turn = host.env_vars.get("turn_id", "").strip()
    capabilities = host.capabilities
    trigger = host.invocation.trigger if host.invocation else host.call_trigger

    async def delegate() -> ToolResult:
        if not session:
            return _invalid("Code delegation requires an active session")
        if not workspace:
            return _invalid("Code delegation requires a workspace")
        if capabilities is None or capabilities.delegation_artifacts is None:
            return _invalid("Code delegation artifact registry is unavailable")
        if not local and owner != CANONICAL_LOCAL_USER:
            return _invalid("External agent delegation requires the local owner")
        if not local and (selected is None or not selected.current()):
            return _invalid("The selected adapter is unavailable")
        try:
            settings = await asyncio.to_thread(load_settings, workspace_root=workspace)
        except (OSError, ValueError):
            return _invalid("Invalid code tool settings")
        if not settings.enabled:
            return _invalid("External code tools are disabled in settings")
        binaries = await asyncio.to_thread(binary_paths_from_settings, settings) if local else {}
        try:
            request = DelegateRequest(
                delegation_id=uuid.uuid4().hex, session_id=session, turn_id=turn,
                adapter=resolve_adapter(adapter, settings, binaries), prompt=payload["prompt"].strip(),
                files_hint=payload.get("files_hint", []),
                workspace_root=await asyncio.to_thread(lambda: str(Path(workspace).expanduser().absolute())),
                settings=settings, timeout_s=payload.get("timeout_s", settings.constraints.default_timeout_s),
                requested_model=payload.get("model"),
            )
        except ValueError as exc:
            return _invalid(str(exc))
        external = bind_external_agent(selected, request, trigger=trigger) if selected else None
        service = CodeAgentService(binary_paths=binaries, external_adapter=external)
        lifecycle = bind_lifecycle(
            request, artifact_registry=capabilities.delegation_artifacts,
            user_id=owner, delegation_events=capabilities.delegation_events, cancellation=host.cancellation,
        )
        if host.before_dispatch is not None:
            await host.before_dispatch()
        if not active():
            return _invalid("The coding tool registration changed")
        try:
            result = await service.delegate(request, dry_run=payload.get("dry_run", False), lifecycle=lifecycle)
        except CodeAgentArtifactPathError as exc:
            return _invalid(str(exc))
        return _delivery(request, result)

    return CapabilityServices(delegate=scope.once(delegate))
