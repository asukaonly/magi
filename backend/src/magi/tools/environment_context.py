"""Restrict client and host observations to the requested subject."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from magi_plugin_sdk.capability_tools import CapabilityContext, CapabilityServices

from magi.core.tool_context import ToolExecutionContext
from magi.utils.calendar_timezone import local_calendar_timezone_id

if TYPE_CHECKING:
    from .invocation_context import InvocationScope


def environment_context(
    scope: InvocationScope, host: ToolExecutionContext, parameters: dict[str, Any], *, clock: bool,
) -> CapabilityContext:
    """Do not grant access to location or device details for a time query."""
    port = host.capabilities.environment if host.capabilities else None
    section = parameters.get("section", "client")
    client = (
        parameters.get("target") != "service" and not parameters.get("timezone")
        if clock else section in ("client", "all")
    )
    read_client = None
    location = None
    if port is not None:
        if client:
            user_id, session_id, turn_id = host.caller_user_id, host.caller_session_id, host.env_vars.get("turn_id", "")
            environment = port

            async def read() -> dict[str, Any]:
                data = await environment.read_client(user_id=user_id, session_id=session_id, turn_id=turn_id)
                if clock:
                    return {key: data[key] for key in ("status", "timezone") if key in data}
                return data

            read_client = scope.once(read)
        if not clock and section in ("location", "all"):
            location = scope.once(port.read_location)
    return CapabilityContext(
        agent_id=host.agent_id,
        workspace=host.workspace if not clock and section in ("service", "all") else "",
        service_timezone=local_calendar_timezone_id() if clock else None,
        services=CapabilityServices(read_client=read_client, read_location=location),
    )
