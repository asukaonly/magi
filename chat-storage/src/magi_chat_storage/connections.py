"""Connection lifecycle shared by chat write operations."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager

from magi_chat_storage.relational import AsyncChatConnection, ChatDatabase, ChatRow
from magi_chat_storage.statements import ChatSql


class ChatWriteConnections:
    """Open provider sessions and leave transaction boundaries to domain writers."""

    def __init__(self, database: ChatDatabase, initialize: Callable[[], Awaitable[None]]) -> None:
        self._database = database
        self.initialize = initialize

    def session(self) -> AbstractAsyncContextManager[AsyncChatConnection]:
        return self._database.session()

    async def fetchone(self, sql: str | ChatSql, params: tuple[object, ...]) -> ChatRow | None:
        await self.initialize()
        async with self.session() as db:
            result = await db.execute(sql, params)
            return await result.fetchone()
