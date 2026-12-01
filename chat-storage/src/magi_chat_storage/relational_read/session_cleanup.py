"""Session cleanup snapshots, deletion fences and completion transactions."""

from __future__ import annotations
from magi_plugin_sdk.storage_models.chat_cleanup import ChatCleanupPlan
from magi_chat_storage.retired_turns import retire_turns
from magi_chat_storage.statements import statement
from magi_plugin_sdk.storage_models.chat_artifacts import WorkspaceSessionArtifactReference
from magi_chat_storage.relational_read.asset_ownership import assert_unambiguous_session_asset_scope, unshared_asset_references
from magi_chat_storage.relational_read.deletion_phases import DELETION_TURN_IDS_TABLE, REDACT_MESSAGES_SQL, TOMBSTONE_SESSIONS_SQL, delete_code_delegation_artifact_records, delete_all_model_context, delete_session_model_context, delete_scoped_asset_references, delete_scoped_code_delegation_references, delete_scoped_message_tombstones, redact_scoped_messages, replace_deletion_scope
from magi_chat_storage.relational_read.code_delegation_ownership import unshared_code_delegation_references
from magi_chat_storage.relational_read.schema import CHAT_ASSISTANT_MEMORY_OUTBOX_TABLE, CHAT_ATTACHMENTS_TABLE, CHAT_CODE_DELEGATION_ARTIFACTS_TABLE, CHAT_CLEARED_SESSION_SCOPES_TABLE, CHAT_CLEARED_MESSAGE_SCOPES_TABLE, CHAT_CONTEXT_SUMMARIES_TABLE, CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE, CHAT_GLOBAL_CLEAR_INTENT_TABLE, CHAT_MESSAGE_ASSET_REFS_TABLE, CHAT_MESSAGE_CODE_DELEGATION_REFS_TABLE, CHAT_MESSAGES_TABLE, CHAT_MODEL_CONTEXT_BOUNDARIES_TABLE, CHAT_MODEL_CONTEXT_EPOCHS_TABLE, CHAT_MODEL_CONTEXT_EVENTS_TABLE, CHAT_MODEL_CONTEXT_HEADS_TABLE, CHAT_MODEL_CONTEXT_REVISIONS_TABLE, CHAT_MODEL_CONTEXT_RUN_HEADS_TABLE, CHAT_MODEL_CONTEXT_SURFACE_NODES_TABLE, CHAT_RUN_CONSUMED_EVENTS_TABLE, CHAT_SESSION_CREATION_REQUESTS_TABLE, CHAT_SESSIONS_TABLE, CHAT_TURNS_TABLE, CHAT_USER_TURN_DELIVERY_TABLE, CHAT_WORKSPACE_SESSION_CLEANUP_TABLE

from .cleanup_access import CleanupReadAccess


