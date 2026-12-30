"""Read or resolve only the changes caused by one user chat message."""

from fastapi import HTTPException, Query

from magi.api.services.chat_changes import ChatChangeService, ChatDecision, ChatReceipt
from magi.memory.l2.corrections.service import MemoryCorrectionConflictError

from .. import dependencies
from ..helpers import CANONICAL_SELF_ENTITY_ID
from ..router import memory_router


def _service() -> ChatChangeService:
    memory = dependencies._resolve_unified_memory()
    if memory is None or memory.l1 is None or memory.l2 is None:
        raise HTTPException(503, "Chat memory is not available")
    return ChatChangeService(memory, CANONICAL_SELF_ENTITY_ID, dependencies.get_chat_read_service())


@memory_router.get("/l2/chat-changes")
async def get_chat_changes(
    session_id: str = Query(min_length=1, max_length=256),
    message_id: str = Query(min_length=1, max_length=256),
) -> ChatReceipt:
    return await _service().read(session_id, message_id)


@memory_router.post("/l2/chat-changes/{change_id}/resolve")
async def resolve_chat_change(change_id: str, body: ChatDecision) -> ChatReceipt:
    try:
        return await _service().resolve(change_id, body)
    except MemoryCorrectionConflictError as exc:
        raise HTTPException(409, "The memory change is no longer current") from exc
    except ValueError as exc:
        raise HTTPException(400, "Invalid memory decision") from exc
