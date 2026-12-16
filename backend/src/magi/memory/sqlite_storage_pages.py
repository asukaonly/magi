"""Opt-in page accounting for local databases. No data rows are returned."""

from collections import Counter
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
import sqlite3

from .storage_usage import StoragePages

# Registry tables, chunk metadata and physical vector tables are one cost.
_VECTOR_TABLES = {
    "embedding_profiles", "l1_event_chunks", "l1_event_embedding_state",
    "l1_event_chunk_vectors", "l2_entity_vectors", "l2_edge_vectors",
    "l3_summary_chunks", "l3_summary_chunk_vectors", "l4_skill_chunks",
    "l4_skill_chunk_vectors", "retained_vectors",
}
_VECTOR_PREFIXES = ("l1_event_vec_", "l2_entity_vec_", "l2_edge_vec_", "l3_summary_chunk_vec_", "l4_skill_chunk_vec_")
_FTS_PREFIXES = ("l1_events_fts_", "episodes_fts_", "l3_summaries_fts_", "l4_skills_fts_")


def inspect_database_pages(paths: list[Path], interrupted: Callable[[], bool]) -> StoragePages | None:
    """Sum one read snapshot per database, never presenting partial readings as exact."""
    totals: Counter[str] = Counter()
    try:
        for path in paths:
            if interrupted():
                return None
            uri = f"{path.absolute().as_uri()}?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
                db.set_progress_handler(interrupted, 500)
                db.execute("PRAGMA query_only = ON")
                db.execute("BEGIN")
                page_size = db.execute("PRAGMA page_size").fetchone()[0]
                totals["reusable"] += db.execute("PRAGMA freelist_count").fetchone()[0] * page_size
                parents = dict(db.execute("SELECT name,tbl_name FROM sqlite_master WHERE type='index'"))
                for name, size in db.execute("SELECT name,pgsize FROM dbstat WHERE aggregate=TRUE"):
                    table = parents.get(name, name)
                    if table in _VECTOR_TABLES or table.startswith(_VECTOR_PREFIXES):
                        totals["vectors"] += size
                    elif table.startswith(_FTS_PREFIXES):
                        totals["full_text"] += size
                    elif name in parents:
                        totals["other_indexes"] += size
    except (OSError, sqlite3.Error):
        # Some distributed SQLite builds do not expose dbstat.
        return None
    return StoragePages(
        vectors=totals["vectors"], full_text=totals["full_text"],
        other_indexes=totals["other_indexes"], reusable=totals["reusable"],
    )
