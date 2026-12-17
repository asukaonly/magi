"""Best-effort wake-up for clients awaiting a chat memory receipt."""

from ..core.client_events import ProductMessageIdentity
from ..core.logger import get_logger
from .notification_payloads import build_notification_record
from .provider import resolve_runtime_trace_store

logger = get_logger(__name__)


async def notify_chat_memory_projected(*, user_id: str, session_id: str, message_id: str) -> None:
    """Publish only the source identity after the projection transaction commits."""
    if not user_id.strip() or not session_id.strip() or not message_id.strip():
        return
    try:
        source = ProductMessageIdentity(user_id=user_id, session_id=session_id, message_id=message_id)
        await resolve_runtime_trace_store().append_notification(
            build_notification_record(
                channel="chat_memory_projected",
                user_id=user_id,
                session_id=session_id,
                payload=source.model_dump(),
            )
        )
    except Exception as exc:
        # A failed transport hint must never retry a committed projection.
        logger.debug("Failed to send chat memory projection hint", error_type=type(exc).__name__)
