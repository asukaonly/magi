"""Application chat queries and cleanup commands."""

from __future__ import annotations

from typing import Any, Protocol

from magi_plugin_sdk.storage_ports.chat_reads import (
    ChatDeliveryRecovery,
    ChatQueryRepository,
    ChatSessionCommands,
)

from .ownership_ports import ChatAssetOwnershipRepository
from .workspace_preferences import RecentWorkspaceRepository


class ChatReadRepository(ChatQueryRepository, Protocol):
    def get_attachment_payload(
        self, user_id: str, session_id: str, attachment_id: str
    ) -> dict[str, Any] | None: ...

    async def aget_attachment_payload(
        self, user_id: str, session_id: str, attachment_id: str
    ) -> dict[str, Any] | None: ...


class ChatCleanupCommands(Protocol):
    """Application-owned durable content deletion."""

    async def adelete_session(self, user_id: str, session_id: str) -> None: ...

    async def abackfill_cleared_chat_scopes(
        self, session_ids: list[str], message_scopes: list[tuple[str, str]]
    ) -> dict[str, int]: ...

    async def aforget_message_artifacts(
        self, user_id: str, session_id: str, message_id: str
    ) -> bool: ...

    async def aclear_conversation_history_snapshot(
        self, user_id: str, session_id: str, message_ids: list[str], turn_ids: list[str]
    ) -> None: ...

    async def aclear_conversation_history(self, user_id: str, session_id: str) -> None: ...

    async def aclear_all_sessions(self) -> int: ...

    async def arecover_interrupted_global_clear(self) -> bool: ...

    async def acomplete_global_clear(self) -> bool: ...

    async def aget_interrupted_global_clear_count(self) -> int | None: ...

    def forget_message_artifacts(self, user_id: str, session_id: str, message_id: str) -> bool: ...

    def clear_conversation_history(self, user_id: str, session_id: str) -> None: ...

    def clear_conversation_history_snapshot(
        self, user_id: str, session_id: str, message_ids: list[str], turn_ids: list[str]
    ) -> None: ...

    def backfill_cleared_chat_scopes(
        self, session_ids: list[str], message_scopes: list[tuple[str, str]]
    ) -> dict[str, int]: ...

    def delete_session(self, user_id: str, session_id: str) -> None: ...

    def clear_all_sessions(self) -> int: ...

    def recover_interrupted_global_clear(self) -> bool: ...

    def complete_global_clear(self) -> bool: ...

    def get_interrupted_global_clear_count(self) -> int | None: ...


class ChatApplication(
    ChatReadRepository,
    ChatSessionCommands,
    ChatCleanupCommands,
    ChatDeliveryRecovery,
    ChatAssetOwnershipRepository,
    Protocol,
):
    """Composition contract; consumers select their capability-specific port."""

    workspace_preferences: RecentWorkspaceRepository
