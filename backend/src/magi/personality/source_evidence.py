"""Source identities shared by persona effects and durable memory forgetting."""

from collections.abc import Iterable

from ..memory.source_event_governance import chat_session_source_reference, normalize_source_event_ids


def persona_source_refs(
    user_id: str, session_id: str, turn_id: str, event_ids: Iterable[str],
) -> tuple[str, ...]:
    session_ref = chat_session_source_reference(user_id=user_id, session_id=session_id) if session_id else ""
    return normalize_source_event_ids((turn_id, session_ref, *event_ids))
