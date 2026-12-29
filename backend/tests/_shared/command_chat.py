"""Real transcript storage for command admission tests."""

from magi.chat.contracts import ChatSessionRecord
from magi.chat.storage.sqlite_store import SqliteChatRepository


async def open_command_store(paths, *, user_id: str, session_id: str, workspace: str | None = None):
    store = SqliteChatRepository(db_path=str(paths.chat_db_path), runtime_paths=paths)
    await store.upsert_session(ChatSessionRecord(
        session_id=session_id, user_id=user_id, title="", title_overridden=False, summary="",
        created_at_ms=10, updated_at_ms=10, last_message_at_ms=None, last_user_message_at_ms=None,
        last_message_preview="", last_user_message_preview="", message_count=0,
        archived_at_ms=None, deleted_at_ms=None, workspace_path=workspace,
    ))
    return store
