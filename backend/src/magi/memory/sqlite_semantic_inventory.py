"""Metadata-only L1 inventory. Never encode documents or read vector values."""

from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from .archives.catalogue import snapshot
from .archives.sqlite_vectors import MAX_BLOCK_BYTES
from .event_contracts import MemoryDomain
from .storage_usage import SemanticInventory

_Interrupt = Callable[[], bool]
_ELIGIBLE = (int(MemoryDomain.USER_AUTHORED), int(MemoryDomain.EXTERNAL_ACTIVITY), int(MemoryDomain.INTERACTION))
_WHITESPACE = " \t\r\n\v\f\x1c\x1d\x1e\x1f\x85\xa0\u1680" + "".join(
    chr(code) for code in range(0x2000, 0x200B)
) + "\u2028\u2029\u202f\u205f\u3000"


@contextmanager
def _reader(path: Path, interrupted: _Interrupt) -> Iterator[sqlite3.Connection]:
    if interrupted() or path.is_symlink():
        raise OSError("Inventory unavailable")
    with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=ro", uri=True, timeout=0.25)) as db:
        db.set_progress_handler(interrupted, 500)
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        yield db


def _active(
    path: Path | None, interrupted: _Interrupt,
) -> tuple[int | None, int | None, int | None, int | None]:
    if path is None:
        return None, None, None, None
    total = None
    try:
        with _reader(path, interrupted) as db:
            total = int(db.execute("SELECT count(*) FROM fact_events WHERE deleted_at IS NULL").fetchone()[0])
            # The event/chunk index covers the join. Examine a short prefix only
            # for unchunked eligible bodies. Projection-only text can add more.
            parents, chunks, floor = db.execute(
                """SELECT count(*) FILTER(WHERE n>0), coalesce(sum(n),0), coalesce(sum(demand),0)
                   FROM (
                     SELECT count(c.event_id) AS n,
                       CASE WHEN e.memory_domain NOT IN (?,?,?) THEN 0
                            WHEN count(c.event_id)>0 THEN count(c.event_id)
                            WHEN trim(substr(e.content,1,128),?)<>'' THEN 1 ELSE 0 END AS demand
                     FROM fact_events e NOT INDEXED
                     LEFT JOIN l1_event_chunks c ON c.event_id=e.event_id
                     WHERE e.deleted_at IS NULL GROUP BY e.id
                   )""",
                (*_ELIGIBLE, _WHITESPACE),
            ).fetchone()
            return total, int(parents), int(chunks), int(floor)
    except (sqlite3.Error, OSError):
        return total, None, None, None


def _archived(
    root: Path | None, files: list[Path], interrupted: _Interrupt,
) -> tuple[int | None, int | None, int | None]:
    if root is None or interrupted():
        return None, None, None
    total = parents = chunks = 0
    try:
        state = snapshot(root)
        if set(files) != set(state.paths):
            return None, None, None
        for path in state.paths:
            with _reader(path, interrupted) as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                if "archived_l1_events" not in tables:
                    if "archived_l3_summaries" in tables and "retained_vectors" not in tables:
                        continue
                    return None, None, None
                total += int(db.execute("SELECT count(event_id) FROM archived_l1_events").fetchone()[0])
                # Portable archives deliberately omit this table. Reading length
                # of a SQLite BLOB does not materialize its contents.
                if "retained_vectors" in tables:
                    count, blocks = db.execute(
                        """SELECT count(*), coalesce(sum(v.chunks),0)
                           FROM retained_vectors v JOIN archived_l1_events e USING(event_id)
                           WHERE typeof(v.embedding)='blob' AND typeof(v.dimension)='integer'
                             AND typeof(v.chunks)='integer' AND v.dimension>0 AND v.chunks>0
                             AND length(v.profile_id)>0 AND length(v.embedding)<=?
                             AND length(v.embedding)=4*v.dimension*v.chunks""",
                        (MAX_BLOCK_BYTES,),
                    ).fetchone()
                    parents += int(count)
                    chunks += int(blocks)
        if interrupted() or state != snapshot(root):
            return None, None, None
    except (sqlite3.Error, OSError):
        return None, None, None
    return total, parents, chunks


def inspect_semantics(
    active: Path | None, archive: Path | None, files: list[Path],
    dimension: int | None, interrupted: _Interrupt,
) -> SemanticInventory:
    """Report physical counts. Missing inputs never contribute a guessed zero."""
    events, parents, chunks, floor = _active(active, interrupted)
    archived, vectors, retained = _archived(archive, files, interrupted)
    estimate = None
    if dimension and floor is not None and retained is not None:
        estimate = (floor + retained) * dimension * 4
    return SemanticInventory(
        active_events=events, active_chunk_events=parents, active_chunks=chunks,
        active_chunk_floor=floor, archived_events=archived, archived_vector_events=vectors,
        archived_chunks=retained, dimension=dimension, estimated_vector_bytes=estimate,
    )
