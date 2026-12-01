"""Transaction-scoped storage of model context heads, revisions and immutable call boundaries."""

from __future__ import annotations
from magi_chat_storage.statements import statement, mysql_ascii_lower
from magi_chat_storage.relational import AsyncChatConnection, ChatRow
from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import json
from typing import Any, Iterable, Mapping
from uuid import uuid4
from time import time
from magi_plugin_sdk.storage_models.chat_model_context import ModelContextBoundary, ModelContextEvent, ModelContextItem, ModelContextRevisionConflictError, ModelContextSnapshot


def now_wall_ms() -> int:
    return int(time() * 1000)


@dataclass(frozen=True, slots=True)
class _HeadState:
    generation: int
    revision: int
    accepted_revision: int
    last_sequence_no: int


def _matching_event_sequences(
    current: ModelContextSnapshot,
    desired: tuple[ModelContextItem, ...],
) -> dict[int, ModelContextEvent]:
    current_keys = [_canonical_json(item.to_payload()) for item in current.items]
    desired_keys = [_canonical_json(item.to_payload()) for item in desired]
    matcher = SequenceMatcher(a=current_keys, b=desired_keys, autojunk=False)
    reused: dict[int, ModelContextEvent] = {}
    for block in matcher.get_matching_blocks():
        for offset in range(block.size):
            reused[block.b + offset] = current.events[block.a + offset]
    return reused


def _is_prefix(
    current: tuple[ModelContextItem, ...],
    desired: tuple[ModelContextItem, ...],
) -> bool:
    return _item_payloads(desired[: len(current)]) == _item_payloads(current)


def _item_payloads(items: Iterable[ModelContextItem]) -> list[dict[str, Any]]:
    return [item.to_payload() for item in items]


def _boundary_from_row(row: ChatRow) -> ModelContextBoundary:
    return ModelContextBoundary(
        boundary_id=str(row["boundary_id"]),
        session_id=str(row["session_id"]),
        generation=int(row["generation"]),
        boundary_no=int(row["boundary_no"]),
        surface_revision=int(row["surface_revision"]),
        epoch_id=str(row["epoch_id"]),
        boundary_kind=str(row["boundary_kind"]),
        turn_id=str(row["turn_id"]) if row["turn_id"] is not None else None,
        run_id=str(row["run_id"]) if row["run_id"] is not None else None,
        step_index=int(row["step_index"]) if row["step_index"] is not None else None,
        request_options=json.loads(str(row["request_options_json"])),
        created_at_ms=int(row["created_at_ms"]),
    )


