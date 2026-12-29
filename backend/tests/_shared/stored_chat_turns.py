"""Arrange stored snapshots that are unavailable through live chat commands."""

from dataclasses import astuple, fields

from magi_chat_storage.relational_store import RelationalChatRepository
from magi_plugin_sdk.storage_models.chat import ChatTurnRecord

_COLUMNS = tuple(field.name for field in fields(ChatTurnRecord))


async def seed_historical_turn(store: RelationalChatRepository, record: ChatTurnRecord) -> None:
    """Load one historical row with its original identity, failing on duplicates."""
    await store.initialize()
    columns = ", ".join(_COLUMNS)
    placeholders = ", ".join("?" for _ in _COLUMNS)
    async with store.database.session() as db:
        await db.begin_write()
        await db.execute(
            f"INSERT INTO chat_turns ({columns}) VALUES ({placeholders})",
            astuple(record),
        )
        await db.commit()


async def overwrite_stored_turn(store: RelationalChatRepository, record: ChatTurnRecord) -> None:
    """Simulate a stale, interrupted or inconsistent write to an existing row."""
    await store.initialize()
    values = {key: getattr(record, key) for key in _COLUMNS if key != "turn_id"}
    assignments = ", ".join(f"{key} = ?" for key in values)
    async with store.database.session() as db:
        await db.begin_write()
        result = await db.execute(
            f"UPDATE chat_turns SET {assignments} WHERE turn_id = ?",
            (*values.values(), record.turn_id),
        )
        assert result.rowcount == 1, record.turn_id
        await db.commit()
