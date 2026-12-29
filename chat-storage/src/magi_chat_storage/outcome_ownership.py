"""Resolve and check the durable owner of an assistant outcome."""

from __future__ import annotations

from magi_plugin_sdk.storage_models.chat import CHAT_DELIVERY_STATE_ADMITTED

from magi_plugin_sdk.storage_models.chat_input import ChatInputAttempt, ChatInputOwner, ChatRunClaim
from magi_chat_storage.relational import AsyncChatConnection, ChatRow

ACTIVE_TURN_STATUSES = ("queued", "running")


async def fetch_outcome_owner(
    db: AsyncChatConnection,
    *,
    turn_id: str,
) -> ChatRow | None:
    cursor = await db.execute(
        """
        SELECT turns.*,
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


def attempt_matches(row: ChatRow, attempt: ChatInputAttempt) -> bool:
    return (
        row["turn_id"] == attempt.turn_id
        and row["delivery_attempt_no"] == attempt.delivery_attempt_no
        and row["current_command_id"] == attempt.runtime_command_id
    )


def command_owner_matches(row: ChatRow, expected: ChatInputOwner) -> bool:
    return (
        (row["session_id"], row["user_id"]) == (expected.session_id, expected.user_id)
        and attempt_matches(row, expected.attempt)
    )


def admitted_owner_matches(row: ChatRow, expected: ChatInputOwner) -> bool:
    return (
        command_owner_matches(row, expected)
        and row["status"] in ACTIVE_TURN_STATUSES
        and row["delivery_state"] == CHAT_DELIVERY_STATE_ADMITTED
    )


def holds_run_claim(row: ChatRow, claim: ChatRunClaim) -> bool:
    return (
        row["status"] == "running" and row["run_disposition"] == "root"
        and (row["run_id"], row["run_revision"]) == (claim.run_id, claim.revision)
        and admitted_owner_matches(row, claim.owner)
    )


def outcome_owner_matches(
    row: ChatRow, *, expected: ChatInputOwner, run_id: str | None, run_revision: int,
) -> bool:
    return admitted_owner_matches(row, expected) and run_identity_matches(
        row, run_id=run_id, run_revision=run_revision,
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
