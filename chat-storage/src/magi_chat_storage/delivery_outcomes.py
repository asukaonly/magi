"""Atomic persistence for accepted assistant outcomes."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

from magi_plugin_sdk.storage_models.post_turn import PostTurnSource
from magi_plugin_sdk.delivery import DeliveryContent
from magi_plugin_sdk.storage_models.chat import (
    CHAT_DELIVERY_STATE_ADMITTED,
    CHAT_DELIVERY_STATE_TERMINAL,
    ChatAssistantMemoryProjection,
    ChatMessageRecord,
)
from magi_plugin_sdk.storage_models.chat_input import ChatRunClaim
from magi_plugin_sdk.storage_models.chat_terminal import ASSISTANT_OUTCOME_STATUSES, model_context_terminal_outcome
from magi_plugin_sdk.storage_models.delivery_plan import DeliveryPlan

from magi_chat_storage.assistant_memory_outbox import AssistantMemoryOutbox
from magi_chat_storage.attachments import ChatAttachments
from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.context_usage import (
    insert_context_usage_snapshot,
    normalize_context_usage_snapshot,
)
from magi_chat_storage.model_context import ChatModelContextStore
from magi_chat_storage.outbound_delivery import insert_outbound_deliveries
from magi_chat_storage.outcome_ownership import (
    fetch_outcome_owner,
    fetch_unmanaged_outcome_owner,
    holds_run_claim,
    unmanaged_outcome_owner_matches,
)
from magi_chat_storage.outcome_surface import inspect_reply
from magi_chat_storage.post_turn_outbox import insert_post_turn_intent
from magi_chat_storage.reaction import apply_reaction
from magi_chat_storage.relational import AsyncChatConnection
from magi_chat_storage.retired_turns import require_active_turn


class AssistantOutcomes:
    """Linearize assistant outcomes in ``chat.db``."""

    def __init__(
        self, connections: ChatWriteConnections, attachments: ChatAttachments,
        model_context: ChatModelContextStore, assistant_memory_outbox: AssistantMemoryOutbox,
    ) -> None:
        self._connections = connections
        self._attachments = attachments
        self._model_context = model_context
        self._assistant_memory_outbox = assistant_memory_outbox

    async def commit_bootstrap_opening(
        self, *, session_id: str, user_id: str, turn_id: str, message_id: str,
        content: str, created_at_ms: int,
    ) -> ChatMessageRecord | None:
        """Insert a completed opening only while its owned session is still empty."""
        if not all(value.strip() for value in (session_id, user_id, turn_id, message_id, content)):
            raise ValueError("An opening requires its complete identity and text")
        message = ChatMessageRecord(
            message_id=message_id, session_id=session_id, turn_id=turn_id, user_id=user_id,
            role="assistant", message_kind="assistant_final", content_text=content, payload_json="{}",
            is_final=True, is_visible=True, created_at_ms=created_at_ms, sequence_no=0,
            replaces_message_id=None, replaced_by_message_id=None,
        )
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            try:
                await require_active_turn(db, turn_id)
                reserved = await db.execute(
                    """
                    UPDATE chat_sessions SET history_version = 1
                    WHERE session_id = ? AND user_id = ? AND history_version = 0
                      AND archived_at_ms IS NULL AND deleted_at_ms IS NULL
                      AND NOT EXISTS (SELECT 1 FROM chat_messages WHERE session_id = ?)
                      AND NOT EXISTS (SELECT 1 FROM chat_turns WHERE session_id = ? OR turn_id = ?)
                      AND NOT EXISTS (SELECT 1 FROM chat_user_turn_delivery WHERE turn_id = ?)
                    """,
                    (session_id, user_id, session_id, session_id, turn_id, turn_id),
                )
                if reserved.rowcount != 1:
                    await db.rollback()
                    return None
                await db.execute(
                    """
                    INSERT INTO chat_turns (
                        turn_id, session_id, user_id, status, response_mode, ux_plan_json,
                        created_at_ms, updated_at_ms, completed_at_ms, run_revision
                    ) VALUES (?, ?, ?, 'completed', 'final_only', ?, ?, ?, ?, 0)
                    """,
                    (turn_id, session_id, user_id, "{}", created_at_ms, created_at_ms, created_at_ms),
                )
                committed = await self._insert_outcome_messages(
                    self._attachments, db, session_id=session_id, messages=[message],
                    attachment_payloads_by_message_id={},
                )
                notify = await self._enqueue_memory(db, committed, created_at_ms)
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        if notify:
            self._assistant_memory_outbox.notify_after_commit()
        return committed[0]

    async def commit_user_turn_assistant_outcome(
        self,
        *,
        post_turn_source: PostTurnSource,
        claim: ChatRunClaim,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[
            str,
            list[dict[str, object]] | None,
        ],
        trace_id: str | None,
        execution_mode: str | None,
        ux_plan: dict[str, Any] | None,
        response_mode: str,
        started_at_ms: int,
        completed_at_ms: int,
        context_usage: dict[str, Any] | None = None,
        terminal_status: str = "completed",
        terminal_error: str | None = None,
        delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        """Commit visible output, turn completion, and exact delivery terminality.

        ``None`` means another terminal outcome won before this transaction.
        An empty list is a successfully committed no-message outcome.
        """

        return await self._commit_assistant_outcome(
            turn_id=claim.owner.attempt.turn_id,
            messages=messages,
            attachment_payloads_by_message_id=attachment_payloads_by_message_id,
            trace_id=trace_id,
            execution_mode=execution_mode,
            ux_plan=ux_plan,
            response_mode=response_mode,
            started_at_ms=started_at_ms,
            completed_at_ms=completed_at_ms,
            context_usage=context_usage,
            expected=claim,
            terminal_status=terminal_status,
            terminal_error=terminal_error,
            delivery_plan=delivery_plan,
            post_turn_source=post_turn_source,
        )

    async def commit_unmanaged_assistant_outcome(
        self,
        *,
        post_turn_source: PostTurnSource,
        turn_id: str,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[
            str,
            list[dict[str, object]] | None,
        ],
        trace_id: str | None,
        execution_mode: str | None,
        ux_plan: dict[str, Any] | None,
        response_mode: str,
        started_at_ms: int,
        completed_at_ms: int,
        context_usage: dict[str, Any] | None = None,
        run_id: str | None = None,
        run_revision: int = 0,
        run_disposition: str | None = None,
        terminal_status: str = "completed",
        terminal_error: str | None = None,
        delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        """Commit an outcome whose owner explicitly declares its interaction source."""

        return await self._commit_assistant_outcome(
            turn_id=turn_id,
            messages=messages,
            attachment_payloads_by_message_id=attachment_payloads_by_message_id,
            trace_id=trace_id,
            execution_mode=execution_mode,
            ux_plan=ux_plan,
            response_mode=response_mode,
            started_at_ms=started_at_ms,
            completed_at_ms=completed_at_ms,
            context_usage=context_usage,
            run_id=run_id,
            run_revision=run_revision,
            run_disposition=run_disposition,
            expected=None,
            terminal_status=terminal_status,
            terminal_error=terminal_error,
            delivery_plan=delivery_plan,
            post_turn_source=post_turn_source,
        )

    async def _commit_assistant_outcome(
        self,
        *,
        turn_id: str,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[
            str,
            list[dict[str, object]] | None,
        ],
        trace_id: str | None,
        execution_mode: str | None,
        ux_plan: dict[str, Any] | None,
        response_mode: str,
        started_at_ms: int,
        completed_at_ms: int,
        context_usage: dict[str, Any] | None,
        expected: ChatRunClaim | None,
        run_id: str | None = None,
        run_revision: int = 0,
        run_disposition: str | None = None,
        terminal_status: str,
        terminal_error: str | None,
        post_turn_source: PostTurnSource,
        delivery_plan: DeliveryPlan | None = None,
    ) -> list[ChatMessageRecord] | None:
        normalized_turn_id = str(turn_id or "").strip()
        if not normalized_turn_id:
            raise ValueError("Turn ID is required")
        if post_turn_source not in {"conversation", "bootstrap", "first_context_story"}:
            raise ValueError("Unsupported assistant outcome interaction source")
        normalized_terminal_status = str(terminal_status or "").strip().lower()
        if normalized_terminal_status not in ASSISTANT_OUTCOME_STATUSES:
            raise ValueError(f"Unsupported assistant outcome status: {terminal_status}")
        normalized_terminal_error = str(terminal_error or "").strip() or None
        if any(
            message.turn_id != normalized_turn_id
            or message.role != "assistant"
            or message.message_kind
            not in {"assistant_final", "assistant_rhythm_segment"}
            or not message.is_final
            or not message.is_visible
            for message in messages
        ):
            raise ValueError(
                "Assistant outcome messages must be visible final rows for their turn"
            )

        await self._connections.initialize()
        should_notify_projection = False
        committed_messages: list[ChatMessageRecord] = []
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                owner = (
                    await fetch_outcome_owner(db, turn_id=normalized_turn_id)
                    if expected is not None
                    else await fetch_unmanaged_outcome_owner(
                        db,
                        turn_id=normalized_turn_id,
                    )
                )
                if owner is None:
                    await db.rollback()
                    return None
                matches = (
                    holds_run_claim(owner, expected)
                    if expected is not None
                    else unmanaged_outcome_owner_matches(owner, run_id=run_id, run_revision=run_revision)
                )
                if not matches:
                    await db.rollback()
                    return None

                session_id = str(owner["session_id"])
                user_id = str(owner["user_id"])
                if any(
                    message.session_id != session_id or message.user_id != user_id
                    for message in messages
                ):
                    raise ValueError(
                        "Assistant outcome messages do not match their session owner"
                    )
                existing = await inspect_reply(db, turn_id=normalized_turn_id)
                if existing.complete or (existing.count and not messages):
                    await db.rollback()
                    return None
                await existing.retire_incomplete(db)

                transcript_changed = False
                if response_mode == "reaction_only":
                    emoji = ux_plan.get("reaction_emoji") if ux_plan is not None else None
                    if (
                        expected is None or normalized_terminal_status != "completed" or messages
                        or not isinstance(emoji, str) or not emoji.strip()
                    ):
                        raise ValueError("A reaction requires a successful user turn and only an emoji")
                    await apply_reaction(
                        db, turn_id=normalized_turn_id, session_id=session_id, user_id=user_id, emoji=emoji,
                    )
                    transcript_changed = True

                committed_messages = await self._insert_outcome_messages(
                    self._attachments,
                    db,
                    session_id=session_id,
                    messages=messages,
                    attachment_payloads_by_message_id=(
                        attachment_payloads_by_message_id
                    ),
                )
                transcript_changed = transcript_changed or bool(committed_messages)
                if delivery_plan is not None:
                    if delivery_plan.session_id != session_id or delivery_plan.user_id != user_id:
                        raise ValueError("Delivery plan does not match the accepted message owner")
                    for message in committed_messages:
                        await insert_outbound_deliveries(
                            db, plan=delivery_plan, now_ms=int(completed_at_ms),
                            content=DeliveryContent(
                                text=message.content_text or "", message_id=message.message_id,
                                turn_id=message.turn_id, message_kind=message.message_kind,
                                persona_id=message.persona_id, ux_plan=ux_plan,
                                attachments=tuple(attachment_payloads_by_message_id.get(message.message_id) or ()),
                                message_payload=json.loads(message.payload_json or "{}"),
                            ),
                        )
                if (
                    normalized_terminal_status == "completed"
                    and post_turn_source == "conversation"
                ):
                    await insert_post_turn_intent(
                        db, messages=committed_messages,
                        accepted_at_ms=int(completed_at_ms), execution_mode=execution_mode,
                        delivery_attempt_no=expected.owner.attempt.delivery_attempt_no if expected is not None else None,
                    )
                usage_snapshot = (
                    normalize_context_usage_snapshot(
                        turn_id=normalized_turn_id,
                        session_id=session_id,
                        user_id=user_id,
                        context_usage=context_usage,
                        updated_at_ms=completed_at_ms,
                    )
                    if committed_messages
                    else None
                )
                if usage_snapshot is not None:
                    await insert_context_usage_snapshot(db, usage_snapshot)
                if normalized_terminal_status == "completed":
                    should_notify_projection = await self._enqueue_memory(db, committed_messages, completed_at_ms)

                effective_run_id = str(
                    run_id or owner["run_id"] or ""
                ).strip()
                if effective_run_id:
                    visible_outcome_text = "\n".join(
                        str(message.content_text or "").strip()
                        for message in committed_messages
                        if str(message.content_text or "").strip()
                    )
                    outcome_text, outcome_kind = model_context_terminal_outcome(
                        status=normalized_terminal_status,
                        visible_text=visible_outcome_text,
                        error_text=normalized_terminal_error,
                    )
                    await self._model_context.promote_run_in_transaction(
                        db,
                        session_id=session_id,
                        run_id=effective_run_id,
                        turn_id=normalized_turn_id,
                        outcome_text=outcome_text,
                        outcome_kind=outcome_kind,
                        persona_id=(
                            next(
                                (
                                    message.persona_id
                                    for message in committed_messages
                                    if message.persona_id
                                ),
                                None,
                            )
                        ),
                        completed_at_ms=int(completed_at_ms),
                    )

                normalized_ux_plan = ux_plan if isinstance(ux_plan, dict) else {}
                completed_turn = await db.execute(
                    """
                    UPDATE chat_turns
                    SET trace_id = COALESCE(trace_id, ?),
                        status = ?,
                        response_mode = ?,
                        execution_mode = COALESCE(?, execution_mode),
                        ux_plan_json = CASE
                            WHEN ? != '{}' THEN ?
                            ELSE ux_plan_json
                        END,
                        created_at_ms = CASE
                            WHEN created_at_ms > 0 THEN created_at_ms
                            ELSE ?
                        END,
                        updated_at_ms = ?,
                        completed_at_ms = ?,
                        error_text = CASE
                            WHEN ? = 'completed' THEN error_text
                            ELSE COALESCE(?, error_text)
                        END,
                        run_id = COALESCE(?, run_id),
                        run_revision = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE run_revision
                        END,
                        run_disposition = COALESCE(?, run_disposition)
                    WHERE turn_id = ?
                      AND status IN ('queued', 'running')
                    """,
                    (
                        trace_id,
                        normalized_terminal_status,
                        str(response_mode or "final_only"),
                        execution_mode,
                        json.dumps(normalized_ux_plan, ensure_ascii=False),
                        json.dumps(normalized_ux_plan, ensure_ascii=False),
                        int(started_at_ms),
                        int(completed_at_ms),
                        int(completed_at_ms),
                        normalized_terminal_status,
                        normalized_terminal_error,
                        run_id,
                        run_id,
                        int(run_revision),
                        run_disposition,
                        normalized_turn_id,
                    ),
                )
                if int(completed_turn.rowcount or 0) != 1:
                    await db.rollback()
                    return None
                if expected is not None:
                    terminal = await db.execute(
                        """
                        UPDATE chat_user_turn_delivery
                        SET delivery_state = ?,
                            updated_at_ms = ?
                        WHERE turn_id = ?
                          AND delivery_attempt_no = ?
                          AND delivery_state = ?
                          AND current_command_id = ?
                        """,
                        (
                            CHAT_DELIVERY_STATE_TERMINAL,
                            int(completed_at_ms),
                            normalized_turn_id,
                            expected.owner.attempt.delivery_attempt_no,
                            CHAT_DELIVERY_STATE_ADMITTED,
                            expected.owner.attempt.runtime_command_id,
                        ),
                    )
                    if int(terminal.rowcount or 0) != 1:
                        await db.rollback()
                        return None
                if transcript_changed:
                    await db.execute(
                        """
                        UPDATE chat_sessions
                        SET history_version = history_version + 1
                        WHERE session_id = ?
                        """,
                        (session_id,),
                    )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise
        if should_notify_projection:
            self._assistant_memory_outbox.notify_after_commit()
        return committed_messages

    async def _enqueue_memory(
        self, db: AsyncChatConnection, messages: list[ChatMessageRecord], completed_at_ms: int,
    ) -> bool:
        projection = self._derive_assistant_memory_projection(messages)
        if projection is None:
            return False
        await self._assistant_memory_outbox.enqueue(db, projection, updated_at_ms=int(completed_at_ms))
        return True

    @staticmethod
    def _derive_assistant_memory_projection(
        messages: list[ChatMessageRecord],
    ) -> ChatAssistantMemoryProjection | None:
        content = "\n".join(
            str(message.content_text or "").strip()
            for message in messages
            if str(message.content_text or "").strip()
        )
        if not messages or not content:
            return None
        canonical = messages[0]
        return ChatAssistantMemoryProjection(
            canonical_message_id=canonical.message_id,
            user_id=canonical.user_id,
            session_id=canonical.session_id,
            turn_id=str(canonical.turn_id or ""),
            content=content,
            created_at_ms=canonical.created_at_ms,
        )

    @staticmethod
    async def _insert_outcome_messages(
        attachments: ChatAttachments,
        db: AsyncChatConnection,
        *,
        session_id: str,
        messages: list[ChatMessageRecord],
        attachment_payloads_by_message_id: dict[
            str,
            list[dict[str, object]] | None,
        ],
    ) -> list[ChatMessageRecord]:
        if not messages:
            return []
        sequence_cursor = await db.execute(
            """
            SELECT COALESCE(MAX(sequence_no), 0) + 1 AS next_sequence
            FROM chat_messages
            WHERE session_id = ?
            """,
            (session_id,),
        )
        sequence_row = await sequence_cursor.fetchone()
        if sequence_row is None:
            raise RuntimeError("Chat sequence query returned no aggregate")
        next_sequence = int(sequence_row["next_sequence"] or 1)
        committed: list[ChatMessageRecord] = []
        for offset, source in enumerate(messages):
            message = replace(source, sequence_no=next_sequence + offset)
            await require_active_turn(db, message.turn_id)
            await db.execute(
                """
                INSERT INTO chat_messages (
                    message_id,
                    session_id,
                    turn_id,
                    user_id,
                    role,
                    message_kind,
                    content_text,
                    payload_json,
                    is_final,
                    is_visible,
                    created_at_ms,
                    sequence_no,
                    replaces_message_id,
                    replaced_by_message_id,
                    persona_id,
                    reply_to_message_id,
                    label_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                """,
                (
                    message.message_id,
                    message.session_id,
                    message.turn_id,
                    message.user_id,
                    message.role,
                    message.message_kind,
                    message.content_text,
                    message.payload_json,
                    1 if message.is_final else 0,
                    1 if message.is_visible else 0,
                    message.created_at_ms,
                    message.sequence_no,
                    message.replaces_message_id,
                    message.replaced_by_message_id,
                    message.persona_id,
                    message.reply_to_message_id,
                ),
            )
            await attachments.replace_for_message(
                db,
                message=message,
                attachment_payloads=attachment_payloads_by_message_id.get(
                    message.message_id
                ),
            )
            if message.replaces_message_id:
                await db.execute(
                    """
                    UPDATE chat_messages
                    SET replaced_by_message_id = ?
                    WHERE message_id = ?
                    """,
                    (message.message_id, message.replaces_message_id),
                )
            committed.append(message)
        return committed


__all__ = ["AssistantOutcomes"]
