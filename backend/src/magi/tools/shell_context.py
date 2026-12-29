"""Supply the native shell with the decision and stop signal for one launch."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices, CapabilityTool

from magi.core.tool_context import ToolExecutionContext


def shell_proxy() -> str | None:
    """Only a configured proxy without credentials may reach a command."""
    from magi.config import get_config

    try:
        proxy = get_config().network.proxy_url()
    except (ValueError, OSError, RuntimeError):
        return None
    return proxy if proxy and "@" not in proxy else None


def cancellation_waiter(host: ToolExecutionContext) -> Callable[[], Coroutine[Any, Any, None]] | None:
    """A continued job can observe the stop signal for its entire lifetime."""
    token = host.cancellation
    if token is None:
        return None

    async def wait() -> None:
        await token.wait()

    return wait


def shell_context(
    tool: CapabilityTool, parameters: dict[str, Any], host: ToolExecutionContext,
) -> CapabilityContext:
    """Consume approval once before launch, binding the implementation and arguments."""
    return CapabilityContext(
        agent_id=host.agent_id,
        workspace=host.workspace,
        task_id=host.task_id,
        caller_user_id=host.caller_user_id,
        caller_session_id=host.caller_session_id,
        shell_proxy=shell_proxy(),
        shell_approved=host.consume_confirmation(tool.get_schema().name, parameters, target=tool),
        services=CapabilityServices(wait_cancelled=cancellation_waiter(host)),
    )
