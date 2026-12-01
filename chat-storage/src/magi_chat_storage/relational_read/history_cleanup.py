"""History cleanup snapshots, deletion fences and completion transactions."""

from __future__ import annotations
from magi_plugin_sdk.storage_models.chat_cleanup import ChatCleanupPlan
from magi_chat_storage.retired_turns import retire_turns
from magi_chat_storage.statements import statement
from magi_chat_storage.relational import ChatReadConnection
from dataclasses import dataclass
from magi_plugin_sdk.storage_models.chat_artifacts import CodeAgentDelegationReference
from magi_chat_storage.relational_read.asset_ownership import assert_unambiguous_session_asset_scope, unshared_asset_references
from magi_chat_storage.relational_read.deletion_phases import DELETION_MESSAGE_IDS_TABLE, DELETION_TURN_IDS_TABLE, delete_code_delegation_artifact_records, delete_session_model_context, delete_scoped_asset_references, delete_scoped_code_delegation_references, delete_scoped_message_tombstones, redact_scoped_messages, replace_deletion_scope
from magi_chat_storage.relational_read.code_delegation_ownership import unshared_code_delegation_references
from magi_chat_storage.relational_read.schema import CHAT_CLEARED_MESSAGE_SCOPES_TABLE, CHAT_CONTEXT_SUMMARIES_TABLE, CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE, CHAT_MESSAGES_TABLE, CHAT_RUN_CONSUMED_EVENTS_TABLE, CHAT_SESSIONS_TABLE, CHAT_TURNS_TABLE, CHAT_USER_TURN_DELIVERY_TABLE

from .cleanup_access import CleanupReadAccess


@dataclass(slots=True)
class _HistoryDeletionSnapshot:
    message_ids: list[str]
    removable_turn_ids: list[str]
    asset_references: list[tuple[str, str]]
    code_delegation_references: list[CodeAgentDelegationReference]
    delete_entire_session: bool


def _resolve_history_deletion_snapshot(
    *,
    host: CleanupReadAccess,
    conn: ChatReadConnection,
    user_id: str,
    session_id: str,
    requested_message_ids: list[str],
    requested_turn_ids: list[str],
) -> _HistoryDeletionSnapshot | None:
    session = conn.execute(
        statement("""
        SELECT 1
        FROM {part0}
        WHERE user_id = ? AND session_id = ? AND deleted_at_ms IS NULL
        LIMIT 1
        """, part0=CHAT_SESSIONS_TABLE),
        (user_id, session_id),
    ).fetchone()
    if session is None:
        return None
    assert_unambiguous_session_asset_scope(conn, session_id=session_id)

    current_message_rows = conn.execute(
        statement("""
        SELECT message_id, turn_id
        FROM {part0}
        WHERE user_id = ? AND session_id = ?
        """, part0=CHAT_MESSAGES_TABLE),
        (user_id, session_id),
    ).fetchall()
    requested_message_id_set = set(requested_message_ids)
    target_message_ids = [
        str(row["message_id"] or "").strip()
        for row in current_message_rows
        if str(row["message_id"] or "").strip() in requested_message_id_set
    ]
    target_message_id_set = set(target_message_ids)
    survivor_rows = [
        row
        for row in current_message_rows
        if str(row["message_id"] or "").strip() not in target_message_id_set
    ]
    survivor_turn_ids = {
        str(row["turn_id"] or "").strip()
        for row in survivor_rows
        if str(row["turn_id"] or "").strip()
    }
    current_turn_ids = {
        str(row["turn_id"] or "").strip()
        for row in conn.execute(
            statement("""
            SELECT turn_id
            FROM {part0}
            WHERE user_id = ? AND session_id = ?
            """, part0=CHAT_TURNS_TABLE),
            (user_id, session_id),
        ).fetchall()
        if str(row["turn_id"] or "").strip()
    }
    target_turn_ids = current_turn_ids.intersection(requested_turn_ids)
    removable_turn_ids = sorted(target_turn_ids - survivor_turn_ids)

    delete_entire_session = not survivor_rows
    candidate_asset_references = host._list_chat_snapshot_asset_references(
        session_id=session_id,
        turn_ids=removable_turn_ids,
        delete_entire_session=delete_entire_session,
    )
    if (
        not target_message_ids
        and not target_turn_ids
        and not candidate_asset_references
    ):
        return None
    return _HistoryDeletionSnapshot(
        message_ids=target_message_ids,
        removable_turn_ids=removable_turn_ids,
        asset_references=unshared_asset_references(
            conn,
            message_ids=target_message_ids,
            candidate_asset_references=candidate_asset_references,
        ),
        code_delegation_references=unshared_code_delegation_references(
            conn,
            message_ids=target_message_ids,
            turn_ids=removable_turn_ids,
        ),
        delete_entire_session=delete_entire_session,
    )


