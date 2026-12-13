"""Offline composition of v68 migration, vault validation and worker ownership."""

from __future__ import annotations

from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from ..db.experience_upgrade import (
    CURATION_REVISION,
    STAGING_NAME,
    archive_files,
    archived_reviews,
    legacy_counts,
    precedes_curation,
    read_only,
    retire_archive_reviews,
    retire_experiences,
)
from ..db.migrations.memory_shared.versions.v68_experience_curation import CURATION_TABLES
from ..db.runner import migration_head, run_upgrade_database, validate_migration_revision
from ..memory.portability.fs_helpers import (
    copy_private_file,
    create_private_directory,
    ensure_free_space,
    ensure_private_directory,
    fingerprint_file,
    fsync_directory,
    fsync_tree,
    remove_owned_path,
    sqlite_backup_private,
)
from ..memory.portability.recovery import journal_path
from ..memory.portability.staged_databases import (
    _open_sqlite,
    _validate_database_integrity,
    validate_schema_against_revision,
)
from ..memory.portability.storage import (
    _collect_referenced_asset_paths,
    _database_snapshot_bytes,
    database_revision,
)
from ..utils.file_io import atomic_write_text
from ..utils.runtime import RuntimePaths
from ..utils.worker_instance import WorkerInstance

_ASSET_NAME = re.compile(r"[a-f0-9]{64}\.(?:gif|jpg|png|webp)")
_JOURNAL = "prepared.json"


def _source_version(path: Path) -> str:
    """Bind approval to exact bytes, including uncheckpointed committed WAL pages."""
    digest = hashlib.sha256(str(path.resolve()).encode())
    for item in (path, Path(f"{path}-wal")):
        if item.exists() and item.stat().st_size:
            digest.update(str(fingerprint_file(item)).encode())
    return digest.hexdigest()


def _fingerprint(paths: RuntimePaths, archives: tuple[Path, ...]) -> str:
    versions = [migration_head("memory_shared"), *(_source_version(path) for path in (paths.memory_db_path, *archives))]
    return hashlib.sha256("".join(versions).encode()).hexdigest()


def _retained_state(db: sqlite3.Connection) -> dict[str, str]:
    """Compare unrelated content and every barrier across the v68 boundary."""
    result: dict[str, str] = {}
    for table, kind in db.execute("SELECT name, type FROM pragma_table_list WHERE schema='main'"):
        if kind != "table" or table.startswith(("sqlite_", "experience_", "l3_summary_chunk_vec_")):
            continue
        if table in {"experiences", "alembic_version"}:
            continue
        identifier = table.replace('"', '""')
        digest = hashlib.sha256()
        for row in db.execute(f'SELECT * FROM "{identifier}"'):
            digest.update(repr(row).encode())
        result[table] = digest.hexdigest()
    return result


def _stage_database(source: Path, candidate: Path) -> None:
    copy_private_file(source, candidate)
    if database_revision(candidate) != "v67_source_redactions":
        run_upgrade_database("memory_shared", candidate, revision="v66_promotion_counter")
    # Retire by provenance before v67 scrubs metadata from stale temporal rows.
    with _open_sqlite(candidate) as db:
        retire_experiences(db)
    run_upgrade_database("memory_shared", candidate, revision="v67_source_redactions")
    with _open_sqlite(candidate) as db:
        retained = _retained_state(db)
    run_upgrade_database("memory_shared", candidate, revision=CURATION_REVISION)
    _validate_database_integrity(candidate)
    validate_schema_against_revision(
        candidate, target_name="memory_shared", revision=CURATION_REVISION,
    )
    if database_revision(candidate) != CURATION_REVISION or any(legacy_counts(candidate).values()):
        raise ValueError("The private experience database failed the empty-domain check")
    with _open_sqlite(candidate) as db:
        if any(db.execute(f"SELECT 1 FROM {name}").fetchone() for name in CURATION_TABLES):
            raise ValueError("The new experience decision tables must be empty")
        if retained != _retained_state(db):
            raise ValueError("The migration changed retained memory or governance records")
    head = migration_head("memory_shared")
    if head != CURATION_REVISION:
        run_upgrade_database("memory_shared", candidate)
        _validate_database_integrity(candidate)
        validate_schema_against_revision(candidate, target_name="memory_shared", revision=head)
        if database_revision(candidate) != head:
            raise ValueError("The candidate did not reach the selected schema head")