def _require_identifier(value: str, label: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise ValueError(f"{label} is required")
    return normalized


def _normalize_optional_identifier(value: str | None) -> str | None:
    normalized = str(value or "").strip()
    return normalized or None


def _check_revision(expected: int | None, actual: int) -> None:
    if expected is not None and expected != actual:
        raise ModelContextRevisionConflictError(
            f"Model-context revision conflict: expected {expected}, found {actual}"
        )


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _content_hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def write_revision(
    db: AsyncChatConnection,
    *,
    session_id: str,
    head: _HeadState,
    current: ModelContextSnapshot,
    items: tuple[ModelContextItem, ...],
    operation: str,
    turn_id: str | None,
    run_id: str | None,
    step_index: int | None,
    accept: bool,
    created_at_ms: int | None = None,
) -> ModelContextSnapshot:
    timestamp = created_at_ms if created_at_ms is not None else now_wall_ms()
    revision = head.revision + 1
    next_sequence_no = head.last_sequence_no
    reused = _matching_event_sequences(current, items)
    events: list[ModelContextEvent] = []
    for position, item in enumerate(items):
        existing = reused.get(position)
        if existing is None:
            next_sequence_no += 1
            existing = ModelContextEvent(
                event_id=uuid4().hex,
                session_id=session_id,
                generation=head.generation,
                sequence_no=next_sequence_no,
                operation=operation,
                item=item,
                turn_id=turn_id,
                run_id=run_id,
                step_index=step_index,
                created_at_ms=timestamp,
            )
            await _insert_event(db, event=existing)
        events.append(existing)
        await db.execute(
            """
            INSERT INTO chat_model_context_surface_nodes(
                session_id, generation, revision, position, event_sequence_no
            )
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                session_id,
                head.generation,
                revision,
                position,
                existing.sequence_no,
            ),
        )
    accepted_revision = revision if accept else head.accepted_revision
    await db.execute(
        """
        INSERT INTO chat_model_context_revisions(
            session_id, generation, revision, parent_revision,
            branch_kind, run_id, item_count, created_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            session_id,
            head.generation,
            revision,
            current.revision,
            "accepted" if accept else "working",
            run_id,
            len(items),
            timestamp,
        ),
    )
    cursor = await db.execute(
        statement("""
        UPDATE chat_model_context_heads
        SET revision = ?, accepted_revision = ?, last_sequence_no = ?, updated_at_ms = ?
        WHERE session_id = ? COLLATE NOCASE AND generation = ? AND revision = ?
        """, mysql="""
        UPDATE chat_model_context_heads
        SET revision = ?, accepted_revision = ?, last_sequence_no = ?, updated_at_ms = ?
        WHERE {fold0} = {fold1} AND generation = ? AND revision = ?
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (
            revision,
            accepted_revision,
            next_sequence_no,
            timestamp,
            session_id,
            head.generation,
            head.revision,
        ),
    )
    if cursor.rowcount != 1:
        raise ModelContextRevisionConflictError(
            "Model-context head changed while writing a new revision"
        )
    return ModelContextSnapshot(
        session_id=session_id,
        generation=head.generation,
        revision=revision,
        accepted_revision=accepted_revision,
        run_id=None if accept else run_id,
        events=tuple(events),
    )


async def record_boundary(
    db: AsyncChatConnection,
    *,
    session_id: str,
    surface_revision: int,
    system_prompt: str,
    tools: list[dict[str, Any]],
    boundary_kind: str,
    turn_id: str | None,
    run_id: str | None,
    step_index: int | None,
    request_options: Mapping[str, Any] | None,
) -> ModelContextBoundary:
    normalized_kind = str(boundary_kind or "").strip()
    if not normalized_kind:
        raise ValueError("Model-context boundary kind is required")
    head = await ensure_head(db, session_id=session_id)
    if surface_revision < 0 or surface_revision > head.revision:
        raise ModelContextRevisionConflictError(
            f"Unknown model-context revision: {surface_revision}"
        )
    if surface_revision > 0:
        cursor = await db.execute(
            statement("""
            SELECT 1 FROM chat_model_context_revisions
            WHERE session_id = ? COLLATE NOCASE AND generation = ? AND revision = ?
            """, mysql="""
            SELECT 1 FROM chat_model_context_revisions
            WHERE {fold0} = {fold1} AND generation = ? AND revision = ?
            """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
            (session_id, head.generation, surface_revision),
        )
        if await cursor.fetchone() is None:
            raise ModelContextRevisionConflictError(
                f"Unknown model-context revision: {surface_revision}"
            )
    normalized_system_prompt = str(system_prompt or "")
    normalized_tools = [dict(tool) for tool in tools]
    tools_json = _canonical_json(normalized_tools)
    system_hash = _content_hash(normalized_system_prompt)
    tools_hash = _content_hash(tools_json)
    timestamp = now_wall_ms()
    epoch_id = uuid4().hex
    await db.execute(
        statement("""
        INSERT OR IGNORE INTO chat_model_context_epochs(
            epoch_id, session_id, generation, system_hash, system_prompt,
            tools_hash, tools_json, created_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, mysql="""
        INSERT IGNORE INTO chat_model_context_epochs(
            epoch_id, session_id, generation, system_hash, system_prompt,
            tools_hash, tools_json, created_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """),
        (
            epoch_id,
            session_id,
            head.generation,
            system_hash,
            normalized_system_prompt,
            tools_hash,
            tools_json,
            timestamp,
        ),
    )
    cursor = await db.execute(
        statement("""
        SELECT epoch_id FROM chat_model_context_epochs
        WHERE session_id = ? COLLATE NOCASE AND generation = ?
          AND system_hash = ? AND tools_hash = ?
        """, mysql="""
        SELECT epoch_id FROM chat_model_context_epochs
        WHERE {fold0} = {fold1} AND generation = ?
          AND system_hash = ? AND tools_hash = ?
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (session_id, head.generation, system_hash, tools_hash),
    )
    epoch_row = await cursor.fetchone()
    if epoch_row is None:  # pragma: no cover - transaction invariant
        raise RuntimeError("Model-context epoch insert was not observable")
    epoch_id = str(epoch_row["epoch_id"])
    cursor = await db.execute(
        statement("""
        SELECT COALESCE(MAX(boundary_no), 0) + 1
        FROM chat_model_context_boundaries
        WHERE session_id = ? COLLATE NOCASE AND generation = ?
        """, mysql="""
        SELECT COALESCE(MAX(boundary_no), 0) + 1
        FROM chat_model_context_boundaries
        WHERE {fold0} = {fold1} AND generation = ?
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (session_id, head.generation),
    )
    row = await cursor.fetchone()
    boundary_no = int(row[0] if row is not None else 1)
    boundary_id = uuid4().hex
    options = dict(request_options or {})
    await db.execute(
        """
        INSERT INTO chat_model_context_boundaries(
            boundary_id, session_id, generation, boundary_no,
            surface_revision, epoch_id, boundary_kind, turn_id, run_id,
            step_index, request_options_json, created_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            boundary_id,
            session_id,
            head.generation,
            boundary_no,
            surface_revision,
            epoch_id,
            normalized_kind,
            turn_id,
            run_id,
            step_index,
            _canonical_json(options),
            timestamp,
        ),
    )
    return ModelContextBoundary(
        boundary_id=boundary_id,
        session_id=session_id,
        generation=head.generation,
        boundary_no=boundary_no,
        surface_revision=surface_revision,
        epoch_id=epoch_id,
        boundary_kind=normalized_kind,
        turn_id=turn_id,
        run_id=run_id,
        step_index=step_index,
        request_options=options,
        created_at_ms=timestamp,
    )


async def ensure_head(
    db: AsyncChatConnection,
    *,
    session_id: str,
) -> _HeadState:
    existing = await load_head(db, session_id=session_id)
    if existing is not None:
        return existing
    timestamp = now_wall_ms()
    await db.execute(
        """
        INSERT INTO chat_model_context_heads(
            session_id, generation, revision, accepted_revision,
            last_sequence_no, updated_at_ms
        )
        VALUES (?, 1, 0, 0, 0, ?)
        """,
        (session_id, timestamp),
    )
    return _HeadState(1, 0, 0, 0)


async def load_head(
    db: AsyncChatConnection,
    *,
    session_id: str,
) -> _HeadState | None:
    cursor = await db.execute(
        statement("""
        SELECT generation, revision, accepted_revision, last_sequence_no
        FROM chat_model_context_heads
        WHERE session_id = ? COLLATE NOCASE
        """, mysql="""
        SELECT generation, revision, accepted_revision, last_sequence_no
        FROM chat_model_context_heads
        WHERE {fold0} = {fold1}
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (session_id,),
    )
    row = await cursor.fetchone()
    if row is None:
        return None
    return _HeadState(
        generation=int(row["generation"]),
        revision=int(row["revision"]),
        accepted_revision=int(row["accepted_revision"]),
        last_sequence_no=int(row["last_sequence_no"]),
    )


async def load_run_head(
    db: AsyncChatConnection,
    *,
    session_id: str,
    run_id: str,
) -> ChatRow | None:
    cursor = await db.execute(
        statement("""
        SELECT * FROM chat_model_context_run_heads
        WHERE session_id = ? COLLATE NOCASE AND run_id = ?
        """, mysql="""
        SELECT * FROM chat_model_context_run_heads
        WHERE {fold0} = {fold1} AND run_id = ?
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (session_id, run_id),
    )
    return await cursor.fetchone()


async def _insert_event(
    db: AsyncChatConnection,
    *,
    event: ModelContextEvent,
) -> None:
    await db.execute(
        """
        INSERT INTO chat_model_context_events(
            event_id, session_id, generation, sequence_no, operation,
            item_kind, item_json, turn_id, run_id, step_index, created_at_ms
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event.event_id,
            event.session_id,
            event.generation,
            event.sequence_no,
            event.operation,
            event.item.kind.value,
            json.dumps(
                event.item.to_payload(),
                ensure_ascii=False,
                separators=(",", ":"),
            ),
            event.turn_id,
            event.run_id,
            event.step_index,
            event.created_at_ms,
        ),
    )


async def load_context(
    db: AsyncChatConnection,
    *,
    session_id: str,
    run_id: str | None = None,
    revision: int | None = None,
) -> ModelContextSnapshot:
    head = await load_head(db, session_id=session_id)
    if head is None:
        return ModelContextSnapshot(
            session_id=session_id,
            generation=1,
            revision=0,
            accepted_revision=0,
        )
    resolved_run_id: str | None = None
    if revision is None and run_id is not None:
        run_head = await load_run_head(
            db,
            session_id=session_id,
            run_id=run_id,
        )
        if run_head is not None and str(run_head["status"]) == "active":
            revision = int(run_head["working_revision"])
            resolved_run_id = run_id
    if revision is None:
        revision = head.accepted_revision
    if revision > head.revision:
        raise KeyError(f"Unknown model-context revision: {revision}")
    return await load_revision(
        db,
        session_id=session_id,
        head=head,
        revision=revision,
        run_id=resolved_run_id,
    )


async def load_revision(
    db: AsyncChatConnection,
    *,
    session_id: str,
    head: _HeadState,
    revision: int,
    run_id: str | None = None,
) -> ModelContextSnapshot:
    if revision == 0:
        return ModelContextSnapshot(
            session_id=session_id,
            generation=head.generation,
            revision=0,
            accepted_revision=head.accepted_revision,
            run_id=run_id,
        )
    cursor = await db.execute(
        statement("""
        SELECT item_count FROM chat_model_context_revisions
        WHERE session_id = ? COLLATE NOCASE AND generation = ? AND revision = ?
        """, mysql="""
        SELECT item_count FROM chat_model_context_revisions
        WHERE {fold0} = {fold1} AND generation = ? AND revision = ?
        """, fold0=mysql_ascii_lower('session_id'), fold1=mysql_ascii_lower('?')),
        (session_id, head.generation, revision),
    )
    revision_row = await cursor.fetchone()
    if revision_row is None:
        raise KeyError(f"Unknown model-context revision: {revision}")
    cursor = await db.execute(
        statement("""
        SELECT events.event_id, events.sequence_no, events.operation,
               events.item_json, events.turn_id, events.run_id,
               events.step_index, events.created_at_ms
        FROM chat_model_context_surface_nodes AS nodes
        JOIN chat_model_context_events AS events
          ON events.session_id = nodes.session_id
         AND events.generation = nodes.generation
         AND events.sequence_no = nodes.event_sequence_no
        WHERE nodes.session_id = ? COLLATE NOCASE
          AND nodes.generation = ? AND nodes.revision = ?
        ORDER BY nodes.position ASC
        """, mysql="""
        SELECT events.event_id, events.sequence_no, events.operation,
               events.item_json, events.turn_id, events.run_id,
               events.step_index, events.created_at_ms
        FROM chat_model_context_surface_nodes AS nodes
        JOIN chat_model_context_events AS events
          ON events.session_id = nodes.session_id
         AND events.generation = nodes.generation
         AND events.sequence_no = nodes.event_sequence_no
        WHERE {fold0} = {fold1}
          AND nodes.generation = ? AND nodes.revision = ?
        ORDER BY nodes.position ASC
        """, fold0=mysql_ascii_lower('nodes.session_id'), fold1=mysql_ascii_lower('?')),
        (session_id, head.generation, revision),
    )
    rows = await cursor.fetchall()
    if not rows and int(revision_row["item_count"]) != 0:
        raise RuntimeError(f"Incomplete model-context revision: {revision}")
    events = tuple(
        ModelContextEvent(
            event_id=str(row["event_id"]),
            session_id=session_id,
            generation=head.generation,
            sequence_no=int(row["sequence_no"]),
            operation=str(row["operation"]),
            item=ModelContextItem.from_payload(json.loads(str(row["item_json"]))),
            turn_id=str(row["turn_id"]) if row["turn_id"] is not None else None,
            run_id=str(row["run_id"]) if row["run_id"] is not None else None,
            step_index=int(row["step_index"]) if row["step_index"] is not None else None,
            created_at_ms=int(row["created_at_ms"]),
        )
        for row in rows
    )
    return ModelContextSnapshot(
        session_id=session_id,
        generation=head.generation,
        revision=revision,
        accepted_revision=head.accepted_revision,
        run_id=run_id,
        events=events,
    )