class HistoryCleanup:
    def __init__(self, reader: CleanupReadAccess) -> None:
        self._reader = reader

    def prepare_message_cleanup(
        self,
        user_id: str,
        session_id: str,
        message_id: str,
    ) -> ChatCleanupPlan | None:
        """Irreversibly remove chat-owned copies of one governed message."""

        host = self._reader
        normalized_user_id = str(user_id or "").strip()
        normalized_session_id = str(session_id or "").strip()
        normalized_message_id = str(message_id or "").strip()
        if not normalized_user_id or not normalized_session_id or not normalized_message_id:
            raise ValueError("User ID, session ID, and message ID are required")
        if not host.database.is_present():
            return None

        conn = host._get_conn()
        conn.begin_write()
        try:
            target = conn.execute(
                statement("""
                SELECT turn_id, role, is_visible
                FROM {part0}
                WHERE user_id = ? AND session_id = ? AND message_id = ?
                LIMIT 1
                """, part0=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id, normalized_message_id),
            ).fetchone()
            if target is None:
                conn.rollback()
                return None
            assert_unambiguous_session_asset_scope(
                conn,
                session_id=normalized_session_id,
            )
            turn_id = str(target["turn_id"] or "").strip()
            is_user_message = str(target["role"] or "").strip().lower() == "user"
            if is_user_message and turn_id:
                retire_turns(conn, [turn_id])
            was_visible = bool(target["is_visible"])
            asset_references = unshared_asset_references(
                conn,
                message_ids=[normalized_message_id],
            )
            code_delegation_references = (
                unshared_code_delegation_references(
                    conn,
                    message_ids=[normalized_message_id],
                    turn_ids=[turn_id] if is_user_message and turn_id else [],
                )
            )
            replace_deletion_scope(
                conn,
                message_ids=[normalized_message_id],
                turn_ids=[turn_id] if turn_id else [],
            )
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    session_id,
                    message_id,
                    cleared_at_ms
                )
                VALUES (
                    ?,
                    ?,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                )
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    session_id,
                    message_id,
                    cleared_at_ms
                )
                VALUES (
                    ?,
                    ?,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                )
                """, part0=CHAT_CLEARED_MESSAGE_SCOPES_TABLE),
                (normalized_session_id, normalized_message_id),
            )
            # Commit the user-visible redaction before touching files. Asset
            # references stay private in the database as an exact retry ledger.
            redact_scoped_messages(
                conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
            )
            delete_session_model_context(
                conn,
                session_id=normalized_session_id,
            )
            if turn_id and is_user_message:
                conn.execute(
                    statement("""DELETE FROM {part0} WHERE turn_id = ?""", part0=CHAT_USER_TURN_DELIVERY_TABLE),
                    (turn_id,),
                )
            conn.execute(
                statement("""
                DELETE FROM {part0}
                WHERE session_id = ? AND message_id = ?
                """, part0=CHAT_RUN_CONSUMED_EVENTS_TABLE),
                (normalized_session_id, normalized_message_id),
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_CONTEXT_SUMMARIES_TABLE),
                (normalized_session_id,),
            )
            if turn_id:
                conn.execute(
                    statement("""DELETE FROM {part0} WHERE turn_id = ?""", part0=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE),
                    (turn_id,),
                )
            latest_user_message = conn.execute(
                statement("""
                SELECT content_text, created_at_ms
                FROM {part0}
                WHERE user_id = ? AND session_id = ?
                  AND role = 'user' AND message_kind = 'user_text'
                  AND is_visible = 1
                ORDER BY created_at_ms DESC, sequence_no DESC, message_id DESC
                LIMIT 1
                """, part0=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            message_count_row = conn.execute(
                statement("""
                SELECT COUNT(*) AS total
                FROM {part0}
                WHERE user_id = ? AND session_id = ?
                  AND role = 'user' AND message_kind = 'user_text'
                  AND is_visible = 1
                """, part0=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            preview = (
                str(latest_user_message["content_text"] or "").strip()[:120]
                if latest_user_message is not None
                else ""
            )
            last_message_at_ms = (
                int(latest_user_message["created_at_ms"])
                if latest_user_message is not None
                else None
            )
            if message_count_row is None:
                raise RuntimeError("Chat count query returned no aggregate")
            message_count = int(message_count_row["total"] or 0)
            conn.execute(
                statement("""
                UPDATE {part0}
                SET summary = '',
                    updated_at_ms = CAST(strftime('%s', 'now') AS INTEGER) * 1000,
                    last_message_at_ms = ?,
                    last_user_message_at_ms = ?,
                    last_message_preview = ?,
                    last_user_message_preview = ?,
                    message_count = ?,
                    history_version = history_version + ?
                WHERE user_id = ? AND session_id = ? AND deleted_at_ms IS NULL
                """, mysql="""
                UPDATE {part0}
                SET summary = '',
                    updated_at_ms = CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000,
                    last_message_at_ms = ?,
                    last_user_message_at_ms = ?,
                    last_message_preview = ?,
                    last_user_message_preview = ?,
                    message_count = ?,
                    history_version = history_version + ?
                WHERE user_id = ? AND session_id = ? AND deleted_at_ms IS NULL
                """, part0=CHAT_SESSIONS_TABLE),
                (
                    last_message_at_ms,
                    last_message_at_ms,
                    preview,
                    preview,
                    message_count,
                    1 if was_visible else 0,
                    normalized_user_id,
                    normalized_session_id,
                ),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

        return ChatCleanupPlan("message", normalized_user_id, normalized_session_id, [normalized_message_id], [turn_id] if turn_id else [], [turn_id] if turn_id and is_user_message else [], asset_references=asset_references, code_references=code_delegation_references)

    def finish_message_cleanup(self, plan: ChatCleanupPlan) -> None:
        normalized_user_id, normalized_session_id = plan.user_id, plan.session_id
        normalized_message_id = plan.message_ids[0]
        code_delegation_references = plan.code_references
        conn = self._reader._get_conn()
        conn.begin_write()
        try:
            replace_deletion_scope(conn, message_ids=[normalized_message_id])
            delete_scoped_asset_references(conn)
            delete_scoped_code_delegation_references(conn)
            delete_code_delegation_artifact_records(
                conn,
                references=code_delegation_references,
            )
            delete_scoped_message_tombstones(
                conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def history_cleanup_scope(self, user_id: str, session_id: str) -> tuple[list[str], list[str]]:
        """Clear the current transcript through the snapshot-safe finalizer."""

        host = self._reader
        if not host.database.is_present():
            return [], []
        conn = host._get_conn()
        message_rows = conn.execute(
            statement("""
            SELECT message_id
            FROM {part0}
            WHERE user_id = ? AND session_id = ?
            """, part0=CHAT_MESSAGES_TABLE),
            (user_id, session_id),
        ).fetchall()
        turn_rows = conn.execute(
            statement("""
            SELECT turn_id
            FROM {part0}
            WHERE user_id = ? AND session_id = ?
            """, part0=CHAT_TURNS_TABLE),
            (user_id, session_id),
        ).fetchall()
        return ([str(row["message_id"]) for row in message_rows],
                [str(row["turn_id"]) for row in turn_rows])

    def prepare_history_cleanup(
        self,
        user_id: str,
        session_id: str,
        message_ids: list[str],
        turn_ids: list[str],
    ) -> ChatCleanupPlan | None:
        """Physically remove one immutable transcript snapshot.

        New turns written after an interrupted clear are preserved. The method
        is idempotent so startup recovery can repeat it after any partial file,
        trace, or database cleanup.
        """

        host = self._reader
        normalized_user_id = str(user_id or "").strip()
        normalized_session_id = str(session_id or "").strip()
        if not normalized_user_id or not normalized_session_id:
            raise ValueError("User ID and session ID are required")
        normalized_message_ids = sorted(
            {
                str(message_id or "").strip()
                for message_id in message_ids
                if str(message_id or "").strip()
            }
        )
        normalized_turn_ids = sorted(
            {str(turn_id or "").strip() for turn_id in turn_ids if str(turn_id or "").strip()}
        )
        if not host.database.is_present():
            return None

        conn = host._get_conn()
        conn.begin_write()
        try:
            snapshot = _resolve_history_deletion_snapshot(
                host=host,
                conn=conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
                requested_message_ids=normalized_message_ids,
                requested_turn_ids=normalized_turn_ids,
            )
            if snapshot is None:
                deleted_context_rows = delete_session_model_context(
                    conn,
                    session_id=normalized_session_id,
                )
                if deleted_context_rows:
                    conn.commit()
                else:
                    conn.rollback()
                return None
            replace_deletion_scope(
                conn,
                message_ids=snapshot.message_ids,
                turn_ids=snapshot.removable_turn_ids,
            )
            retire_turns(conn, snapshot.removable_turn_ids)
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    session_id,
                    message_id,
                    cleared_at_ms
                )
                SELECT
                    ?,
                    item_id,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                FROM {part1}
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    session_id,
                    message_id,
                    cleared_at_ms
                )
                SELECT
                    ?,
                    item_id,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                FROM {part1}
                """, part0=CHAT_CLEARED_MESSAGE_SCOPES_TABLE, part1=DELETION_MESSAGE_IDS_TABLE),
                (normalized_session_id,),
            )
            visible_target = conn.execute(
                statement("""
                SELECT 1
                FROM {part0}
                WHERE user_id = ?
                  AND session_id = ?
                  AND is_visible = 1
                  AND message_id IN (
                      SELECT item_id FROM {part1}
                  )
                LIMIT 1
                """, part0=CHAT_MESSAGES_TABLE, part1=DELETION_MESSAGE_IDS_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            # First make the transcript and attachment metadata inaccessible.
            # Private asset-reference rows remain as a durable exact retry ledger
            # until strict filesystem cleanup has completed.
            redact_scoped_messages(
                conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
            )
            delete_session_model_context(
                conn,
                session_id=normalized_session_id,
            )
            if snapshot.delete_entire_session:
                conn.execute(
                    statement("""
                    DELETE FROM {part0}
                    WHERE session_id = ?
                    """, part0=CHAT_RUN_CONSUMED_EVENTS_TABLE),
                    (normalized_session_id,),
                )
            else:
                conn.execute(
                    statement("""
                    DELETE FROM {part0}
                    WHERE session_id = ?
                      AND message_id IN (
                          SELECT item_id FROM {part1}
                      )
                    """, part0=CHAT_RUN_CONSUMED_EVENTS_TABLE, part1=DELETION_MESSAGE_IDS_TABLE),
                    (normalized_session_id,),
                )
            conn.execute(statement("""
                DELETE FROM {part0}
                WHERE turn_id IN (
                    SELECT item_id FROM {part1}
                )
                """, part0=CHAT_USER_TURN_DELIVERY_TABLE, part1=DELETION_TURN_IDS_TABLE))
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_CONTEXT_SUMMARIES_TABLE),
                (normalized_session_id,),
            )
            conn.execute(
                statement("""
                DELETE FROM {part0}
                WHERE turn_id IN (
                    SELECT item_id FROM {part1}
                )
                """, part0=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE, part1=DELETION_TURN_IDS_TABLE)
            )
            latest_user_message = conn.execute(
                statement("""
                SELECT content_text, created_at_ms
                FROM {part0}
                WHERE user_id = ? AND session_id = ?
                  AND role = 'user' AND message_kind = 'user_text'
                  AND is_visible = 1
                ORDER BY created_at_ms DESC, sequence_no DESC, message_id DESC
                LIMIT 1
                """, part0=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            message_count_row = conn.execute(
                statement("""
                SELECT COUNT(*) AS total
                FROM {part0}
                WHERE user_id = ? AND session_id = ?
                  AND role = 'user' AND message_kind = 'user_text'
                  AND is_visible = 1
                """, part0=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            preview = (
                str(latest_user_message["content_text"] or "").strip()[:120]
                if latest_user_message is not None
                else ""
            )
            last_message_at_ms = (
                int(latest_user_message["created_at_ms"])
                if latest_user_message is not None
                else None
            )
            if message_count_row is None:
                raise RuntimeError("Chat count query returned no aggregate")
            message_count = int(message_count_row["total"] or 0)
            conn.execute(
                statement("""
                UPDATE {part0}
                SET summary = '',
                    updated_at_ms = CAST(strftime('%s', 'now') AS INTEGER) * 1000,
                    last_message_at_ms = ?,
                    last_user_message_at_ms = ?,
                    last_message_preview = ?,
                    last_user_message_preview = ?,
                    message_count = ?,
                    history_version = history_version + ?
                WHERE user_id = ?
                  AND session_id = ?
                  AND deleted_at_ms IS NULL
                """, mysql="""
                UPDATE {part0}
                SET summary = '',
                    updated_at_ms = CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000,
                    last_message_at_ms = ?,
                    last_user_message_at_ms = ?,
                    last_message_preview = ?,
                    last_user_message_preview = ?,
                    message_count = ?,
                    history_version = history_version + ?
                WHERE user_id = ?
                  AND session_id = ?
                  AND deleted_at_ms IS NULL
                """, part0=CHAT_SESSIONS_TABLE),
                (
                    last_message_at_ms,
                    last_message_at_ms,
                    preview,
                    preview,
                    message_count,
                    1 if visible_target is not None else 0,
                    normalized_user_id,
                    normalized_session_id,
                ),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

        return ChatCleanupPlan("history", normalized_user_id, normalized_session_id, snapshot.message_ids, snapshot.removable_turn_ids, snapshot.removable_turn_ids, snapshot.delete_entire_session, snapshot.asset_references, snapshot.code_delegation_references)

    def finish_history_cleanup(self, plan: ChatCleanupPlan) -> None:
        normalized_user_id, normalized_session_id = plan.user_id, plan.session_id
        conn = self._reader._get_conn()
        conn.begin_write()
        try:
            replace_deletion_scope(
                conn,
                message_ids=plan.message_ids,
                turn_ids=plan.turn_ids,
            )
            delete_scoped_asset_references(conn)
            delete_scoped_code_delegation_references(conn)
            delete_code_delegation_artifact_records(
                conn,
                references=plan.code_references,
            )
            delete_scoped_message_tombstones(
                conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
            )
            conn.execute(
                statement("""
                DELETE FROM {part0} AS target
                WHERE target.user_id = ?
                  AND target.session_id = ?
                  AND target.turn_id IN (
                      SELECT item_id FROM {part1}
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM {part2} AS message
                      WHERE message.turn_id = target.turn_id
                  )
                """, mysql="""
                DELETE target FROM {part0} AS target
                WHERE target.user_id = ?
                  AND target.session_id = ?
                  AND target.turn_id IN (
                      SELECT item_id FROM {part1}
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM {part2} AS message
                      WHERE message.turn_id = target.turn_id
                  )
                """, part0=CHAT_TURNS_TABLE, part1=DELETION_TURN_IDS_TABLE, part2=CHAT_MESSAGES_TABLE),
                (normalized_user_id, normalized_session_id),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