def _backup(
    paths: RuntimePaths, destination: Path, archives: tuple[Path, ...], revision: str
) -> set[str]:
    """Preserve local memory as raw, old-version snapshots, including drafts and assets."""
    sources = sorted(paths.memory_dir.glob("*.db"))
    assets = _collect_referenced_asset_paths(paths.memory_db_path, paths.manual_entry_assets_dir)
    db_bytes = sum(_database_snapshot_bytes(source) for source in (*sources, *archives))
    asset_bytes = sum(source.stat().st_size for source, _ in assets)
    ensure_free_space([
        (destination.parent, db_bytes + asset_bytes),
        (paths.memory_dir, 3 * (_database_snapshot_bytes(paths.memory_db_path) +
                                sum(_database_snapshot_bytes(archive) for archive in archives))),
    ])
    backup = create_private_directory(destination)
    try:
        memory = backup / "data" / "memory"
        ensure_private_directory(memory / "archive")
        for source in sources:
            sqlite_backup_private(source, memory / source.name)
        for source in archives:
            sqlite_backup_private(source, memory / "archive" / source.name)
        for source in paths.memory_dir.glob("*.json"):
            copy_private_file(source, memory / source.name)
        asset_root = backup / "data" / "media" / "manual_entries"
        for source, relative in assets:
            ensure_private_directory((asset_root / relative).parent)
            copy_private_file(source, asset_root / relative, expected_sha256=source.stem)
        snapshot = memory / "memory.db"
        if database_revision(snapshot) != revision or legacy_counts(snapshot) != legacy_counts(paths.memory_db_path):
            raise ValueError("The private backup does not match the original experience inventory")
        validate_schema_against_revision(snapshot, target_name="memory_shared", revision=revision)
        _collect_referenced_asset_paths(snapshot, asset_root)
        fsync_tree(backup)
        fsync_directory(backup.parent)
    except BaseException:
        remove_owned_path(backup)
        raise
    with closing(read_only(snapshot)) as db:
        old_covers = {
            row[0] for table in ("experiences", "experience_drafts")
            if any(column[1] == "user_cover_asset_ref" for column in db.execute(f"PRAGMA table_info({table})"))
            for row in db.execute(f"SELECT user_cover_asset_ref FROM {table}")
        }
    return {relative.name for _, relative in assets if f"manual-entry-asset://{relative.name}" in old_covers}


def _publish(candidate: Path, target: Path) -> None:
    """SQLite commits one whole file atomically, including in WAL mode."""
    with closing(read_only(candidate)) as source, closing(
        sqlite3.connect(target.resolve(strict=True).as_uri() + "?mode=rw", uri=True)
    ) as destination:
        destination.execute("PRAGMA synchronous=FULL")
        source.backup(destination, pages=-1)
    fsync_directory(target.parent)


def _finish(paths: RuntimePaths, stage: Path) -> None:
    """After the shared DB commits, finish archives and assets without replaying the DB."""
    journal = json.loads((stage / _JOURNAL).read_text())
    if database_revision(paths.memory_db_path) != journal["revision"]:
        raise ValueError("The active memory database changed during the cutover")
    current_archives = {path.name: path for path in archive_files(paths)}
    for name, versions in journal["archives"].items():
        target = current_archives.get(name)
        if target is None:
            raise ValueError("A memory archive is no longer available")
        with closing(read_only(target)) as db:
            if not archived_reviews(db):
                continue
        candidate = stage / name
        if _source_version(target) != versions["source"] or _source_version(candidate) != versions["candidate"]:
            raise ValueError("A memory archive changed during cutover")
        _publish(candidate, target)
        with closing(read_only(target)) as db:
            if archived_reviews(db):
                raise ValueError("Experience reviews remain in the memory archive")
    retained = {
        relative.name for _, relative in
        _collect_referenced_asset_paths(paths.memory_db_path, paths.manual_entry_assets_dir)
    }
    with closing(read_only(paths.memory_db_path)) as db:
        retained.update(
            str(row[0]).removeprefix("manual-entry-asset://") for row in db.execute(
                "SELECT representative_asset_ref FROM episodes WHERE status!='invalidated'"
            )
        )
    for name in set(journal["assets"]) - retained:
        if not _ASSET_NAME.fullmatch(name):
            raise ValueError("Invalid managed asset in the cutover journal")
        file = paths.manual_entry_assets_dir / name[:2] / name
        if file.exists():
            if fingerprint_file(file)[1] != file.stem:
                raise ValueError("A managed asset changed during cutover")
            file.unlink()
            fsync_directory(file.parent)
    remove_owned_path(stage)


