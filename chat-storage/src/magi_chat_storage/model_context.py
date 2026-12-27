"""Durable accepted and run-working model-context surfaces."""

from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from magi_plugin_sdk.storage_models.chat_model_context import (
    ModelContextBoundary,
    ModelContextCallSnapshot,
    ModelContextEpoch,
    ModelContextItem,
    ModelContextItemKind,
    ModelContextRevisionConflictError,
    ModelContextRunClosedError,
    ModelContextScope,
    ModelContextSnapshot,
)
from magi_plugin_sdk.storage_models.model_message_protocol import (
    protocol_complete_message_indexes,
)

from magi_chat_storage.connections import ChatWriteConnections
from magi_chat_storage.relational import AsyncChatConnection
from magi_chat_storage.statements import mysql_ascii_lower, statement

from .model_context_revisions import (
    _boundary_from_row,
    _check_revision,
    _is_prefix,
    _item_payloads,
    _normalize_optional_identifier,
    _require_identifier,
    ensure_head,
    load_context,
    load_revision,
    load_run_head,
    now_wall_ms,
    record_boundary,
    write_revision,
)


class ChatModelContextStore:
    """Persist immutable model-context revisions and isolated run branches."""

    def __init__(self, connections: ChatWriteConnections) -> None:
        self._connections = connections

    async def load_model_context(
        self,
        *,
        session_id: str,
        run_id: str | None = None,
        revision: int | None = None,
    ) -> ModelContextSnapshot:
        """Load the accepted, active working, or named immutable revision."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        normalized_run_id = _normalize_optional_identifier(run_id)
        if revision is not None and revision < 0:
            raise ValueError("Model-context revision cannot be negative")
        if revision is not None and normalized_run_id is not None:
            raise ValueError("Run ID and explicit revision are mutually exclusive")
        await self._connections.initialize()
        async with self._connections.session() as db:

            return await load_context(
                db,
                session_id=normalized_session_id,
                run_id=normalized_run_id,
                revision=revision,
            )

    async def append_model_context(
        self,
        *,
        session_id: str,
        items: Iterable[ModelContextItem],
        expected_revision: int | None = None,
        turn_id: str | None = None,
        run_id: str | None = None,
        step_index: int | None = None,
    ) -> ModelContextSnapshot:
        """Append directly to the accepted surface.

        Runtime execution must use ``sync_model_context_surface`` instead. This
        method remains the explicit maintenance seam for accepted context.
        """

        normalized_session_id = _require_identifier(session_id, "Session ID")
        normalized_items = tuple(items)
        if not normalized_items:
            return await self.load_model_context(session_id=normalized_session_id)
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                head = await ensure_head(db, session_id=normalized_session_id)
                _check_revision(expected_revision, head.accepted_revision)
                current = await load_revision(
                    db,
                    session_id=normalized_session_id,
                    head=head,
                    revision=head.accepted_revision,
                )
                snapshot = await write_revision(
                    db,
                    session_id=normalized_session_id,
                    head=head,
                    current=current,
                    items=(*current.items, *normalized_items),
                    operation="append",
                    turn_id=turn_id,
                    run_id=run_id,
                    step_index=step_index,
                    accept=True,
                )
                await db.commit()
                return snapshot
            except BaseException:
                await db.rollback()
                raise

    async def replace_model_context_surface(
        self,
        *,
        session_id: str,
        items: Iterable[ModelContextItem],
        expected_revision: int,
        turn_id: str | None = None,
        run_id: str | None = None,
        step_index: int | None = None,
    ) -> ModelContextSnapshot:
        """Replace the accepted surface with a new immutable revision."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                head = await ensure_head(db, session_id=normalized_session_id)
                _check_revision(expected_revision, head.accepted_revision)
                current = await load_revision(
                    db,
                    session_id=normalized_session_id,
                    head=head,
                    revision=head.accepted_revision,
                )
                snapshot = await write_revision(
                    db,
                    session_id=normalized_session_id,
                    head=head,
                    current=current,
                    items=tuple(items),
                    operation="accepted_replace",
                    turn_id=turn_id,
                    run_id=run_id,
                    step_index=step_index,
                    accept=True,
                )
                await db.commit()
                return snapshot
            except BaseException:
                await db.rollback()
                raise

    async def sync_model_context_surface(
        self,
        *,
        session_id: str,
        items: Iterable[ModelContextItem],
        expected_revision: int,
        turn_id: str | None,
        run_id: str,
        step_index: int | None = None,
    ) -> ModelContextSnapshot:
        """Synchronize one run's isolated working surface."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        normalized_run_id = _require_identifier(run_id, "Run ID")
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                snapshot = await self._sync_working_surface_with_connection(
                    db,
                    session_id=normalized_session_id,
                    run_id=normalized_run_id,
                    turn_id=turn_id,
                    items=tuple(items),
                    expected_revision=expected_revision,
                    step_index=step_index,
                )
                await db.commit()
                return snapshot
            except BaseException:
                await db.rollback()
                raise

    async def prepare_model_context_call(
        self,
        *,
        session_id: str,
        items: Iterable[ModelContextItem],
        expected_revision: int,
        system_prompt: str,
        tools: list[dict[str, Any]],
        boundary_kind: str,
        turn_id: str | None,
        run_id: str,
        step_index: int | None = None,
        request_options: Mapping[str, Any] | None = None,
    ) -> tuple[ModelContextSnapshot, ModelContextBoundary]:
        """Atomically persist a working surface and its model-call boundary."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        normalized_run_id = _require_identifier(run_id, "Run ID")
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                snapshot = await self._sync_working_surface_with_connection(
                    db,
                    session_id=normalized_session_id,
                    run_id=normalized_run_id,
                    turn_id=turn_id,
                    items=tuple(items),
                    expected_revision=expected_revision,
                    step_index=step_index,
                )
                boundary = await record_boundary(
                    db,
                    session_id=normalized_session_id,
                    surface_revision=snapshot.revision,
                    system_prompt=system_prompt,
                    tools=tools,
                    boundary_kind=boundary_kind,
                    turn_id=turn_id,
                    run_id=normalized_run_id,
                    step_index=step_index,
                    request_options=request_options,
                )
                await db.commit()
                return snapshot, boundary
            except BaseException:
                await db.rollback()
                raise

    async def record_model_context_boundary(
        self,
        *,
        session_id: str,
        surface_revision: int,
        system_prompt: str,
        tools: list[dict[str, Any]],
        boundary_kind: str,
        turn_id: str | None = None,
        run_id: str | None = None,
        step_index: int | None = None,
        request_options: Mapping[str, Any] | None = None,
    ) -> ModelContextBoundary:
        """Record a boundary for an already durable immutable revision."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        await self._connections.initialize()
        async with self._connections.session() as db:

            await db.begin_write()
            try:
                boundary = await record_boundary(
                    db,
                    session_id=normalized_session_id,
                    surface_revision=surface_revision,
                    system_prompt=system_prompt,
                    tools=tools,
                    boundary_kind=boundary_kind,
                    turn_id=turn_id,
                    run_id=run_id,
                    step_index=step_index,
                    request_options=request_options,
                )
                await db.commit()
                return boundary
            except BaseException:
                await db.rollback()
                raise

    async def load_model_context_call(
        self,
        *,
        boundary_id: str,
    ) -> ModelContextCallSnapshot:
        """Reconstruct the exact provider-neutral input of one model call."""

        normalized_boundary_id = _require_identifier(boundary_id, "Boundary ID")
        await self._connections.initialize()
        async with self._connections.session() as db:

            cursor = await db.execute(
                """
                SELECT boundaries.*, epochs.system_prompt, epochs.tools_json,
                       epochs.system_hash, epochs.tools_hash, epochs.created_at_ms AS epoch_created_at_ms
                FROM chat_model_context_boundaries AS boundaries
                JOIN chat_model_context_epochs AS epochs
                  ON epochs.epoch_id = boundaries.epoch_id
                WHERE boundaries.boundary_id = ?
                """,
                (normalized_boundary_id,),
            )
            row = await cursor.fetchone()
            if row is None:
                raise KeyError(f"Unknown model-context boundary: {normalized_boundary_id}")
            boundary = _boundary_from_row(row)
            epoch = ModelContextEpoch(
                epoch_id=boundary.epoch_id,
                session_id=boundary.session_id,
                generation=boundary.generation,
                system_prompt=str(row["system_prompt"]),
                tools=tuple(json.loads(str(row["tools_json"]))),
                system_hash=str(row["system_hash"]),
                tools_hash=str(row["tools_hash"]),
                created_at_ms=int(row["epoch_created_at_ms"]),
            )
            surface = await load_context(
                db,
                session_id=boundary.session_id,
                revision=boundary.surface_revision,
            )
            return ModelContextCallSnapshot(boundary=boundary, epoch=epoch, surface=surface)

    async def reset_model_context(self, *, session_id: str) -> None:
        """Physically remove all model-context rows for one session."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        await self._connections.initialize()
        async with self._connections.session() as db:
            await db.begin_write()
            try:
                for table in (
                    "chat_model_context_boundaries",
                    "chat_model_context_epochs",
                    "chat_model_context_run_heads",
                    "chat_model_context_surface_nodes",
                    "chat_model_context_revisions",
                    "chat_model_context_events",
                    "chat_model_context_heads",
                ):
                    await db.execute(
                        statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=table),
                        (normalized_session_id,),
                    )
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    async def promote_run_in_transaction(
        self,
        db: AsyncChatConnection,
        *,
        session_id: str,
        run_id: str,
        turn_id: str,
        outcome_text: str,
        outcome_kind: str,
        persona_id: str | None,
        completed_at_ms: int,
    ) -> ModelContextSnapshot | None:
        """Promote a working branch inside the visible-outcome transaction."""

        normalized_session_id = _require_identifier(session_id, "Session ID")
        normalized_run_id = _require_identifier(run_id, "Run ID")
        head = await ensure_head(db, session_id=normalized_session_id)
        run_head = await load_run_head(
            db,
            session_id=normalized_session_id,
            run_id=normalized_run_id,
        )
        if run_head is None:
            accepted = await load_revision(
                db,
                session_id=normalized_session_id,
                head=head,
                revision=head.accepted_revision,
            )
            source_items = list(accepted.items)
            if not accepted.contains_turn(turn_id):
                cursor = await db.execute(
                    statement("""
                    SELECT content_text, persona_id
                    FROM chat_messages
                    WHERE session_id = ? COLLATE NOCASE AND turn_id = ?
                      AND role = 'user' AND is_visible = 1
                    ORDER BY sequence_no ASC
                    LIMIT 1
                    """, mysql="""
                    SELECT content_text, persona_id
                    FROM chat_messages
                    WHERE {fold0} = {fold1} AND turn_id = ?
                      AND role = 'user' AND is_visible = 1
                    ORDER BY sequence_no ASC
                    LIMIT 1
                    """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
                    (normalized_session_id, turn_id),
                )
                user_row = await cursor.fetchone()
                if user_row is not None:
                    user_metadata: dict[str, Any] = {"origin_turn_id": turn_id}
                    user_persona_id = str(user_row["persona_id"] or "").strip()
                    if user_persona_id:
                        user_metadata["persona_id"] = user_persona_id
                    source_items.append(
                        ModelContextItem.from_prompt_message(
                            {
                                "role": "user",
                                "content": str(user_row["content_text"] or ""),
                            },
                            source="user",
                            scope=ModelContextScope.SESSION,
                            metadata=user_metadata,
                        )
                    )
            accepted_items = _accepted_outcome_items(
                tuple(source_items),
                turn_id=turn_id,
                outcome_text=outcome_text,
                outcome_kind=outcome_kind,
                persona_id=persona_id,
            )
            if _item_payloads(accepted_items) == _item_payloads(accepted.items):
                return accepted
            return await write_revision(
                db,
                session_id=normalized_session_id,
                head=head,
                current=accepted,
                items=accepted_items,
                operation="run_accept",
                turn_id=turn_id,
                run_id=normalized_run_id,
                step_index=None,
                accept=True,
                created_at_ms=completed_at_ms,
            )
        if str(run_head["status"]) != "active":
            return await load_revision(
                db,
                session_id=normalized_session_id,
                head=head,
                revision=head.accepted_revision,
            )
        base_revision = int(run_head["base_revision"])
        if base_revision != head.accepted_revision:
            raise ModelContextRevisionConflictError(
                "Cannot promote a model-context run based on a stale accepted revision"
            )
        working_revision = int(run_head["working_revision"])
        working = await load_revision(
            db,
            session_id=normalized_session_id,
            head=head,
            revision=working_revision,
            run_id=normalized_run_id,
        )
        accepted_items = _accepted_outcome_items(
            working.items,
            turn_id=turn_id,
            outcome_text=outcome_text,
            outcome_kind=outcome_kind,
            persona_id=persona_id,
        )
        if _item_payloads(accepted_items) == _item_payloads(working.items):
            await db.execute(
                statement("""
                UPDATE chat_model_context_heads
                SET accepted_revision = ?, updated_at_ms = ?
                WHERE session_id = ? COLLATE NOCASE AND generation = ?
                """, mysql="""
                UPDATE chat_model_context_heads
                SET accepted_revision = ?, updated_at_ms = ?
                WHERE {fold0} = {fold1} AND generation = ?
                """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
                (working_revision, completed_at_ms, normalized_session_id, head.generation),
            )
            snapshot = ModelContextSnapshot(
                session_id=normalized_session_id,
                generation=head.generation,
                revision=working_revision,
                accepted_revision=working_revision,
                events=working.events,
            )
        else:
            snapshot = await write_revision(
                db,
                session_id=normalized_session_id,
                head=head,
                current=working,
                items=accepted_items,
                operation="run_accept",
                turn_id=turn_id,
                run_id=normalized_run_id,
                step_index=None,
                accept=True,
                created_at_ms=completed_at_ms,
            )
        await db.execute(
            statement("""
            UPDATE chat_model_context_run_heads
            SET status = 'accepted', updated_at_ms = ?
            WHERE session_id = ? COLLATE NOCASE AND run_id = ?
            """, mysql="""
            UPDATE chat_model_context_run_heads
            SET status = 'accepted', updated_at_ms = ?
            WHERE {fold0} = {fold1} AND run_id = ?
            """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
            (completed_at_ms, normalized_session_id, normalized_run_id),
        )
        return snapshot

    async def _sync_working_surface_with_connection(
        self,
        db: AsyncChatConnection,
        *,
        session_id: str,
        run_id: str,
        turn_id: str | None,
        items: tuple[ModelContextItem, ...],
        expected_revision: int,
        step_index: int | None,
    ) -> ModelContextSnapshot:
        head = await ensure_head(db, session_id=session_id)
        run_head = await load_run_head(db, session_id=session_id, run_id=run_id)
        if run_head is None:
            _check_revision(expected_revision, head.accepted_revision)
            timestamp = now_wall_ms()
            await db.execute(
                statement("""
                UPDATE chat_model_context_run_heads
                SET status = 'abandoned', updated_at_ms = ?
                WHERE session_id = ? COLLATE NOCASE AND status = 'active'
                """, mysql="""
                UPDATE chat_model_context_run_heads
                SET status = 'abandoned', updated_at_ms = ?
                WHERE {fold0} = {fold1} AND status = 'active'
                """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
                (timestamp, session_id),
            )
            await db.execute(
                """
                INSERT INTO chat_model_context_run_heads(
                    session_id, run_id, turn_id, generation, base_revision,
                    working_revision, status, updated_at_ms
                )
                VALUES (?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    session_id,
                    run_id,
                    turn_id,
                    head.generation,
                    head.accepted_revision,
                    head.accepted_revision,
                    timestamp,
                ),
            )
            working_revision = head.accepted_revision
        else:
            if str(run_head["status"]) != "active":
                raise ModelContextRunClosedError(
                    f"Model-context run is no longer active: {run_id}"
                )
            working_revision = int(run_head["working_revision"])
            _check_revision(expected_revision, working_revision)
        current = await load_revision(
            db,
            session_id=session_id,
            head=head,
            revision=working_revision,
            run_id=run_id,
        )
        if _item_payloads(current.items) == _item_payloads(items):
            return current
        operation = (
            "working_append"
            if _is_prefix(current.items, items)
            else "working_replace"
        )
        snapshot = await write_revision(
            db,
            session_id=session_id,
            head=head,
            current=current,
            items=items,
            operation=operation,
            turn_id=turn_id,
            run_id=run_id,
            step_index=step_index,
            accept=False,
        )
        await db.execute(
            statement("""
            UPDATE chat_model_context_run_heads
            SET working_revision = ?, turn_id = COALESCE(?, turn_id), updated_at_ms = ?
            WHERE session_id = ? COLLATE NOCASE AND run_id = ? AND status = 'active'
            """, mysql="""
            UPDATE chat_model_context_run_heads
            SET working_revision = ?, turn_id = COALESCE(?, turn_id), updated_at_ms = ?
            WHERE {fold0} = {fold1} AND run_id = ? AND status = 'active'
            """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
            (snapshot.revision, turn_id, now_wall_ms(), session_id, run_id),
        )
        return snapshot


def _accepted_outcome_items(
    items: tuple[ModelContextItem, ...],
    *,
    turn_id: str,
    outcome_text: str,
    outcome_kind: str,
    persona_id: str | None,
) -> tuple[ModelContextItem, ...]:
    latest_runtime_world_state = next(
        (
            item
            for item in reversed(items)
            if item.kind is ModelContextItemKind.RUNTIME_WORLD_STATE
        ),
        None,
    )
    filtered = tuple(
        item
        for item in items
        if not item.requires_live_memory
        and item.kind not in {
            ModelContextItemKind.WORKING_CONTEXT,
            ModelContextItemKind.LAUNCH_CONTEXT,
            ModelContextItemKind.RUNTIME_CONTROL,
        }
        and (
            item.kind is not ModelContextItemKind.RUNTIME_WORLD_STATE
            or item is latest_runtime_world_state
        )
        and not (
            str(item.metadata.get("origin_turn_id") or "") == turn_id
            and (
                item.kind is ModelContextItemKind.ASSISTANT_MESSAGE
                or bool(item.metadata.get("accepted_outcome"))
            )
        )
    )
    retained_indexes = protocol_complete_message_indexes(
        [item.message for item in filtered]
    )
    filtered = tuple(filtered[index] for index in retained_indexes)
    normalized_text = str(outcome_text or "").strip()
    if not normalized_text:
        return filtered
    is_assistant = outcome_kind == "assistant"
    metadata: dict[str, Any] = {
        "origin_turn_id": turn_id,
        "accepted_outcome": True,
    }
    if persona_id:
        metadata["persona_id"] = persona_id
    item = ModelContextItem.from_prompt_message(
        {"role": "assistant" if is_assistant else "user", "content": normalized_text},
        source="model" if is_assistant else "runtime_outcome",
        kind=(
            ModelContextItemKind.ASSISTANT_MESSAGE
            if is_assistant
            else ModelContextItemKind.RUNTIME_OBSERVATION
        ),
        scope=ModelContextScope.SESSION,
        metadata=metadata,
    )
    return (*filtered, item)


__all__ = ["ChatModelContextStore"]
