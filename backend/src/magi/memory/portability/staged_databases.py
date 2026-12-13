"""Validate and prepare the extracted SQLite databases for a vault restore."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import closing, contextmanager
import json
from pathlib import Path, PurePosixPath
import sqlite3
import stat
from typing import Literal
import uuid

from ...db.experience_upgrade import legacy_counts, precedes_curation
from ...db.migrations.memory_shared.versions.v66_promotion_counter import legacy_schema_object
from ...db.runner import (
    MigrationExecutionError,
    MigrationRevisionError,
    migration_head,
    run_upgrade_database,
    validate_migration_revision,
)
from ..event_contracts import author_type_label, content_type_label
from ..hybrid_retrieval.fts_utils import tokenize_for_fts
from ..l3.retrieval.search import fts_backfill_row as l3_fts_backfill_row
from ..l3.source_event_governance import active_summary_predicate
from ..l4.retrieval.search import fts_backfill_row as l4_fts_backfill_row
from ..l4.source_event_governance import active_skill_predicate
from ..manual_entries.asset_types import MAX_UPLOAD_BYTES
from .errors import MemoryPortabilityError
from .models import VAULT_OPTIONAL_DATABASE_BY_PURPOSE, BackupManifest, VaultDatabaseTarget
from .sqlite_schema import normalize_schema_sql, schema_inventory, validate_dynamic_vector_schema
from .storage import (
    _load_sqlite_vec,
    clear_portability_operational_state,
    count_snapshot_records,
    database_revision,
    referenced_manual_asset_archive_paths,
    sha256_file,
    snapshot_file_record_count,
)
from .vector_snapshot import clear_snapshot_embedding_state

_ARCHIVE_SCHEMA_SQL = {
    "archived_l1_events": (
        """
        CREATE TABLE archived_l1_events (
            event_id TEXT PRIMARY KEY,
            archived_date TEXT NOT NULL,
            archived_at REAL NOT NULL,
            event_timestamp REAL NOT NULL,
            event_type TEXT NOT NULL,
            source TEXT NOT NULL,
            session_id TEXT,
            user_id TEXT,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX idx_archived_l1_events_date
        ON archived_l1_events(archived_date, event_timestamp)
        """,
    ),
    "archived_l3_summaries": (
        """
        CREATE TABLE archived_l3_summaries (
            summary_id TEXT PRIMARY KEY,
            archived_date TEXT NOT NULL,
            archived_at REAL NOT NULL,
            period_start REAL NOT NULL,
            period_end REAL NOT NULL,
            summary_type TEXT NOT NULL,
            summary_category TEXT NOT NULL,
            payload_json TEXT NOT NULL
        )
        """,
        """
        CREATE INDEX idx_archived_l3_summaries_date
        ON archived_l3_summaries(archived_date, period_end)
        """,
    ),
}


def prepare_staged_databases(
    extracted_root: Path,
    manifest: BackupManifest,
) -> Literal["compatible", "upgrade_required"]:
    """Migrate private files and reconcile their records and assets with the manifest."""
    archive_paths = _validate_archive_databases(extracted_root, manifest)
    compatibility = _validate_and_prepare_databases(extracted_root, manifest, archive_paths)
    _validate_manifest_counts(extracted_root, manifest, archive_paths)
    return compatibility


def _validate_manifest_counts(extracted_root: Path, manifest: BackupManifest, archive_paths: list[Path]) -> None:
    asset_count = _validate_manual_assets(extracted_root, manifest)
    _validate_file_record_counts(extracted_root, manifest)
    extra_db_paths: dict[str, Path] = {
        record.purpose: extracted_root.joinpath(*PurePosixPath(record.path).parts)
        for record in manifest.files
        if record.purpose in VAULT_OPTIONAL_DATABASE_BY_PURPOSE
    }
    chat_attachment_count = sum(
        1 for record in manifest.files if record.purpose == "chat_attachment"
    )
    user_avatar_count = sum(
        1 for record in manifest.files if record.purpose == "user_avatar"
    )
    actual_counts = count_snapshot_records(
        extracted_root / "databases" / "l1_events.db",
        extracted_root / "databases" / "memory.db",
        archive_paths,
        extra_db_paths=extra_db_paths,
        chat_attachment_count=chat_attachment_count,
        user_avatar_count=user_avatar_count,
    )
    actual_counts["manual_entry_assets"] = asset_count
    if actual_counts != manifest.counts:
        raise MemoryPortabilityError(
            "backup_counts_invalid",
            "The backup record counts do not match its validated contents.",
        )


def _validate_and_prepare_databases(
    extracted_root: Path,
    manifest: BackupManifest,
    archive_paths: list[Path],
) -> Literal["compatible", "upgrade_required"]:
    needs_upgrade = False
    core_database_paths: dict[VaultDatabaseTarget, Path] = {
        "l1": extracted_root / "databases" / "l1_events.db",
        "memory_shared": extracted_root / "databases" / "memory.db",
    }
    all_database_paths = dict(core_database_paths)
    for record in manifest.files:
        if record.purpose in VAULT_OPTIONAL_DATABASE_BY_PURPOSE:
            alembic_target = VAULT_OPTIONAL_DATABASE_BY_PURPOSE[record.purpose][1]
            all_database_paths[alembic_target] = extracted_root.joinpath(
                *PurePosixPath(record.path).parts
            )

    heads: dict[VaultDatabaseTarget, str] = {}
    for target_name, database_path in all_database_paths.items():
        _validate_database_integrity(database_path)
        try:
            stamped_revision = database_revision(database_path)
        except MemoryPortabilityError as exc:
            raise MemoryPortabilityError(
                "schema_revision_unsupported",
                "The backup was created by an incompatible memory schema.",
            ) from exc
        if stamped_revision != manifest.schema_revisions[target_name]:
            raise MemoryPortabilityError(
                "schema_revision_mismatch",
                "A memory database revision does not match the backup manifest.",
            )
        try:
            validate_migration_revision(target_name, stamped_revision)
            head = migration_head(target_name)
            validate_schema_against_revision(
                database_path,
                target_name=target_name,
                revision=stamped_revision,
            )
        except MigrationRevisionError as exc:
            raise MemoryPortabilityError(
                "schema_revision_unsupported",
                "The backup was created by an incompatible memory schema.",
            ) from exc
        except MigrationExecutionError as exc:
            raise MemoryPortabilityError(
                "schema_validation_failed",
                "The backup database schema could not be validated safely.",
            ) from exc
        heads[target_name] = head

    # Validate every original revision first, including any optional databases.
    if precedes_curation(manifest.schema_revisions["memory_shared"]) and any(
        legacy_counts(core_database_paths["memory_shared"], archive_paths).values()
    ):
        _validate_manifest_counts(extracted_root, manifest, archive_paths)
        raise MemoryPortabilityError(
            "legacy_experience_format_unsupported",
            "This backup contains an earlier experience format. Open it with its original "
            "version in an isolated directory. The original backup is unchanged.",
        )

    for target_name, database_path in all_database_paths.items():
        head = heads[target_name]
        if manifest.schema_revisions[target_name] != head:
            needs_upgrade = True
            try:
                run_upgrade_database(target_name, database_path)
            except MigrationExecutionError as exc:
                raise MemoryPortabilityError(
                    "schema_upgrade_failed",
                    "The backup could not be upgraded safely in private staging.",
                ) from exc
        _validate_database_integrity(database_path)
        try:
            migrated_revision = database_revision(database_path)
        except MemoryPortabilityError as exc:
            raise MemoryPortabilityError(
                "schema_upgrade_failed",
                "The staged memory database did not reach the installed schema head.",
            ) from exc
        if migrated_revision != head:
            raise MemoryPortabilityError(
                "schema_upgrade_failed",
                "The staged memory database did not reach the installed schema head.",
            )
        validate_schema_against_revision(
            database_path,
            target_name=target_name,
            revision=head,
        )

    _validate_excluded_memory_rows(core_database_paths)
    _invalidate_embedding_indexes(core_database_paths)
    _rebuild_full_text_indexes(core_database_paths)
    for target_name, database_path in core_database_paths.items():
        _validate_database_integrity(database_path)
        validate_schema_against_revision(
            database_path,
            target_name=target_name,
            revision=migration_head(target_name),
        )
    return "upgrade_required" if needs_upgrade else "compatible"


def validate_schema_against_revision(
    database_path: Path,
    *,
    target_name: str,
    revision: str,
) -> None:
    reference_path = database_path.parent / f".schema-{target_name}-{uuid.uuid4().hex}.db"
    try:
        run_upgrade_database(target_name, reference_path, revision=revision)
        with _open_sqlite(reference_path) as reference, _open_sqlite(database_path) as candidate:
            allowed_dynamic = validate_dynamic_vector_schema(candidate, target_name=target_name)
            expected = schema_inventory(reference)
            actual = schema_inventory(candidate)
            unexpected = set(actual) - set(expected) - allowed_dynamic
            if target_name == "memory_shared" and ("table", "l2_promotion_counter") not in expected:
                unexpected = {key for key in unexpected if not legacy_schema_object(*key, *actual[key])}
            missing = set(expected) - set(actual)
            if unexpected or missing:
                raise MemoryPortabilityError(
                    "database_schema_invalid",
                    "A memory database contains an unsupported schema.",
                )
            for key, expected_signature in expected.items():
                if actual.get(key) != expected_signature:
                    raise MemoryPortabilityError(
                        "database_schema_invalid",
                        "A memory database contains an unsupported schema.",
                    )
    except MemoryPortabilityError:
        raise
    except MigrationExecutionError as exc:
        raise MemoryPortabilityError(
            "schema_validation_failed",
            "The backup database schema could not be validated safely.",
        ) from exc
    except sqlite3.DatabaseError as exc:
        raise MemoryPortabilityError(
            "database_schema_invalid",
            "A memory database contains an unsupported schema.",
        ) from exc
    finally:
        for suffix in ("", "-shm", "-wal"):
            Path(f"{reference_path}{suffix}").unlink(missing_ok=True)


def _validate_database_integrity(path: Path) -> None:
    try:
        with _open_sqlite(path) as connection:
            # The private candidate must remain a self-contained file after readers close.
            connection.execute("PRAGMA journal_mode=DELETE").fetchone()
            integrity_rows = connection.execute("PRAGMA integrity_check").fetchall()
            foreign_key_row = connection.execute("PRAGMA foreign_key_check").fetchone()
    except (OSError, sqlite3.DatabaseError) as exc:
        raise MemoryPortabilityError(
            "database_invalid",
            "A database in the backup is invalid or corrupt.",
        ) from exc
    if integrity_rows != [("ok",)] or foreign_key_row is not None:
        raise MemoryPortabilityError(
            "database_invalid",
            "A database in the backup failed its integrity checks.",
        )


@contextmanager
def _open_sqlite(path: Path) -> Iterator[sqlite3.Connection]:
    absolute = Path(path).resolve(strict=True)
    with closing(sqlite3.connect(absolute)) as connection:
        _load_sqlite_vec(connection)
        with connection:
            yield connection


def _validate_excluded_memory_rows(database_paths: Mapping[VaultDatabaseTarget, Path]) -> None:
    checks: dict[VaultDatabaseTarget, tuple[str, ...]] = {
        "l1": ("chat_sessions",),
    }
    try:
        for target_name, tables in checks.items():
            with _open_sqlite(database_paths[target_name]) as connection:
                existing = {
                    str(row[0])
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    ).fetchall()
                }
                for table in tables:
                    if table in existing:
                        row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
                        if row is None or int(row[0]) != 0:
                            raise MemoryPortabilityError(
                                "backup_scope_invalid",
                                "The backup contains excluded chat records.",
                            )
        _validate_redacted_history_imports(database_paths["memory_shared"])
    except MemoryPortabilityError:
        raise
    except sqlite3.DatabaseError as exc:
        raise MemoryPortabilityError(
            "database_schema_invalid",
            "A required memory table could not be validated.",
        ) from exc


def _validate_redacted_history_imports(memory_path: Path) -> None:
    with _open_sqlite(memory_path) as connection:
        sensitive = connection.execute(
            """
            SELECT 1
            FROM history_import_source_records
            WHERE content != '' OR source_name != '' OR speaker_name != ''
               OR source_id NOT LIKE 'backup-source-%'
               OR (speaker_id != '' AND speaker_id NOT LIKE 'backup-participant-%')
            LIMIT 1
            """
        ).fetchone()
        if sensitive is not None:
            raise MemoryPortabilityError(
                "backup_scope_invalid",
                "The backup contains raw history-import provenance.",
            )
        job_rows = connection.execute(
            """
            SELECT status, source_ids_json, included_source_ids_json,
                   self_participant_ids_json, importer_plugin_id, importer_id,
                   importer_format_version
            FROM history_import_jobs
            WHERE deleted_at IS NULL
            """
        ).fetchall()
        for row in job_rows:
            if str(row[0]) != "completed" or any(value is not None for value in row[4:7]):
                raise MemoryPortabilityError(
                    "backup_scope_invalid",
                    "The backup contains active history-import execution state.",
                )
            for raw_value, prefix in (
                (row[1], "backup-source-"),
                (row[2], "backup-source-"),
                (row[3], "backup-participant-"),
            ):
                try:
                    values = json.loads(str(raw_value or "[]"))
                except (TypeError, ValueError) as exc:
                    raise MemoryPortabilityError(
                        "backup_scope_invalid",
                        "The backup contains invalid history-import ownership metadata.",
                    ) from exc
                if not isinstance(values, list) or any(
                    not isinstance(value, str) or not value.startswith(prefix) for value in values
                ):
                    raise MemoryPortabilityError(
                        "backup_scope_invalid",
                        "The backup contains invalid history-import ownership metadata.",
                    )


def _invalidate_embedding_indexes(database_paths: Mapping[VaultDatabaseTarget, Path]) -> None:
    try:
        for target_name in ("l1", "memory_shared"):
            with _open_sqlite(database_paths[target_name]) as connection:
                connection.execute("PRAGMA secure_delete = ON")
                validate_dynamic_vector_schema(connection, target_name=target_name)
                if target_name == "memory_shared":
                    clear_portability_operational_state(connection)
                clear_snapshot_embedding_state(connection, target_name=target_name)
    except sqlite3.DatabaseError as exc:
        raise MemoryPortabilityError(
            "index_invalidation_failed",
            "Stale memory indexes could not be invalidated safely.",
        ) from exc


def _rebuild_full_text_indexes(database_paths: Mapping[VaultDatabaseTarget, Path]) -> None:
    try:
        with _open_sqlite(database_paths["l1"]) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("DELETE FROM l1_events_fts")
            rows = connection.execute(
                """
                SELECT event_id, content, author_type, content_type
                FROM fact_events
                WHERE deleted_at IS NULL
                ORDER BY id
                """
            ).fetchall()
            connection.executemany(
                "INSERT INTO l1_events_fts(event_id, content) VALUES (?, ?)",
                [
                    (
                        str(row["event_id"]),
                        tokenize_for_fts(
                            _compose_l1_search_text(
                                str(row["content"] or ""),
                                author_type_label(row["author_type"]),
                                content_type_label(row["content_type"]),
                            )
                        ),
                    )
                    for row in rows
                ],
            )
            _require_fts_count(connection, "l1_events_fts", len(rows))
            connection.commit()
            connection.execute("VACUUM")

        with _open_sqlite(database_paths["memory_shared"]) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("DELETE FROM episodes_fts")
            episode_rows = connection.execute(
                "SELECT episode_id, summary, label, user_label FROM episodes ORDER BY episode_id"
            ).fetchall()
            connection.executemany(
                """
                INSERT INTO episodes_fts(episode_id, summary, label, user_label)
                VALUES (?, ?, ?, ?)
                """,
                [
                    (
                        str(row["episode_id"]),
                        str(row["summary"] or ""),
                        str(row["label"] or ""),
                        str(row["user_label"] or ""),
                    )
                    for row in episode_rows
                ],
            )

            connection.execute("DELETE FROM l3_summaries_fts")
            summary_rows = connection.execute(
                f"SELECT * FROM summaries WHERE {active_summary_predicate()} ORDER BY summary_id"
            ).fetchall()
            connection.executemany(
                "INSERT INTO l3_summaries_fts(summary_id, content) VALUES (?, ?)",
                [l3_fts_backfill_row(row) for row in summary_rows],
            )

            connection.execute("DELETE FROM l4_skills_fts")
            skill_rows = connection.execute(
                f"""
                SELECT skills.skill_id, skills.skill_name,
                       skills.skill_category, skills.optimized_prompt
                FROM procedural_skills AS skills
                WHERE {active_skill_predicate('skills')}
                ORDER BY skills.skill_id
                """
            ).fetchall()
            connection.executemany(
                "INSERT INTO l4_skills_fts(skill_id, content) VALUES (?, ?)",
                [l4_fts_backfill_row(row) for row in skill_rows],
            )
            _require_fts_count(connection, "episodes_fts", len(episode_rows))
            _require_fts_count(connection, "l3_summaries_fts", len(summary_rows))
            _require_fts_count(connection, "l4_skills_fts", len(skill_rows))
            connection.commit()
            connection.execute("VACUUM")
    except MemoryPortabilityError:
        raise
    except (TypeError, ValueError, sqlite3.DatabaseError) as exc:
        raise MemoryPortabilityError(
            "index_rebuild_failed",
            "Memory full-text indexes could not be rebuilt safely.",
        ) from exc


def _compose_l1_search_text(content: str, author_type: str, content_type: str) -> str:
    text = str(content or "").strip()
    labels = " ".join(
        part for part in (str(author_type or "").strip(), str(content_type or "").strip()) if part
    )
    if text and labels:
        return f"{text} {labels}"
    return text or labels


def _require_fts_count(connection: sqlite3.Connection, table: str, expected: int) -> None:
    row = connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()
    if row is None or int(row[0]) != expected:
        raise MemoryPortabilityError(
            "index_rebuild_failed",
            "A memory full-text index did not rebuild completely.",
        )


def _validate_archive_databases(extracted_root: Path, manifest: BackupManifest) -> list[Path]:
    archive_records = [record for record in manifest.files if record.purpose == "archive"]
    paths: list[Path] = []
    for record in archive_records:
        path = extracted_root.joinpath(*PurePosixPath(record.path).parts)
        _validate_database_integrity(path)
        try:
            with _open_sqlite(path) as connection:
                objects = {
                    (str(row[0]), str(row[1]))
                    for row in connection.execute(
                        """
                        SELECT type, name
                        FROM sqlite_master
                        WHERE name NOT LIKE 'sqlite_autoindex_%'
                          AND name NOT IN ('sqlite_sequence', 'sqlite_stat1', 'sqlite_stat4')
                        """
                    ).fetchall()
                }
                tables = {name for object_type, name in objects if object_type == "table"}
                if not tables or not tables.issubset(_ARCHIVE_SCHEMA_SQL):
                    raise MemoryPortabilityError(
                        "archive_schema_invalid",
                        "A memory archive has an unsupported schema.",
                    )
                with sqlite3.connect(":memory:") as reference:
                    for table in sorted(tables):
                        reference.executescript(";".join(_ARCHIVE_SCHEMA_SQL[table]))
                    expected_signature = _archive_schema_signature(reference, tables)
                if _archive_schema_signature(connection, tables) != expected_signature:
                    raise MemoryPortabilityError(
                        "archive_schema_invalid",
                        "A memory archive has an unsupported schema.",
                    )
        except MemoryPortabilityError:
            raise
        except sqlite3.DatabaseError as exc:
            raise MemoryPortabilityError(
                "archive_schema_invalid",
                "A memory archive has an unsupported schema.",
            ) from exc
        paths.append(path)
    return paths


def _archive_schema_signature(
    connection: sqlite3.Connection,
    tables: set[str],
) -> tuple[object, ...]:
    """Return the complete persistent schema contract for production archives."""

    master_objects = tuple(
        (
            str(row[0]),
            str(row[1]),
            str(row[2]),
            normalize_schema_sql(str(row[3] or "")),
        )
        for row in connection.execute(
            """
            SELECT type, name, tbl_name, sql
            FROM sqlite_master
            WHERE name NOT LIKE 'sqlite_autoindex_%'
              AND name NOT IN ('sqlite_sequence', 'sqlite_stat1', 'sqlite_stat4')
            ORDER BY type, name
            """
        ).fetchall()
    )
    table_signatures: list[tuple[object, ...]] = []
    for table in sorted(tables):
        table_info = tuple(
            (
                int(row[0]),
                str(row[1]),
                str(row[2]),
                int(row[3]),
                None if row[4] is None else str(row[4]),
                int(row[5]),
            )
            for row in connection.execute(f'PRAGMA table_info("{table}")').fetchall()
        )
        index_list = tuple(
            sorted(
                (
                    str(row[1]),
                    int(row[2]),
                    str(row[3]),
                    int(row[4]),
                )
                for row in connection.execute(f'PRAGMA index_list("{table}")').fetchall()
            )
        )
        index_details = tuple(
            (
                index_name,
                tuple(
                    (
                        int(row[0]),
                        int(row[1]),
                        None if row[2] is None else str(row[2]),
                        int(row[3]),
                        None if row[4] is None else str(row[4]),
                        int(row[5]),
                    )
                    for row in connection.execute(f'PRAGMA index_xinfo("{index_name}")').fetchall()
                ),
            )
            for index_name, _unique, _origin, _partial in index_list
        )
        table_signatures.append((table, table_info, index_list, index_details))
    return master_objects, tuple(table_signatures)


def _validate_manual_assets(extracted_root: Path, manifest: BackupManifest) -> int:
    asset_records = {
        record.path: record for record in manifest.files if record.purpose == "manual_entry_asset"
    }
    expected_paths = referenced_manual_asset_archive_paths(
        extracted_root / "databases" / "memory.db"
    )
    if set(asset_records) != expected_paths:
        raise MemoryPortabilityError(
            "backup_assets_invalid",
            "The managed memory assets do not match visible database references.",
        )
    for archive_path, record in asset_records.items():
        path = extracted_root.joinpath(*PurePosixPath(archive_path).parts)
        try:
            details = path.lstat()
        except OSError as exc:
            raise MemoryPortabilityError(
                "backup_asset_invalid",
                "A managed memory asset is unavailable.",
            ) from exc
        if (
            stat.S_ISLNK(details.st_mode)
            or not stat.S_ISREG(details.st_mode)
            or details.st_nlink != 1
            or details.st_size > MAX_UPLOAD_BYTES
            or details.st_size != record.size_bytes
            or sha256_file(path) != record.sha256
        ):
            raise MemoryPortabilityError(
                "backup_asset_invalid",
                "A managed memory asset failed validation.",
            )
    return len(asset_records)


def _validate_file_record_counts(extracted_root: Path, manifest: BackupManifest) -> None:
    for record in manifest.files:
        path = extracted_root.joinpath(*PurePosixPath(record.path).parts)
        actual = snapshot_file_record_count(path, record.purpose)
        if actual != record.record_count:
            raise MemoryPortabilityError(
                "backup_record_count_invalid",
                "A backup file record count does not match its validated contents.",
            )
