"""Resolve and check the durable owner of an assistant outcome."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat import CHAT_DELIVERY_STATE_ADMITTED

from magi_chat_storage.relational import AsyncChatConnection, ChatRow

ACTIVE_TURN_STATUSES = ("queued", "running")


async def fetch_outcome_owner(
    db: AsyncChatConnection,
    *,
    turn_id: str,
) -> ChatRow | None:
    cursor = await db.execute(
        """
        SELECT turns.session_id,
               turns.user_id,
               turns.status,
               turns.run_id,
               turns.run_revision,
               delivery.delivery_attempt_no,
               delivery.delivery_state,
               delivery.current_command_id
        FROM chat_turns AS turns
        JOIN chat_user_turn_delivery AS delivery
          ON delivery.turn_id = turns.turn_id
        WHERE turns.turn_id = ?
        """,
        (turn_id,),
    )
    return await cursor.fetchone()


async def fetch_unmanaged_outcome_owner(
    db: AsyncChatConnection,
    *,
    turn_id: str,
) -> ChatRow | None:
    cursor = await db.execute(
        """
        SELECT session_id, user_id, status, run_id, run_revision
        FROM chat_turns AS turns
        WHERE turns.turn_id = ?
          AND NOT EXISTS (
              SELECT 1 FROM chat_user_turn_delivery AS delivery
              WHERE delivery.turn_id = turns.turn_id
          )
        """,
        (turn_id,),
    )
    return await cursor.fetchone()


def outcome_owner_matches(
    owner: ChatRow | None,
    *,
    delivery_attempt_no: int,
    command_id: int,
    run_id: str | None,
    run_revision: int,
) -> bool:
    if owner is None:
        return False
    return (
        str(owner["status"]) in ACTIVE_TURN_STATUSES
        and str(owner["delivery_state"]) == CHAT_DELIVERY_STATE_ADMITTED
        and int(owner["delivery_attempt_no"] or 0) == delivery_attempt_no
        and (
            int(owner["current_command_id"])
            if owner["current_command_id"] is not None
            else None
        )
        == command_id
        and run_identity_matches(
            owner,
            run_id=run_id,
            run_revision=run_revision,
        )
    )


def unmanaged_outcome_owner_matches(
    owner: ChatRow | None,
    *,
    run_id: str | None,
    run_revision: int,
) -> bool:
    return bool(
        owner is not None
        and str(owner["status"]) in ACTIVE_TURN_STATUSES
        and run_identity_matches(
            owner,
            run_id=run_id,
            run_revision=run_revision,
        )
    )


def run_identity_matches(
    owner: ChatRow,
    *,
    run_id: str | None,
    run_revision: int,
) -> bool:
    persisted_run_id = str(owner["run_id"] or "").strip()
    normalized_run_id = str(run_id or "").strip()
    if persisted_run_id and normalized_run_id and persisted_run_id != normalized_run_id:
        return False
    return not (
        persisted_run_id
        and normalized_run_id
        and int(owner["run_revision"] or 0) != int(run_revision)
    )


async def has_visible_final(
    db: AsyncChatConnection,
    *,
    turn_id: str,
) -> bool:
    cursor = await db.execute(
        """
        SELECT 1
        FROM chat_messages
        WHERE turn_id = ?
          AND role = 'assistant'
          AND message_kind IN ('assistant_final', 'assistant_rhythm_segment')
          AND is_visible = 1
          AND is_final = 1
        LIMIT 1
        """,
        (turn_id,),
    )
    return await cursor.fetchone() is not None
