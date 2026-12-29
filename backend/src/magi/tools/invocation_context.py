"""Project host authority into a single, revocable SDK invocation."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from typing import TYPE_CHECKING, Any, TypeVar

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices, CapabilityTool

from magi.core.tool_context import ToolExecutionContext
from .discovery_service import DiscoveryService, list_capabilities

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


@contextmanager
def capability_context(
    registry: ToolRegistry,
    tool: CapabilityTool,
    parameters: dict[str, Any],
    host: ToolExecutionContext,
) -> Iterator[CapabilityContext]:
    """Select grants by concrete implementation, never by a caller-supplied name."""
    from .providers.catalog import INFORMATION_TOOLS
    from .information_context import information_service
    from .builtin.image_generation_tool import ImageGenerationTool
    from .image_context import image_service
    from .builtin.schedule_tool import ScheduleTool
    from .schedule_context import schedule_service
    from .builtin.system_settings_tool import SystemSettingsTool
    from .settings_context import settings_service
    from .attachment_read import read_service
    from .builtin.read_chat_attachment_tool import ReadChatAttachmentTool
    from .attachment_context import prepare_service, sticker_service
    from .builtin.chat_stickers_tool import ChatStickersTool
    from .builtin.prepare_chat_attachments_tool import PrepareChatAttachmentsTool
    from .builtin.ask_user_question_tool import AskUserQuestionTool
    from .builtin.detach_to_background_tool import DetachToBackgroundTool
    from .interaction_context import detach_service, question_service
    from .builtin._platform import native_shell_tool_name
    from .builtin._shell_jobs import job_owner
    from .builtin.bash_tool import BashTool
    from .builtin.capabilities_tool import CapabilitiesTool
    from .builtin.current_time_tool import CurrentTimeTool
    from .builtin.environment_query_tool import EnvironmentQueryTool
    from .environment_context import environment_context
    from .builtin.find_relevant_tools_tool import FindRelevantToolsTool
    from .builtin.powershell_tool import PowerShellTool
    from .builtin.shell_job_tool import ShellJobTool
    from .builtin.task_query_tool import TaskQueryTool
    from .builtin.delegate_to_external_coder_tool import DelegateToExternalCoderTool
    from .delegation_context import delegation_service
    from .builtin.memory_query_tool import MemoryQueryTool
    from .memory_context import memory_service
    from .builtin.trace_query_tool import TraceQueryTool
    from .query_context import task_service, trace_service
    from .shell_context import shell_context
    from .workspace_context import WORKSPACE_TOOLS, workspace_context

    scope = InvocationScope()
    try:
        services = CapabilityServices()
        if type(tool) in (CurrentTimeTool, EnvironmentQueryTool):
            yield environment_context(scope, host, parameters, clock=type(tool) is CurrentTimeTool)
            return
        if type(tool) in WORKSPACE_TOOLS:
            yield workspace_context(scope, tool, parameters, host)
            return
        if type(tool) is BashTool or type(tool) is PowerShellTool:
            yield shell_context(tool, parameters, host)
            return
        if type(tool) in INFORMATION_TOOLS:
            services = information_service(scope, registry, tool, host, parameters)
        elif type(tool) is TaskQueryTool:
            services = task_service(scope, host, parameters)
        elif type(tool) is DelegateToExternalCoderTool:
            services = delegation_service(scope, registry, tool, host, parameters)
        elif type(tool) is ChatStickersTool:
            services = sticker_service(scope, host, parameters)
        elif type(tool) is SystemSettingsTool:
            services = settings_service(scope, registry, host, parameters)
        elif type(tool) is ScheduleTool:
            services = schedule_service(scope, host, parameters)
        elif type(tool) is ImageGenerationTool:
            services = image_service(scope, host, parameters)
        elif type(tool) is ReadChatAttachmentTool:
            services = read_service(scope, host, parameters)
        elif type(tool) is PrepareChatAttachmentsTool:
            services = prepare_service(scope, host, parameters)
        elif type(tool) is MemoryQueryTool:
            services = memory_service(scope, host, parameters)
        elif type(tool) is TraceQueryTool:
            services = trace_service(scope, host, parameters)
        elif type(tool) is AskUserQuestionTool:
            services = question_service(scope, host, parameters)
        elif type(tool) is DetachToBackgroundTool:
            services = detach_service(scope, host, parameters)
        elif type(tool) is FindRelevantToolsTool:
            query = parameters["query"].strip()
            limit = max(1, int(parameters.get("limit") or 2))
            services = CapabilityServices(
                discover=scope.once(lambda: DiscoveryService().search(registry, host, query, limit)),
            )
        elif type(tool) is CapabilitiesTool:
            services = CapabilityServices(listing=list_capabilities(registry, host, parameters))
        elif type(tool) is ShellJobTool:
            shell = registry.get_tool(native_shell_tool_name())
            if type(shell) is BashTool or type(shell) is PowerShellTool:
                jobs = shell.jobs
                owner = job_owner(
                    agent_id=host.agent_id, task_id=host.task_id,
                    user=host.caller_user_id, session=host.caller_session_id,
                )
                payload = deepcopy(parameters)
                services = CapabilityServices(control_job=scope.once(lambda: jobs.control(payload, owner)))
        yield CapabilityContext(agent_id=host.agent_id, services=services)
    finally:
        scope.close()
