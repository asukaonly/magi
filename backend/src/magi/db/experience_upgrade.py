"""Read-only impact check and private-copy retirement for the v68 boundary."""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import closing
from functools import lru_cache
import json
from pathlib import Path
import re
import sqlite3

from alembic.script import ScriptDirectory

from ..utils.runtime import RuntimePaths, memory_archive_dir
from ..utils.yaml_loader import safe_load_yaml
from .migrations.memory_shared.versions.v68_experience_curation import (
    LEGACY_TABLES,
    REVIEW_PREDICATE,
    revision as CURATION_REVISION,
)

STAGING_NAME = ".experience-cutover-v68"
_ARCHIVE_NAME = re.compile(r"\d{4}-\d{2}-\d{2}\.db")
_ARCHIVE_REVIEW = """
    CASE WHEN json_valid(payload_json)
    THEN trim(json_extract(payload_json, '$.summary.insight_metadata.source_experience_id')) != ''
    ELSE 0 END
"""


def read_only(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)


def archive_files(paths: RuntimePaths) -> tuple[Path, ...]:
    """Resolve the same archive location as the memory lifecycle."""
    config = paths.config_dir / "agent.yaml"
    directory = None
    if config.is_file():
        with config.open(encoding="utf-8") as stream:
            settings = safe_load_yaml(stream)
        # The offline check cannot initialize config services or read unrelated secrets.
        section = {} if settings is None else settings
        for field in ("agent", "memory"):
            if not isinstance(section, dict) or not isinstance(section.get(field, {}), dict):
                raise ValueError("Invalid memory archive configuration")
            section = section.get(field, {})
        directory = section.get("archive_path", "")
        if not isinstance(directory, str):
            raise ValueError("Invalid memory archive path")
    root = memory_archive_dir(paths.memory_dir, directory)
    if not root.exists() and not root.is_symlink():
        if root != paths.memory_dir / "archive":
            raise ValueError("Configured memory archive is unavailable")
        return ()
    if root.is_symlink() or not root.is_dir():
        raise ValueError("The memory archive must be a real directory")
    archives = tuple(sorted(path for path in root.iterdir() if _ARCHIVE_NAME.fullmatch(path.name)))
    if any(path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1 for path in archives):
        raise ValueError("The memory archive must contain regular private files")
    return archives


def _has_table(db: sqlite3.Connection, name: str) -> bool:
    return db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def archived_reviews(db: sqlite3.Connection) -> int:
    if not _has_table(db, "archived_l3_summaries"):
        return 0
    row = db.execute(f"SELECT COUNT(*) FROM archived_l3_summaries WHERE {_ARCHIVE_REVIEW}").fetchone()
    return int(row[0])


