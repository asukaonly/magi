"""Invocation-scoped ports for in-process capabilities.

The host selects a single tool's ports after validating the request. Only
public facts are serializable. Neither the registry nor approval state belongs
to a tool implementation.
"""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Awaitable, Callable, Coroutine
from dataclasses import dataclass
from typing import Any, final

from pydantic import ConfigDict, Field, InstanceOf

from .tools import Tool, ToolErrorCode, ToolExecutionContext, ToolResult


@dataclass(frozen=True, slots=True)
class AskOutcome:
    """A completed interaction. No broker or runtime-control handles escape."""

    answered: bool
    answer: str | None
    resolution: str
    timed_out: bool


@dataclass(frozen=True, slots=True)
class TraceDetails:
    turn_id: str
    scope: str
    headline: str
    status: str
    duration_seconds: float | None
    tool_calls: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class DiscoveryResult:
    recommendations: tuple[dict[str, Any], ...]
    exported_names: tuple[str, ...]
    metrics: dict[str, Any]


@dataclass(frozen=True, slots=True)
class CapabilityListing:
    tools: tuple[dict[str, Any], ...]
    skills: tuple[dict[str, Any], ...]


@dataclass(frozen=True, slots=True)
class GeneratedImages:
    """Completed artifacts and their managed chat delivery metadata."""

    model: str
    artifacts: list[dict[str, Any]]
    chat_attachments: list[dict[str, object]]


@dataclass(frozen=True, slots=True)
class AttachmentContent:
    """An authorized page of extracted text or image metadata, without paths."""

    metadata: dict[str, Any]
    text: str | None = None
    offset: int = 0
    limit: int = 0
    total_chars: int = 0
    version: str = ""
    source_truncated: bool = False
    parse_status: str | None = None
    page_count: int | None = None


@dataclass(frozen=True, slots=True)
class ProviderAttempt:
    """One eligible provider, bound to the authorized request."""

    name: str
    execute: Callable[[], Awaitable[ToolResult]]


@dataclass(frozen=True, slots=True)
class ProviderPlan:
    """No provider objects, configuration or connection handles cross this boundary."""

    primary: str
    attempts: tuple[ProviderAttempt, ...]
    cache_key: bytes


@dataclass(frozen=True, slots=True)
class CapabilityServices:
    """Only the selected operation is bound for this invocation."""

    ask: Callable[[], Awaitable[AskOutcome]] | None = None
    detach: Callable[[], Awaitable[bool]] | None = None
    wait_cancelled: Callable[[], Coroutine[Any, Any, None]] | None = None
    cancelled: Callable[[], Awaitable[bool]] | None = None
    open_providers: Callable[[], Awaitable[ProviderPlan | ToolResult]] | None = None
    manage_setting: Callable[[], Awaitable[ToolResult]] | None = None
    manage_schedule: Callable[[], Awaitable[ToolResult]] | None = None
    manage_stickers: Callable[[], Awaitable[dict[str, Any]]] | None = None
    read_attachment: Callable[[], Awaitable[AttachmentContent]] | None = None
    list_attachments: Callable[[], Awaitable[dict[str, Any]]] | None = None
    generate_images: Callable[[], Awaitable[GeneratedImages]] | None = None
    prepare_attachments: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None
    delegate: Callable[[], Awaitable[ToolResult]] | None = None
    lookup: Callable[[], Awaitable[dict[str, Any]]] | None = None
    read_trace: Callable[[], Awaitable[TraceDetails | None]] | None = None
    query_tasks: Callable[[], Awaitable[dict[str, Any]]] | None = None
    read_client: Callable[[], Awaitable[dict[str, Any]]] | None = None
    read_location: Callable[[], Awaitable[dict[str, Any]]] | None = None
    discover: Callable[[], Awaitable[DiscoveryResult]] | None = None
    listing: CapabilityListing | None = None
    control_job: Callable[[], Awaitable[ToolResult]] | None = None


class CapabilityContext(ToolExecutionContext):
    """Public facts and restricted services for a single capability call."""

    model_config = ConfigDict(frozen=True)
    caller_user_id: str = ""
    caller_session_id: str = ""
    shell_approved: bool = False
    shell_proxy: str | None = Field(default=None, exclude=True, repr=False)
    project_approved: bool = False
    service_timezone: str | None = None
    ripgrep_directory: str | None = None
    services: InstanceOf[CapabilityServices] = Field(
        default_factory=CapabilityServices, exclude=True, repr=False,
    )

    async def is_cancelled(self) -> bool:
        """Poll the current call's stop signal before publishing files."""
        return self.services.cancelled is not None and await self.services.cancelled()


def unavailable() -> ToolResult:
    """Reject execution without the host-issued capability."""
    return ToolResult(
        success=False, error="This capability is unavailable for the current invocation.",
        error_code=ToolErrorCode.POLICY_BLOCKED.value,
    )


class CapabilityTool(Tool):
    """A capability must receive only its projected SDK context."""

    @final
    async def execute(self, parameters: dict[str, Any], context: ToolExecutionContext) -> ToolResult:
        if type(context) is not CapabilityContext:
            return unavailable()
        return await self.perform(parameters, context)

    @abstractmethod
    async def perform(self, parameters: dict[str, Any], context: CapabilityContext) -> ToolResult:
        """Perform the operation with the current invocation's ports."""
