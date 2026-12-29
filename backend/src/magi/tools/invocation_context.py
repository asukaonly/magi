"""Project host authority into a single, revocable SDK invocation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, TypeVar

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices, CapabilityTool

from magi.core.tool_context import ToolExecutionContext
from .attachment_context import prepare_service, sticker_service
from .attachment_read import read_service
from .builtin._platform import native_shell_tool_name
from .builtin._shell_jobs import job_owner
from .builtin.ask_user_question_tool import AskUserQuestionTool
from .builtin.bash_tool import BashTool
from .builtin.capabilities_tool import CapabilitiesTool
from .builtin.chat_stickers_tool import ChatStickersTool
from .builtin.current_time_tool import CurrentTimeTool
from .builtin.delegate_to_external_coder_tool import DelegateToExternalCoderTool
from .builtin.detach_to_background_tool import DetachToBackgroundTool
from .builtin.environment_query_tool import EnvironmentQueryTool
from .builtin.find_relevant_tools_tool import FindRelevantToolsTool
from .builtin.image_generation_tool import ImageGenerationTool
from .builtin.memory_query_tool import MemoryQueryTool
from .builtin.powershell_tool import PowerShellTool
from .builtin.prepare_chat_attachments_tool import PrepareChatAttachmentsTool
from .builtin.read_chat_attachment_tool import ReadChatAttachmentTool
from .builtin.schedule_tool import ScheduleTool
from .builtin.shell_job_tool import ShellJobTool
from .builtin.system_settings_tool import SystemSettingsTool
from .builtin.task_query_tool import TaskQueryTool
from .builtin.trace_query_tool import TraceQueryTool
from .delegation_context import delegation_service
from .discovery_service import DiscoveryService, list_capabilities
from .environment_context import environment_context
from .image_context import image_service
from .information_context import information_service
from .interaction_context import detach_service, question_service
from .memory_context import memory_service
from .providers.catalog import INFORMATION_TOOLS
from .query_context import task_service, trace_service
from .schedule_context import schedule_service
from .settings_context import settings_service
from .shell_context import shell_context
from .workspace_context import WORKSPACE_TOOLS, workspace_context

if TYPE_CHECKING:
    from .registry import ToolRegistry

_T = TypeVar("_T")


class InvocationScope:
    """Bind single-use operations, releasing captured state even on cancellation."""

    def __init__(self) -> None:
        self._revokers: list[Callable[[], None]] = []

    def observe(self, read: Callable[[], Awaitable[_T]]) -> Callable[[], Awaitable[_T]]:
        """Allow read-only polling while the invocation is active."""
        reader = [read]
        self._revokers.append(reader.clear)

        async def invoke() -> _T:
            if not reader:
                raise PermissionError("Capability invocation expired")
            return await reader[0]()

        return invoke

    def once(self, operation: Callable[[], Awaitable[_T]]) -> Callable[[], Awaitable[_T]]:
        pending = [operation]
        self._revokers.append(pending.clear)

        async def invoke() -> _T:
            if not pending:
                raise PermissionError("Capability invocation expired")
            return await pending.pop()()

        return invoke

    def close(self) -> None:
        for revoke in self._revokers:
            revoke()
        self._revokers.clear()


@dataclass(frozen=True, slots=True)
class _Invocation:
    scope: InvocationScope
    registry: ToolRegistry
    tool: CapabilityTool
    host: ToolExecutionContext
    parameters: dict[str, Any]

    def project(self, services: CapabilityServices) -> CapabilityContext:
        return CapabilityContext(agent_id=self.host.agent_id, services=services)


_Projection = Callable[[_Invocation], CapabilityContext]
_Service = Callable[[InvocationScope, ToolExecutionContext, dict[str, Any]], CapabilityServices]


def _port(service: _Service) -> _Projection:
    def bind(call: _Invocation) -> CapabilityContext:
        return call.project(service(call.scope, call.host, call.parameters))

    return bind


def _workspace(call: _Invocation) -> CapabilityContext:
    return workspace_context(call.scope, call.tool, call.parameters, call.host)


def _shell(call: _Invocation) -> CapabilityContext:
    return shell_context(call.tool, call.parameters, call.host)


def _jobs(call: _Invocation) -> CapabilityContext:
    shell = call.registry.get_tool(native_shell_tool_name())
    if type(shell) is not BashTool and type(shell) is not PowerShellTool:
        return call.project(CapabilityServices())
    owner = job_owner(
        agent_id=call.host.agent_id, task_id=call.host.task_id,
        user=call.host.caller_user_id, session=call.host.caller_session_id,
    )
    jobs = shell.jobs
    payload = deepcopy(call.parameters)
    return call.project(CapabilityServices(control_job=call.scope.once(lambda: jobs.control(payload, owner))))


def _information(call: _Invocation) -> CapabilityContext:
    return call.project(information_service(call.scope, call.registry, call.tool, call.host, call.parameters))


def _delegate(call: _Invocation) -> CapabilityContext:
    tool = call.tool
    if type(tool) is not DelegateToExternalCoderTool:
        raise TypeError("Code delegation requires its registered implementation")
    return call.project(delegation_service(call.scope, call.registry, tool, call.host, call.parameters))


def _discover(call: _Invocation) -> CapabilityContext:
    query = call.parameters["query"].strip()
    limit = max(1, int(call.parameters.get("limit") or 2))
    return call.project(CapabilityServices(
        discover=call.scope.once(lambda: DiscoveryService().search(call.registry, call.host, query, limit)),
    ))


_PROJECTIONS: MappingProxyType[type[CapabilityTool], _Projection] = MappingProxyType({
    **dict.fromkeys(WORKSPACE_TOOLS, _workspace),
    **dict.fromkeys(INFORMATION_TOOLS, _information),
    BashTool: _shell,
    PowerShellTool: _shell,
    ShellJobTool: _jobs,
    CurrentTimeTool: lambda c: environment_context(c.scope, c.host, c.parameters, clock=True),
    EnvironmentQueryTool: lambda c: environment_context(c.scope, c.host, c.parameters, clock=False),
    SystemSettingsTool: lambda c: c.project(settings_service(c.scope, c.registry, c.host, c.parameters)),
    CapabilitiesTool: lambda c: c.project(CapabilityServices(listing=list_capabilities(c.registry, c.host, c.parameters))),
    FindRelevantToolsTool: _discover,
    DelegateToExternalCoderTool: _delegate,
    TaskQueryTool: _port(task_service),
    ChatStickersTool: _port(sticker_service),
    ScheduleTool: _port(schedule_service),
    ImageGenerationTool: _port(image_service),
    ReadChatAttachmentTool: _port(read_service),
    PrepareChatAttachmentsTool: _port(prepare_service),
    MemoryQueryTool: _port(memory_service),
    TraceQueryTool: _port(trace_service),
    AskUserQuestionTool: _port(question_service),
    DetachToBackgroundTool: _port(detach_service),
})


@contextmanager
def capability_context(
    registry: ToolRegistry,
    tool: CapabilityTool,
    parameters: dict[str, Any],
    host: ToolExecutionContext,
) -> Iterator[CapabilityContext | None]:
    """Bind only the concrete implementation and revoke its ports on all exits."""
    project = _PROJECTIONS.get(type(tool))
    if project is None:
        yield None
        return
    scope = InvocationScope()
    try:
        yield project(_Invocation(scope, registry, tool, host, parameters))
    finally:
        scope.close()