def legacy_counts(path: Path, archives: Iterable[Path] = ()) -> dict[str, int]:
    """Count all old owners independently, including drafts with no experience."""
    with closing(read_only(path)) as db:
        db.execute("BEGIN")
        counts = {
            name: db.execute(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
            for name in LEGACY_TABLES if _has_table(db, name)
        }
        if _has_table(db, "summaries"):
            counts["reviews"] = db.execute(
                f"SELECT COUNT(*) FROM summaries WHERE {REVIEW_PREDICATE}"
            ).fetchone()[0]
        if counts.get("experiences"):
            counts["annotations"] = db.execute("""
                SELECT COUNT(*) FROM experiences
                WHERE COALESCE(user_label, '') != '' OR COALESCE(user_note, '') != '' OR user_pinned
            """).fetchone()[0]
        counts["exclusions"] = 0
        if counts.get("experience_members"):
            counts["exclusions"] = db.execute(
                "SELECT COUNT(*) FROM experience_members WHERE role='excluded'"
            ).fetchone()[0]
        if counts.get("experience_drafts"):
            counts["exclusions"] += db.execute("""
                SELECT COALESCE(SUM(json_array_length(excluded_evidence_json)), 0)
                FROM experience_drafts WHERE json_valid(excluded_evidence_json)
            """).fetchone()[0]
        counts["covers"] = 0
        for table in ("experiences", "experience_drafts"):
            if counts.get(table) and any(
                row[1] == "user_cover_asset_ref" for row in db.execute(f"PRAGMA table_info({table})")
            ):
                counts["covers"] += db.execute(
                    f"SELECT COUNT(*) FROM {table} WHERE COALESCE(user_cover_asset_ref, '') != ''"
                ).fetchone()[0]
    counts["archived_reviews"] = 0
    for archive in archives:
        with closing(read_only(archive)) as db:
            counts["archived_reviews"] += archived_reviews(db)
    counts.setdefault("annotations", 0)
    return counts


@lru_cache(maxsize=1)
def _historical_revisions() -> frozenset[str]:
    scripts = ScriptDirectory(str(Path(__file__).parent / "migrations" / "memory_shared"))
    return frozenset(r.revision for r in scripts.iterate_revisions("v67_source_redactions", "base"))


def precedes_curation(revision: str) -> bool:
    """The v68 format boundary stays fixed when future revisions are added."""
    return revision in _historical_revisions()


def require_empty_legacy(path: Path, *, paths: RuntimePaths | None = None) -> None:
    """Stop before any target is upgraded if the owner must make a decision."""
    if paths and (paths.memory_dir / STAGING_NAME).exists():
        raise RuntimeError(
            "An interrupted experience cutover requires recovery. Stop the service and run "
            "python -m magi.db experience-cutover --root <data-root> --resume."
        )
    if not path.is_file() or not path.stat().st_size:
        return
    with closing(read_only(path)) as db:
        if _has_table(db, "alembic_version"):
            rows = db.execute("SELECT version_num FROM alembic_version").fetchall()
            if len(rows) == 1 and (rows[0][0] == CURATION_REVISION or not precedes_curation(rows[0][0])):
                return
    counts = legacy_counts(path, archive_files(paths) if paths else ())
    if any(counts.values()):
        raise RuntimeError(
            "Legacy experiences will not be carried forward. Keep the previous version. "
            "Stop the service and inspect python -m magi.db experience-cutover --root <data-root> "
            f"before choosing a private backup and fresh experiences. Impact: {json.dumps(counts, sort_keys=True)}"
        )


def retire_archive_reviews(db: sqlite3.Connection) -> None:
    """Retire only explicitly owned reviews in a private archive copy."""
    db.execute("PRAGMA secure_delete=ON")
    db.execute(f"DELETE FROM archived_l3_summaries WHERE {_ARCHIVE_REVIEW}")


def retire_experiences(db: sqlite3.Connection) -> None:
    """Remove the approved v67 domain and only the reviews it owns in a private copy."""
    db.execute("PRAGMA secure_delete=ON")
    db.execute("BEGIN IMMEDIATE")
    reviews = f"SELECT summary_id FROM summaries WHERE {REVIEW_PREDICATE}"
    chunks = f"SELECT chunk_id FROM l3_summary_chunks WHERE summary_id IN ({reviews})"
    if _has_table(db, "l3_summary_chunk_vectors"):
        for rowid, table in db.execute(
            f"SELECT vec_rowid, vec_table FROM l3_summary_chunk_vectors WHERE chunk_id IN ({chunks})"
        ):
            if not re.fullmatch(r"l3_summary_chunk_vec_[0-9a-f]{12}", table):
                raise ValueError("Invalid L3 vector table")
            db.execute(f'DELETE FROM "{table}" WHERE rowid=?', (rowid,))
        db.execute(f"DELETE FROM l3_summary_chunk_vectors WHERE chunk_id IN ({chunks})")

    # Suppress queued upserts immediately and use the existing remote deletion journal.
    entries = f"FROM vector_projection_entries WHERE namespace='l3' AND entity_id IN ({chunks})"
    db.execute(f"""
        DELETE FROM vector_projection_operations WHERE namespace='l3' AND kind='upsert'
          AND record_id IN (SELECT record_id {entries})
    """)
    db.execute(f"""
        INSERT INTO vector_projection_operations(namespace, kind, collection_id, record_id)
        SELECT namespace, 'delete', collection_id, record_id {entries}
    """)
    if db.execute(f"DELETE {entries}").rowcount:
        db.execute("UPDATE vector_projection_namespaces SET revision=revision+1 WHERE namespace='l3'")
    db.execute(f"""
        DELETE FROM memory_derivation_dependencies
        WHERE artifact_kind='l3_insight' AND artifact_id IN ({reviews})
    """)
    for table in ("l3_summary_chunks", "l3_summaries_fts", "summary_event_links", "summary_task_links"):
        db.execute(f"DELETE FROM {table} WHERE summary_id IN ({reviews})")
    db.execute(f"DELETE FROM summaries WHERE {REVIEW_PREDICATE}")
    for table in LEGACY_TABLES:
        db.execute(f"DELETE FROM {table}")
