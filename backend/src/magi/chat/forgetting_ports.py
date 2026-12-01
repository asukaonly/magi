"""Storage and runtime capabilities needed for chat forgetting."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from magi.core.chat_read_models import ChatMessageSourceIdentity, ChatSessionSummary

from ..memory.forgetting import ForgetOperation, ForgetOutcome


@dataclass(frozen=True, slots=True)
class ChatHistoryClearResult:
    """The immutable chat snapshot removed by one history clear."""

    message_ids: tuple[str, ...]
    turn_ids: tuple[str, ...]


class _ChatReadServiceProtocol(Protocol):
    async def aget_session_summary(
        self,
        user_id: str,
        session_id: str,
    ) -> ChatSessionSummary | None: ...

    async def alist_session_turn_ids(self, user_id: str, session_id: str) -> list[str]: ...

    async def aget_message_source_identity(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> ChatMessageSourceIdentity | None: ...

    async def alist_message_replacement_source_identities(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> list[ChatMessageSourceIdentity]: ...

    async def alist_session_message_source_identities(
        self,
        user_id: str,
        session_id: str,
    ) -> list[ChatMessageSourceIdentity]: ...

    async def aclear_conversation_history_snapshot(
        self,
        user_id: str,
        session_id: str,
        message_ids: list[str],
        turn_ids: list[str],
    ) -> None: ...

    async def aforget_message_artifacts(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> bool: ...

    async def adelete_session(self, user_id: str, session_id: str) -> None: ...


class _ChatSurfaceWriteServiceProtocol(Protocol):
    async def hide_message(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> bool: ...


class _AssistantMemoryOutboxProtocol(Protocol):
    async def cancel_assistant_memory_projections(
        self,
        *,
        canonical_message_ids: list[str] | tuple[str, ...] = (),
        session_id: str | None = None,
    ) -> int: ...


class _MemoryForgettingProtocol(Protocol):
    def chat_forget_operation_guard(self) -> object: ...

    async def prepare_chat_session_forget(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_ids: list[str],
        reason: str,
    ) -> ForgetOperation: ...

    async def prepare_chat_message_forget(
        self,
        *,
        user_id: str,
        session_id: str,
        message_id: str,
        source_message_id: str,
        turn_id: str,
        source: str,
        event_type: str,
        runtime_turn_ids: list[str],
        runtime_replay_turn_ids: list[str],
        messages: list[dict[str, str]],
        surface_message_ids: list[str],
        reason: str,
    ) -> ForgetOperation: ...

    async def prepare_chat_history_forget(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_ids: list[str],
        messages: list[dict[str, str]],
        surface_message_ids: list[str],
        reason: str,
    ) -> ForgetOperation: ...

    async def execute_prepared_forget(
        self,
        operation_id: str,
    ) -> ForgetOutcome: ...

    async def activate_chat_forget_intent(
        self,
        operation_id: str,
    ) -> ForgetOperation: ...

    async def list_chat_forget_intents_awaiting_runtime_barriers(
        self,
    ) -> list[ForgetOperation]: ...

    async def was_chat_session_forgotten(self, *, user_id: str, session_id: str) -> bool: ...

    async def list_pending_chat_surface_finalizations(
        self,
    ) -> list[ForgetOperation]: ...

    async def mark_chat_surface_finalized(self, operation_id: str) -> None: ...


class _RuntimeForgettingProtocol(Protocol):
    def forget_operation_boundary(self) -> object: ...

    async def prepare_session_delete(
        self,
        *,
        user_id: str,
        session_id: str,
    ) -> object: ...

    async def prepare_message_delete(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        message_id: str,
        include_turn_scope: bool,
        run_id: str | None,
        run_revision: int,
        runtime_turn_ids: list[str],
        replay_turn_ids: list[str],
        related_message_ids: list[str] | None = None,
        background_task_ids: list[str] | None = None,
    ) -> object: ...

    def message_delete_boundary(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_id: str,
        message_id: str,
        include_turn_scope: bool,
        run_id: str | None,
        run_revision: int,
        runtime_turn_ids: list[str],
        replay_turn_ids: list[str],
        related_message_ids: list[str],
        background_task_ids: list[str],
        prepare_intent: Callable[[list[str], list[str]], Awaitable[None]],
    ) -> object: ...

    def background_scope_boundary(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_ids: list[str] | None,
        task_ids: list[str] | None = None,
        pending_message_ids: list[str] | None = None,
        reason: str,
    ) -> object: ...

    async def prepare_history_clear(
        self,
        *,
        user_id: str,
        session_id: str,
        turn_ids: list[str],
        message_ids: list[str],
    ) -> object: ...

    async def quiesce_history_clear(
        self,
        *,
        user_id: str,
        session_id: str,
    ) -> object: ...
