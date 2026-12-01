"""Read connection and asset snapshot operations needed by destructive chat workflows."""

from typing import Protocol

from ..relational import ChatReadConnection, ChatReadDatabase


class CleanupReadAccess(Protocol):
    database: ChatReadDatabase

    def _get_conn(self) -> ChatReadConnection: ...

    def _list_chat_snapshot_asset_references(
        self, *, session_id: str, turn_ids: list[str], delete_entire_session: bool,
    ) -> list[tuple[str, str]]: ...