class SessionCleanup:
    def __init__(self, reader: CleanupReadAccess) -> None:
        self._reader = reader

    def prepare_session_cleanup(self, user_id: str, session_id: str) -> ChatCleanupPlan | None:
        host = self._reader
        normalized_user_id = str(user_id).strip()
        normalized_session_id = str(session_id).strip()
        if not normalized_user_id or not normalized_session_id:
            raise ValueError("User ID and session ID are required")

        conn = host._get_conn()
        conn.begin_write()
        try:
            existing = conn.execute(
                statement("""
                SELECT deleted_at_ms
                FROM {part0}
                WHERE user_id = ? AND session_id = ?
                LIMIT 1
                """, part0=CHAT_SESSIONS_TABLE),
                (normalized_user_id, normalized_session_id),
            ).fetchone()
            if existing is None:
                conn.rollback()
                return None
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    session_id,
                    cleared_at_ms
                ) VALUES (
                    ?,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                )
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    session_id,
                    cleared_at_ms
                ) VALUES (
                    ?,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                )
                """, part0=CHAT_CLEARED_SESSION_SCOPES_TABLE),
                (normalized_session_id,),
            )
            assert_unambiguous_session_asset_scope(
                conn,
                session_id=normalized_session_id,
            )
            message_ids = [
                str(row["message_id"])
                for row in conn.execute(
                    statement("""
                    SELECT message_id
                    FROM {part0}
                    WHERE user_id = ? AND session_id = ?
                    """, part0=CHAT_MESSAGES_TABLE),
                    (normalized_user_id, normalized_session_id),
                ).fetchall()
            ]
            turn_ids = [
                str(row["turn_id"])
                for row in conn.execute(
                    statement("""
                    SELECT turn_id
                    FROM {part0}
                    WHERE user_id = ? AND session_id = ?
                    """, part0=CHAT_TURNS_TABLE),
                    (normalized_user_id, normalized_session_id),
                ).fetchall()
            ]
            candidate_asset_references = host._list_chat_snapshot_asset_references(
                session_id=normalized_session_id,
                turn_ids=turn_ids,
                delete_entire_session=True,
            )
            asset_references = unshared_asset_references(
                conn,
                message_ids=message_ids,
                candidate_asset_references=candidate_asset_references,
            )
            code_delegation_references = (
                unshared_code_delegation_references(
                    conn,
                    message_ids=message_ids,
                    session_id=normalized_session_id,
                )
            )
            delete_session_model_context(
                conn,
                session_id=normalized_session_id,
            )
            if (
                existing["deleted_at_ms"] is not None
                and not message_ids
                and not turn_ids
                and not asset_references
                and not code_delegation_references
            ):
                conn.commit()
                return None
            replace_deletion_scope(
                conn,
                message_ids=message_ids,
                turn_ids=turn_ids,
            )
            retire_turns(conn, turn_ids)
            # The session and transcript become inaccessible before any
            # irreversible file mutation. Private asset references remain as
            # the exact retry ledger until cleanup succeeds.
            redact_scoped_messages(
                conn,
                user_id=normalized_user_id,
                session_id=normalized_session_id,
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE user_id = ? AND session_id = ?""", part0=CHAT_ATTACHMENTS_TABLE),
                (normalized_user_id, normalized_session_id),
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_ASSISTANT_MEMORY_OUTBOX_TABLE),
                (normalized_session_id,),
            )
            conn.execute(
                statement("""
                DELETE FROM {part0}
                WHERE turn_id IN (
                    SELECT item_id FROM {part1}
                )
                """, part0=CHAT_USER_TURN_DELIVERY_TABLE, part1=DELETION_TURN_IDS_TABLE)
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_CONTEXT_SUMMARIES_TABLE),
                (normalized_session_id,),
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE),
                (normalized_session_id,),
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE session_id = ?""", part0=CHAT_RUN_CONSUMED_EVENTS_TABLE),
                (normalized_session_id,),
            )
            conn.execute(
                TOMBSTONE_SESSIONS_SQL + " WHERE user_id = ? AND session_id = ?",
                (normalized_user_id, normalized_session_id),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

        return ChatCleanupPlan("session", normalized_user_id, normalized_session_id, message_ids, turn_ids, whole_session=True, asset_references=asset_references, code_references=code_delegation_references)

    def finish_session_cleanup(self, plan: ChatCleanupPlan) -> None:
        normalized_user_id, normalized_session_id = plan.user_id, plan.session_id
        message_ids, turn_ids = plan.message_ids, plan.turn_ids
        code_delegation_references = plan.code_references
        conn = self._reader._get_conn()
        conn.begin_write()
        try:
            replace_deletion_scope(
                conn,
                message_ids=message_ids,
                turn_ids=turn_ids,
            )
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
            conn.execute(
                statement("""
                DELETE FROM {part0}
                WHERE turn_id IN (
                    SELECT item_id FROM {part1}
                )
                """, part0=CHAT_USER_TURN_DELIVERY_TABLE, part1=DELETION_TURN_IDS_TABLE)
            )
            conn.execute(
                statement("""DELETE FROM {part0} WHERE user_id = ? AND session_id = ?""", part0=CHAT_TURNS_TABLE),
                (normalized_user_id, normalized_session_id),
            )
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def prepare_global_cleanup(self) -> ChatCleanupPlan:
        """Clear all chat session rows and return removed count."""
        host = self._reader
        if not host.database.is_present():
            return ChatCleanupPlan("global")
        conn = host._get_conn()
        conn.prepare_content_clear()
        conn.begin_write()
        try:
            code_delegation_references = (
                unshared_code_delegation_references(
                    conn,
                    all_artifacts=True,
                )
            )
            pending = conn.execute(
                statement("""
                SELECT session_count
                FROM {part0}
                WHERE intent_key = 'global'
                LIMIT 1
                """, part0=CHAT_GLOBAL_CLEAR_INTENT_TABLE)
            ).fetchone()
            if pending is not None:
                removed = int(pending["session_count"] or 0)
            else:
                row = conn.execute(
                    statement("""
                    SELECT COUNT(*) AS total
                    FROM {part0}
                    WHERE deleted_at_ms IS NULL
                    """, part0=CHAT_SESSIONS_TABLE)
                ).fetchone()
                removed = int((row["total"] if row is not None else 0) or 0)
            conn.execute(
                statement("""
                INSERT INTO {part0}(
                    intent_key,
                    requested_at_ms,
                    session_count
                ) VALUES (
                    'global',
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000,
                    ?
                )
                ON CONFLICT(intent_key) DO NOTHING
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    intent_key,
                    requested_at_ms,
                    session_count
                ) VALUES (
                    'global',
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000,
                    ?
                )

                """, part0=CHAT_GLOBAL_CLEAR_INTENT_TABLE),
                (removed,),
            )
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    workspace_path,
                    session_id,
                    created_at_ms
                )
                SELECT
                    workspace_path,
                    session_id,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                FROM {part1}
                WHERE TRIM(COALESCE(workspace_path, '')) <> ''
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    workspace_path,
                    session_id,
                    created_at_ms
                )
                SELECT
                    workspace_path,
                    session_id,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                FROM {part1}
                WHERE TRIM(COALESCE(workspace_path, '')) <> ''
                """, part0=CHAT_WORKSPACE_SESSION_CLEANUP_TABLE, part1=CHAT_SESSIONS_TABLE)
            )
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    workspace_path,
                    session_id,
                    created_at_ms
                )
                SELECT
                    workspace_path,
                    session_id,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                FROM {part1}
                WHERE TRIM(workspace_path) <> ''
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    workspace_path,
                    session_id,
                    created_at_ms
                )
                SELECT
                    workspace_path,
                    session_id,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                FROM {part1}
                WHERE TRIM(workspace_path) <> ''
                """, part0=CHAT_WORKSPACE_SESSION_CLEANUP_TABLE, part1=CHAT_CODE_DELEGATION_ARTIFACTS_TABLE)
            )
            workspace_session_references = [
                WorkspaceSessionArtifactReference(
                    workspace_path=str(row["workspace_path"]),
                    session_id=str(row["session_id"]),
                )
                for row in conn.execute(
                    statement("""
                    SELECT workspace_path, session_id
                    FROM {part0}
                    ORDER BY workspace_path, session_id
                    """, part0=CHAT_WORKSPACE_SESSION_CLEANUP_TABLE)
                ).fetchall()
            ]
            conn.execute(
                statement("""
                INSERT OR IGNORE INTO {part0}(
                    session_id,
                    cleared_at_ms
                )
                SELECT
                    session_id,
                    CAST(strftime('%s', 'now') AS INTEGER) * 1000
                FROM {part1}
                """, mysql="""
                INSERT IGNORE INTO {part0}(
                    session_id,
                    cleared_at_ms
                )
                SELECT
                    session_id,
                    CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                FROM {part1}
                """, part0=CHAT_CLEARED_SESSION_SCOPES_TABLE, part1=CHAT_SESSIONS_TABLE)
            )
            retire_turns(conn, (str(row["turn_id"]) for row in conn.execute(
                "SELECT turn_id FROM chat_turns"
            ).fetchall()))
            # Redact every public row first, but retain message rows and private
            # asset references so a failed filesystem cleanup has an exact,
            # idempotent retry path.
            conn.execute(REDACT_MESSAGES_SQL)
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_ATTACHMENTS_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_ASSISTANT_MEMORY_OUTBOX_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_USER_TURN_DELIVERY_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_CONTEXT_SUMMARIES_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_RUN_CONSUMED_EVENTS_TABLE))
            delete_all_model_context(conn)
            conn.execute(TOMBSTONE_SESSIONS_SQL)
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

        return ChatCleanupPlan("global", code_references=code_delegation_references, workspace_references=workspace_session_references, removed_count=removed)

    def finish_global_cleanup(self, plan: ChatCleanupPlan) -> None:
        if not self._reader.database.is_present():
            return
        conn = self._reader._get_conn()
        conn.begin_write()
        try:
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_WORKSPACE_SESSION_CLEANUP_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_MESSAGE_ASSET_REFS_TABLE))
            conn.execute(
                statement("""DELETE FROM {part0}""", part0=CHAT_MESSAGE_CODE_DELEGATION_REFS_TABLE)
            )
            conn.execute(
                statement("""DELETE FROM {part0}""", part0=CHAT_CODE_DELEGATION_ARTIFACTS_TABLE)
            )
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_MESSAGES_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_TURNS_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE))
            conn.execute(
                statement("""DELETE FROM {part0}""", part0=CHAT_SESSION_CREATION_REQUESTS_TABLE)
            )
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_SESSIONS_TABLE))
            conn.execute("DELETE FROM chat_read_revisions")
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    def complete_global_clear(self) -> bool:
        """Release the global barrier after every conversation store is clean."""

        host = self._reader
        if not host.database.is_present():
            return False
        conn = host._get_conn()
        conn.prepare_content_clear()
        conn.begin_write()
        try:
            pending = conn.execute(
                statement("""
                SELECT 1
                FROM {part0}
                WHERE intent_key = 'global'
                LIMIT 1
                """, part0=CHAT_GLOBAL_CLEAR_INTENT_TABLE)
            ).fetchone()
            if pending is None:
                conn.rollback()
                return False
            remaining = conn.execute(
                statement("""
                SELECT
                    (SELECT COUNT(*) FROM {part0})
                  + (SELECT COUNT(*) FROM {part1})
                  + (SELECT COUNT(*) FROM {part2})
                  + (SELECT COUNT(*) FROM {part3})
                  + (SELECT COUNT(*) FROM {part4})
                  + (SELECT COUNT(*) FROM {part5})
                  + (SELECT COUNT(*) FROM {part6})
                  + (SELECT COUNT(*) FROM {part7})
                  + (SELECT COUNT(*) FROM {part8})
                  + (SELECT COUNT(*) FROM {part9})
                  + (SELECT COUNT(*) FROM {part10})
                  + (SELECT COUNT(*) FROM {part11})
                  + (SELECT COUNT(*) FROM {part12})
                  + (SELECT COUNT(*) FROM {part13})
                  + (SELECT COUNT(*) FROM {part14})
                  + (SELECT COUNT(*) FROM {part15})
                  + (SELECT COUNT(*) FROM {part16})
                  + (SELECT COUNT(*) FROM {part17})
                  + (SELECT COUNT(*) FROM {part18})
                  + (SELECT COUNT(*) FROM {part19})
                """, part0=CHAT_SESSIONS_TABLE, part1=CHAT_TURNS_TABLE, part2=CHAT_MESSAGES_TABLE, part3=CHAT_ATTACHMENTS_TABLE, part4=CHAT_MESSAGE_ASSET_REFS_TABLE, part5=CHAT_MESSAGE_CODE_DELEGATION_REFS_TABLE, part6=CHAT_CODE_DELEGATION_ARTIFACTS_TABLE, part7=CHAT_WORKSPACE_SESSION_CLEANUP_TABLE, part8=CHAT_ASSISTANT_MEMORY_OUTBOX_TABLE, part9=CHAT_USER_TURN_DELIVERY_TABLE, part10=CHAT_CONTEXT_SUMMARIES_TABLE, part11=CHAT_CONTEXT_USAGE_SNAPSHOTS_TABLE, part12=CHAT_RUN_CONSUMED_EVENTS_TABLE, part13=CHAT_MODEL_CONTEXT_HEADS_TABLE, part14=CHAT_MODEL_CONTEXT_EVENTS_TABLE, part15=CHAT_MODEL_CONTEXT_REVISIONS_TABLE, part16=CHAT_MODEL_CONTEXT_SURFACE_NODES_TABLE, part17=CHAT_MODEL_CONTEXT_RUN_HEADS_TABLE, part18=CHAT_MODEL_CONTEXT_EPOCHS_TABLE, part19=CHAT_MODEL_CONTEXT_BOUNDARIES_TABLE)
            ).fetchone()
            if remaining is None or int(remaining[0] or 0) != 0:
                raise RuntimeError(
                    "Global chat clear cannot complete while chat rows remain"
                )
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_CLEARED_MESSAGE_SCOPES_TABLE))
            conn.execute(statement("""DELETE FROM {part0}""", part0=CHAT_CLEARED_SESSION_SCOPES_TABLE))
            conn.commit()

            conn.compact_cleared_content()
            conn.checkpoint_cleared_content()

            conn.begin_write()
            conn.execute(
                statement("""
                DELETE FROM {part0}
                WHERE intent_key = 'global'
                """, part0=CHAT_GLOBAL_CLEAR_INTENT_TABLE)
            )
            conn.commit()
            conn.checkpoint_cleared_content()
            return True
        except BaseException:
            conn.rollback()
            raise

    def get_interrupted_global_clear_count(self) -> int | None:
        """Return the committed clear count while physical cleanup is pending."""

        host = self._reader
        if not host.database.is_present():
            return None
        row = host._get_conn().execute(
            statement("""
            SELECT session_count
            FROM {part0}
            WHERE intent_key = 'global'
            LIMIT 1
            """, part0=CHAT_GLOBAL_CLEAR_INTENT_TABLE)
        ).fetchone()
        return int(row["session_count"] or 0) if row is not None else None

    def reset_user_turn_delivery_after_failed_clear(self) -> int:
        """Make surviving chat turns replayable after a partial global clear."""
        host = self._reader
        if not host.database.is_present():
            return 0
        conn = host._get_conn()
        conn.begin_write()
        try:
            cursor = conn.execute(statement("""
                UPDATE {part0}
                SET projection_completed = 0,
                    delivery_attempt_no = delivery_attempt_no + 1,
                    delivery_state = 'ready',
                    current_command_id = NULL,
                    updated_at_ms = CAST(strftime('%s', 'now') AS INTEGER) * 1000
                WHERE delivery_state IN ('ready', 'queued', 'admitted')
                """, mysql="""
                UPDATE {part0}
                SET projection_completed = 0,
                    delivery_attempt_no = delivery_attempt_no + 1,
                    delivery_state = 'ready',
                    current_command_id = NULL,
                    updated_at_ms = CAST(UNIX_TIMESTAMP() AS SIGNED) * 1000
                WHERE delivery_state IN ('ready', 'queued', 'admitted')
                """, part0=CHAT_USER_TURN_DELIVERY_TABLE))
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        return int(cursor.rowcount or 0)