def _prepare_and_publish(
    paths: RuntimePaths, backup: Path, archives: tuple[Path, ...], revision: str, approved: str
) -> None:
    if not backup.parent.is_dir() or backup.is_relative_to(paths.base_dir.resolve()):
        raise ValueError("Choose a new private backup directory outside the runtime root")
    assets = _backup(paths, backup, archives, revision)
    stage = create_private_directory(paths.memory_dir / STAGING_NAME)
    candidate = stage / "memory.db"
    try:
        saved = backup / "data" / "memory"
        _stage_database(saved / "memory.db", candidate)
        _collect_referenced_asset_paths(candidate, paths.manual_entry_assets_dir)
        affected: dict[str, dict[str, str]] = {}
        for archive in archives:
            snapshot = saved / "archive" / archive.name
            with closing(read_only(snapshot)) as db:
                if not archived_reviews(db):
                    continue
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger'").fetchone():
                    raise ValueError("An archive with triggers cannot be retired safely")
            output = stage / archive.name
            copy_private_file(snapshot, output)
            with _open_sqlite(output) as db:
                retire_archive_reviews(db)
            _validate_database_integrity(output)
            affected[archive.name] = {"source": _source_version(archive), "candidate": _source_version(output)}
        atomic_write_text(stage / _JOURNAL, json.dumps({
            "revision": database_revision(candidate), "archives": affected, "assets": sorted(assets),
        }))
        fsync_tree(stage)
        fsync_directory(paths.memory_dir)
        if _fingerprint(paths, archive_files(paths)) != approved or database_revision(paths.memory_db_path) != revision:
            raise ValueError("The source changed after approval. Inspect again before proceeding.")
        _publish(candidate, paths.memory_db_path)
    except BaseException:
        if database_revision(paths.memory_db_path) == revision:
            remove_owned_path(stage)
        raise
    _finish(paths, stage)


def experience_cutover(
    root: Path, *, backup: Path | None = None, start_fresh: str | None = None, resume: bool = False
) -> dict[str, object]:
    """Inspect by default. Require an explicit fingerprint and backup to publish."""
    if bool(backup) != bool(start_fresh) or (resume and start_fresh):
        raise ValueError("Specify both --backup and --start-fresh, or --resume alone")
    if not root.is_dir():
        raise ValueError("The runtime root does not exist")
    with WorkerInstance(root):
        paths = RuntimePaths(root)
        if journal_path(paths).exists():
            raise RuntimeError("Complete the pending vault restore before changing experiences")
        stage = paths.memory_dir / STAGING_NAME
        if not paths.memory_db_path.is_file():
            return {"status": "fresh"}
        revision = database_revision(paths.memory_db_path)
        validate_migration_revision("memory_shared", revision)
        if stage.exists():
            if not resume:
                raise RuntimeError("Interrupted experience cutover. Run with --resume.")
            if not precedes_curation(revision):
                _finish(paths, stage)
                return {"status": "completed"}
            # SQLite did not commit. Never apply a stale prepared copy to the old version.
            remove_owned_path(stage)
        if not precedes_curation(revision):
            return {"status": "current"}
        archives = archive_files(paths)
        counts = legacy_counts(paths.memory_db_path, archives)
        fingerprint = _fingerprint(paths, archives)
        if start_fresh is None:
            return {
                "status": "approval_required" if any(counts.values()) else "empty",
                "revision": revision,
                "impact": counts,
                "fingerprint": fingerprint,
                "notice": (
                    "Previous experiences, edits, drafts, exclusions, covers and their reviews will not "
                    "carry forward. Keep the previous application. Stop here to cancel or choose "
                    "--start-fresh <fingerprint> --backup <new-private-directory> to preserve local "
                    "memory and start with empty experiences."
                ),
            }
        if fingerprint != start_fresh or backup is None:
            raise ValueError("The source changed after approval. Inspect again before proceeding.")
        _prepare_and_publish(paths, backup.expanduser().resolve(), archives, revision, start_fresh)
        return {"status": "completed", "revision": database_revision(paths.memory_db_path), "backup": str(backup)}
