"""Atomic acceptance of live chat inputs and their cancellation controls."""

from __future__ import annotations

from dataclasses import replace

from magi_plugin_sdk.storage_models.chat import (
    CHAT_DELIVERY_STATE_ADMITTED,
    CHAT_DELIVERY_STATE_QUEUED,
    CHAT_DELIVERY_STATE_READY,
    CHAT_DELIVERY_STATE_TERMINAL,
    ChatTurnRecord,
)
from magi_plugin_sdk.storage_models.chat_input import (
    ChatCancellation,
    ChatInputAttempt,
    ChatInputControl,
    ChatInputOwner,
    ChatMergedInput,
)
from magi_plugin_sdk.storage_models.chat_terminal import model_context_terminal_outcome

from .connections import ChatWriteConnections
from .model_context import ChatModelContextStore
from .outcome_ownership import (
    ACTIVE_TURN_STATUSES, attempt_matches, fetch_outcome_owner, outcome_owner_matches, run_identity_matches,
)
from .relational import AsyncChatConnection
from .turns import ChatTurns

_OPEN = (CHAT_DELIVERY_STATE_READY, CHAT_DELIVERY_STATE_QUEUED, CHAT_DELIVERY_STATE_ADMITTED)


async def _admitted_input(
    db: AsyncChatConnection, *, attempt: ChatInputAttempt, root: ChatTurnRecord, replacing: bool = False,
) -> ChatMergedInput | None:
    if attempt.turn_id == root.turn_id:
        return None
    row = await fetch_outcome_owner(db, turn_id=attempt.turn_id)
    if row is None or not outcome_owner_matches(
        row, expected=ChatInputOwner(root.session_id, root.user_id, attempt),
        run_id=root.run_id, run_revision=root.run_revision,
    ):
        return None
    turn = ChatTurns.row_to_turn(row)
    if turn.run_id or (turn.run_disposition == "replace" and not replacing):
        return None
    cursor = await db.execute(
        """
        SELECT content_text, is_visible, replaced_by_message_id
        FROM chat_messages
        WHERE turn_id = ? AND user_id = ? AND session_id = ?
          AND role = 'user' AND message_kind = 'user_text'
        ORDER BY created_at_ms, sequence_no, message_id LIMIT 1
        """,
        (turn.turn_id, turn.user_id, turn.session_id),
    )
    message = await cursor.fetchone()
    if message is None or not int(message["is_visible"]) or message["replaced_by_message_id"]:
        return None
    content = str(message["content_text"] or "")
    if not content.strip() and not replacing:
        return None
    return ChatMergedInput(turn=turn, content=content)


async def _close(
    db: AsyncChatConnection, *, turn: ChatTurnRecord, state: str, updated_at_ms: int,
) -> None:
    changed = await db.execute(
        """
        UPDATE chat_turns
        SET status = ?, run_id = ?, run_revision = ?, updated_at_ms = ?, completed_at_ms = ?,
            error_text = ?, response_anchor_turn_id = ?, superseded_by_turn_id = ?, supersession_reason = ?
        WHERE turn_id = ? AND status IN ('queued', 'running')
        """,
        (
            turn.status, turn.run_id, turn.run_revision, updated_at_ms, updated_at_ms, turn.error_text,
            turn.response_anchor_turn_id, turn.superseded_by_turn_id, turn.supersession_reason, turn.turn_id,
        ),
    )
    terminal = await db.execute(
        """
        UPDATE chat_user_turn_delivery SET delivery_state = ?, updated_at_ms = ?
        WHERE turn_id = ? AND delivery_state = ?
        """,
        (CHAT_DELIVERY_STATE_TERMINAL, updated_at_ms, turn.turn_id, state),
    )
    if changed.rowcount != 1 or terminal.rowcount != 1:
        raise RuntimeError("Chat input ownership changed during the write transaction")


async def _merge(
    db: AsyncChatConnection, item: ChatMergedInput, anchor: str, now: int,
) -> ChatMergedInput:
    turn = replace(
        item.turn, status="merged", updated_at_ms=now, completed_at_ms=now,
        response_anchor_turn_id=anchor, superseded_by_turn_id=anchor, supersession_reason="merged",
    )
    await _close(db, turn=turn, state=CHAT_DELIVERY_STATE_ADMITTED, updated_at_ms=now)
    return replace(item, turn=turn)


