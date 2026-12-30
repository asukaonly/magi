"""Internal capability ports for bundled tools and host composition only.

These adapters never cross the plugin process boundary. External plugins use
the bounded value contracts in magi_plugin_sdk.capabilities instead.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from magi_plugin_sdk.capability_tools import AskOutcome
from typing import Any, Optional, Protocol, runtime_checkable


@runtime_checkable
class TracePort(Protocol):
    async def get_trace_snapshot(self, *, user_id: str, session_id: str, turn_id: str) -> Optional[dict[str, Any]]: ...
    async def latest_turn_id(
        self, *, user_id: str, session_id: str, before_turn_id: str | None,
    ) -> str | None: ...


@runtime_checkable
class DelegationEventPort(Protocol):
    async def broadcast_event(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        delegation_id: str,
        event: Any,
    ) -> None: ...

    async def broadcast_state(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        delegation_id: str,
        state: Any,
        summary: Optional[dict[str, Any]] = None,
    ) -> None: ...


@runtime_checkable
class DelegationArtifactPort(Protocol):
    async def register(
        self,
        *,
        session_id: str,
        turn_id: str,
        delegation_id: str,
        workspace_path: str,
    ) -> None: ...


@runtime_checkable
class BackgroundPort(Protocol):
    async def suspend_waiting_user(self, task_id: str, *, request_id: str, reason: str = "awaiting_user_answer") -> bool: ...
    async def resume_from_wait(self, task_id: str, *, request_id: str) -> bool: ...


@runtime_checkable
class TaskQueryPort(Protocol):
    async def query(
        self, *, user_id: str, session_id: str | None, task_id: str | None, include_content: bool,
        status: str | None, limit: int, offset: int,
    ) -> dict[str, Any]: ...


@runtime_checkable
class EnvironmentPort(Protocol):
    async def read_client(self, *, user_id: str, session_id: str, turn_id: str) -> dict[str, Any]: ...
    async def read_location(self) -> dict[str, Any]: ...


@runtime_checkable
class PersonalRetrievalPort(Protocol):
    async def retrieve(self, request: Any, *, source_scope: dict[str, Any],
                       retrieval_policy: str, context: Any) -> dict[str, Any]: ...


@runtime_checkable
class MemoryQueryPort(Protocol):
    """Port for hybrid memory retrieval operations.

    The host adapter wraps the memory layer; bundled tools call through
    this port so they never import host internals directly.
    """

    def build_query(self, **kwargs: Any) -> Any: ...
    async def query(self, request: Any) -> Any: ...
    async def get_canonical_names(self, entity_ids: set[str]) -> dict[str, str]: ...
    def project_historical_recall(
        self,
        *,
        payload: Any,
        request: Any,
        canonical_names: dict[str, str],
    ) -> Any: ...
    async def get_tool_advisory(self, *, tool_names: list[str]) -> list[dict[str, Any]]:
        """Return advisory data without exposing a writable memory store."""
        ...


@runtime_checkable
class ChatPort(Protocol):
    """Port for chat attachments and user-owned sticker libraries.

    Wraps ChatReadRepository.aget_attachment_payload and
    LocalChatAttachmentIngestionService.prepare_runtime_attachment /
    ingest_local_file. Tools call through this port so they never import
    host chat internals directly.
    """

    async def list_attachments(
        self, *, user_id: str, session_id: str, before: str | None,
    ) -> dict[str, Any]: ...

    async def aget_attachment_payload(
        self,
        user_id: str,
        session_id: str,
        attachment_id: str,
    ) -> Optional[dict[str, Any]]: ...

    async def prepare_runtime_attachment(
        self,
        *,
        session_id: str,
        turn_id: str,
        attachment: dict[str, Any],
    ) -> dict[str, Any]: ...

    async def ingest_local_file(
        self,
        *,
        session_id: str,
        turn_id: str,
        file_path: str,
        original_name: Optional[str] = None,
        mime_type: Optional[str] = None,
    ) -> dict[str, Any]: ...

    async def manage_stickers(
        self, *, user_id: str, session_id: str, action: str,
        attachment_id: str | None = None, name: str | None = None,
        sticker_id: str | None = None, required_turn_id: str | None = None,
    ) -> dict[str, Any]: ...


@runtime_checkable
class ImageGenPort(Protocol):
    """Port for image generation adapter creation and usage span publication.

    Wraps create_image_generation_adapter and publish_llm_usage_span.
    Tools call through this port so they never import host llm internals
    directly.
    """

    def create_adapter(
        self,
        *,
        provider_id: str,
        provider_settings: Any,
        model: str,
        registry: Any,
        timeout: int,
        proxy_url: Optional[str] = None,
    ) -> Any: ...

    async def publish_usage_span(self, **kwargs: Any) -> None: ...


@dataclass(frozen=True)
class ControlAskRequest:
    """Input for one user-facing ask interaction."""

    session_id: str
    user_id: str | None
    turn_id: str | None
    question: str
    options: list[str]
    allow_free_text: bool
    timeout_seconds: float | None
    background: bool = False
    background_task_id: str | None = None
    background_port: BackgroundPort | None = None
    cancellation: Any = None


@runtime_checkable
class DetachPort(Protocol):
    """Port for the detach-to-background capability.

    The host adapter wraps the DetachSignal ContextVar; bundled tools call
    through this port so they never import host run-control internals directly.
    """

    def is_available(self) -> bool:
        """True iff there is a current detach signal (a detachable run in context)."""
        ...

    def is_requested(self) -> bool:
        """True iff a detach has already been requested in the current run."""
        ...

    def request(self, *, reason: str, requested_by: str = "llm", note: str = "") -> None:
        """Record a detach request; no-op if no signal is available."""
        ...


@dataclass(frozen=True, slots=True)
class PrivateToolCaller:
    """A live, owner-only grant. Keep the registration callback inside the host."""

    user_id: str
    may_read_watch_evidence: bool
    offered_sources: dict[str, str]
    protect: Callable[[Callable[[], Awaitable[None]]], None]


@dataclass(slots=True)
class ToolCapabilities:
    """Bundle of host capability ports injected into tool execution.

    Optional services are absent when the host does not provide that capability.
    Required service admission happens before a plugin operation starts.
    """

    trace: Optional[TracePort] = None
    delegation_events: Optional[DelegationEventPort] = None
    delegation_artifacts: Optional[DelegationArtifactPort] = None
    background: Optional[BackgroundPort] = None
    chat: Optional[ChatPort] = None
    refresh_model_config: Callable[[], None] | None = None
    memory_query: Optional[MemoryQueryPort] = None
    private_caller: Callable[[str], PrivateToolCaller] | None = None
    personal_retrieval: Optional[PersonalRetrievalPort] = None
    image_gen: Optional[ImageGenPort] = None
    interaction: Callable[[ControlAskRequest], Awaitable[AskOutcome]] | None = None
    detach: Optional[DetachPort] = None
    task_query: Optional[TaskQueryPort] = None
    environment: Optional[EnvironmentPort] = None


__all__ = [
    "ToolCapabilities",
    "TracePort",
    "DelegationEventPort",
    "DelegationArtifactPort",
    "BackgroundPort",
    "MemoryQueryPort",
    "PersonalRetrievalPort",
    "ChatPort",
    "ImageGenPort",
    "ControlAskRequest",
    "DetachPort",
    "TaskQueryPort",
    "EnvironmentPort",
]
