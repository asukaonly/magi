"""Drive an accepted turn through durable chat storage in a fresh process."""

from __future__ import annotations

import asyncio
import os
import time
from multiprocessing.connection import Connection
from typing import TYPE_CHECKING, Any

from _shared.chat_inputs import delivery_envelope
from magi_plugin_sdk.storage_models.chat import ChatMessageRecord
from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim

if TYPE_CHECKING:
    from magi.chat.ports import ChatRepository
    from magi.chat.storage.sqlite_store import SqliteChatRepository


COMMITTED_EXIT_CODE = 73


async def commit_first_delivery(
    store: ChatRepository, *, turn_id: str, started_at_ms: int, run_id: str | None = None,
    run_revision: int = 0, **outcome: Any,
) -> list[ChatMessageRecord] | None:
    """Run the first delivery of an existing user turn through normal admission."""
    for transition in (store.mark_user_turn_delivery_queued, store.mark_user_turn_delivery_admitted):
        assert await transition(
            turn_id=turn_id, delivery_attempt_no=0, command_id=1, updated_at_ms=started_at_ms,
        )
    turn = await store.get_turn(turn_id)
    assert turn is not None
    claim = ChatRunClaim(
        ChatInputOwner(turn.session_id, turn.user_id, ChatInputAttempt(turn_id, 0, 1)),
        run_id or f"run-{turn_id}", run_revision,
    )
    assert await store.claim_admitted_run(claim=claim, updated_at_ms=started_at_ms)
    return await store.commit_user_turn_assistant_outcome(claim=claim, started_at_ms=started_at_ms, **outcome)


async def accept_chat_outcome(
    store: SqliteChatRepository, *, suffix: str = "one", persona_id: str = "original",
    execution_mode: str = "agent_run",
    text: str = "Correction: please keep answers brief.",
    feedback_scope: str | None = None,
) -> str:
    now = int(time.time() * 1000)
    turn_id = f"turn-{suffix}"
    created = await store.create_user_turn_once(
        session_id="session", user_id="user", turn_id=turn_id,
        message_text=text, created_at_ms=now,
        reply_to_message_id="assistant-prior" if feedback_scope else None,
        message_payload={
            "reply_feedback_scope": feedback_scope, "feedback_target_message_id": "assistant-prior",
            "feedback_target_turn_id": "turn-prior",
        } if feedback_scope else None,
        persona_id=persona_id, runtime_envelope=delivery_envelope(
            "user", "session", turn_id, text,
            reply_to_message_id='assistant-prior' if feedback_scope else None,
        ),
        request_fingerprint=suffix,
    )
    await store.mark_user_turn_delivery_queued(
        turn_id=turn_id, delivery_attempt_no=created.delivery_attempt_no, command_id=1, updated_at_ms=now,
    )
    await store.mark_user_turn_delivery_admitted(
        turn_id=turn_id, delivery_attempt_no=created.delivery_attempt_no, command_id=1, updated_at_ms=now,
    )
    message = ChatMessageRecord(
        message_id=f"assistant-{suffix}", session_id="session", turn_id=turn_id, user_id="user",
        role="assistant", message_kind="assistant_final", content_text="I will keep answers brief.",
        payload_json="{}", is_final=True, is_visible=True, created_at_ms=now, sequence_no=0,
        replaces_message_id=None, replaced_by_message_id=None, persona_id=persona_id,
    )
    claim = ChatRunClaim(
        ChatInputOwner("session", "user", ChatInputAttempt(turn_id, created.delivery_attempt_no, 1)), f"run-{suffix}", 0,
    )
    assert await store.claim_admitted_run(claim=claim, updated_at_ms=now)
    result = await store.commit_user_turn_assistant_outcome(
        post_turn_source="conversation", claim=claim,
        messages=[message], attachment_payloads_by_message_id={}, trace_id=None,
        execution_mode=execution_mode, ux_plan={}, response_mode="final_only", started_at_ms=now,
        completed_at_ms=now + 1,
    )
    assert result
    return f"chat-message:assistant-{suffix}:accepted"


def exit_after_chat_acceptance(db_path: str, ready: Connection) -> None:
    """Signal that startup completed, then exit immediately after the durable commit."""
    from magi.chat.storage.sqlite_store import SqliteChatRepository

    store = SqliteChatRepository(db_path=db_path)

    async def commit_then_exit() -> None:
        with ready:
            ready.send("ready")
        await accept_chat_outcome(store)
        os._exit(COMMITTED_EXIT_CODE)

    asyncio.run(commit_then_exit())


async def commit_silent_reply(
    store: ChatRepository, *, turn_id: str, command_id: int, updated_at_ms: int,
) -> bool:
    """Complete an admitted first attempt through the real no-message outcome."""
    turn = await store.get_turn(turn_id)
    assert turn is not None
    claim = ChatRunClaim(
        ChatInputOwner(turn.session_id, turn.user_id, ChatInputAttempt(turn_id, 0, command_id)),
        f"run-{turn_id}", 0,
    )
    if not await store.claim_admitted_run(claim=claim, updated_at_ms=updated_at_ms):
        return False
    result = await store.commit_user_turn_assistant_outcome(
        claim=claim, post_turn_source="conversation", messages=[],
        attachment_payloads_by_message_id={}, trace_id=None, execution_mode="agent_run",
        ux_plan={"assistant_surface_mode": "none"}, response_mode="none",
        started_at_ms=turn.created_at_ms, completed_at_ms=updated_at_ms,
    )
    return result == []
