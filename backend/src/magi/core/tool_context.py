"""Host-only tool context shared by operation admission and bundled tools."""

from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import Field, InstanceOf
from magi_plugin_sdk.capabilities import HostMethod
from magi_plugin_sdk.tools import ToolExecutionContext as PublicToolExecutionContext

from .tool_capabilities import ToolCapabilities


class ToolExecutionContext(PublicToolExecutionContext):
    """Keep live service handles and authorization outside the public SDK."""

    capabilities: InstanceOf[ToolCapabilities] | None = Field(default=None, exclude=True)
    before_dispatch: Callable[[], Awaitable[None]] | None = Field(default=None, exclude=True, repr=False, frozen=True)
    allow_memory_lookup: bool = Field(default=True, exclude=True, frozen=True)
    parent_dialogue: str = Field(default="", exclude=True, repr=False, frozen=True)
    cancellation: Any = Field(default=None, exclude=True)
    trace_context: Any = Field(default=None, exclude=True)
    host_service_grants: frozenset[HostMethod] = Field(default_factory=frozenset, exclude=True)
    host_service_authorize: Callable[[HostMethod], bool] | None = Field(default=None, exclude=True)


__all__ = ["ToolExecutionContext"]