class RunInputs:
    """Serialize live input acceptance against reply commits and delivery retries."""

    def __init__(self, connections: ChatWriteConnections, model_context: ChatModelContextStore) -> None:
        self._connections = connections
        self._model_context = model_context

    async def claim_admitted_run(
        self, *, owner: ChatInputOwner, run_id: str, run_revision: int, updated_at_ms: int,
    ) -> bool:
        """Bind one running branch to the current command before loading its context."""
        if not run_id.strip() or run_revision < 0:
            raise ValueError("A live run requires an identifier and nonnegative revision")
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            try:
                row = await fetch_outcome_owner(db, turn_id=owner.attempt.turn_id)
                if row is None or not outcome_owner_matches(
                    row, expected=owner, run_id=run_id, run_revision=run_revision,
                ):
                    await db.rollback()
                    return False
                if row["status"] != "running" or not row["run_id"]:
                    await db.execute(
                        """
                        UPDATE chat_turns
                        SET status = 'running', run_id = ?, run_revision = ?, run_disposition = 'root',
                            updated_at_ms = ?
                        WHERE turn_id = ?
                        """,
                        (run_id, run_revision, updated_at_ms, owner.attempt.turn_id),
                    )
                await db.commit()
                return True
            except BaseException:
                await db.rollback()
                raise

    async def merge_admitted_run_inputs(
        self, *, session_id: str, user_id: str, root: ChatInputAttempt, run_id: str,
        run_revision: int, inputs: tuple[ChatInputAttempt, ...], updated_at_ms: int,
    ) -> tuple[ChatMergedInput, ...] | None:
        """Return accepted inputs in order, or None when the root no longer owns them."""
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            try:
                row = await fetch_outcome_owner(db, turn_id=root.turn_id)
                if (
                    row is None or not run_id or not outcome_owner_matches(
                        row, expected=ChatInputOwner(session_id, user_id, root),
                        run_id=run_id, run_revision=run_revision,
                    )
                ):
                    await db.rollback()
                    return None
                anchor = ChatTurns.row_to_turn(row)
                merged: list[ChatMergedInput] = []
                for attempt in inputs:
                    item = await _admitted_input(db, attempt=attempt, root=anchor)
                    if item is not None:
                        merged.append(await _merge(db, item, root.turn_id, updated_at_ms))
                await db.commit()
                return tuple(merged)
            except BaseException:
                await db.rollback()
                raise

    async def cancel_user_turn_delivery_if_active(
        self, *, turn_id: str, expected_session_id: str, expected_user_id: str | None,
        run_id: str | None, run_revision: int, reason: str, updated_at_ms: int,
        expected_attempt: ChatInputAttempt | None, control: ChatInputControl | None = None,
    ) -> ChatCancellation | None:
        """Close a live command or an explicitly targeted queued turn."""
        if (run_id is not None or control is not None) and expected_attempt is None:
            return None
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            try:
                row = await fetch_outcome_owner(db, turn_id=turn_id)
                if (
                    row is None or row["session_id"] != expected_session_id
                    or (expected_user_id is not None and row["user_id"] != expected_user_id)
                    or not run_identity_matches(row, run_id=run_id, run_revision=run_revision)
                    or (expected_attempt is not None and (
                        not attempt_matches(row, expected_attempt)
                        or row["delivery_state"] not in (CHAT_DELIVERY_STATE_ADMITTED, CHAT_DELIVERY_STATE_TERMINAL)
                    ))
                ):
                    await db.rollback()
                    return None
                current = ChatTurns.row_to_turn(row)
                state = str(row["delivery_state"])
                changed = current.status in ACTIVE_TURN_STATUSES and state in _OPEN
                if not changed and (
                    current.status != "cancelled" or state != CHAT_DELIVERY_STATE_TERMINAL
                    or (run_id is not None and current.run_id != run_id)
                ):
                    await db.rollback()
                    return None
                control_turn = None
                if control is not None:
                    item = await _admitted_input(
                        db, attempt=control.attempt, root=current, replacing=control.action == "replace",
                    )
                    if item is None or control.action not in {"stop", "replace"}:
                        await db.rollback()
                        return None
                    if control.action == "stop":
                        control_turn = (await _merge(db, item, turn_id, updated_at_ms)).turn
                if changed:
                    current = replace(
                        current, run_id=run_id or current.run_id, run_revision=run_revision if run_id else current.run_revision,
                        status="cancelled", updated_at_ms=updated_at_ms, completed_at_ms=updated_at_ms,
                        error_text=current.error_text or reason,
                    )
                    await _close(db, turn=current, state=state, updated_at_ms=updated_at_ms)
                    if current.run_id:
                        text, kind = model_context_terminal_outcome(status="cancelled", error_text=reason)
                        await self._model_context.promote_run_in_transaction(
                            db, session_id=current.session_id, run_id=current.run_id, turn_id=turn_id,
                            outcome_text=text, outcome_kind=kind, persona_id=None, completed_at_ms=updated_at_ms,
                        )
                await db.commit()
                return ChatCancellation(turn=current, changed=changed, control_turn=control_turn)
            except BaseException:
                await db.rollback()
                raise
