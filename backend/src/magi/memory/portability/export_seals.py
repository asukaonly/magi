"""Keep reversible source restrictions in readable packages and out of vault logic."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3

from ..sealed_originals import SealedOriginals
from .errors import MemoryPortabilityError

REVISION = "SELECT seal_revision FROM history_visibility WHERE singleton_id=1"


def export_seals(path: Path) -> SealedOriginals:
    """Inspect only the immutable export snapshot. Never change the live source."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        revision = db.execute(REVISION).fetchone()[0]
        rows = db.execute(
            "SELECT event_id,entry_id,owner_id,session_id,turn_id FROM timeline_seals"
        ).fetchall()
    return SealedOriginals(
        revision,
        frozenset(row[0] for row in rows),
        frozenset(row[1] for row in rows if row[1]),
        frozenset((row[2], row[3], row[4]) for row in rows if row[4]),
    )


@contextmanager
def publish_guard(live: Path | None, expected: SealedOriginals) -> Iterator[None]:
    """Serialize only the final rename with a seal or release on the running center."""
    if live is None:
        yield
        return
    with closing(sqlite3.connect(live.resolve().as_uri() + "?mode=rw", uri=True)) as db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute(REVISION).fetchone()[0] != expected.revision:
            raise MemoryPortabilityError(
                "export_visibility_changed",
                "Timeline visibility changed. Start a new export.",
                status_code=409,
            )
        yield


def seal_predicate(connection: sqlite3.Connection, table: str, seals: SealedOriginals) -> str:
    """Only source rows have enough identity to exclude an entire sealed turn."""
    if not seals.events:
        return "1"

    def allowed(
        event_id: str | None,
        source: str,
        source_item_id: str | None,
        user_id: str | None,
        session_id: str | None,
        turn_id: str | None,
    ) -> bool:
        return seals.allows(
            dict(
                event_id=event_id,
                source=source,
                source_item_id=source_item_id,
                user_id=user_id,
                session_id=session_id,
                turn_id=turn_id,
            )
        )

    connection.create_function("export_allowed", 6, allowed, deterministic=True)
    active = "export_allowed(event_id,source,source_item_id,user_id,session_id,turn_id)"
    if table == "fact_events":
        return active
    if table in ("l1_event_payload", "l1_event_entities", "l1_source_facets"):
        return "event_id IN (SELECT event_id FROM fact_events WHERE " + active + ")"
    if table == "manual_entries":
        return "export_allowed(l1_event_id,'manual_entry',entry_id,NULL,NULL,NULL)"
    if table == "archived_l1_events":
        return """export_allowed(event_id,source,json_extract(payload_json,'$.source_item_id'),
                  user_id,session_id,json_extract(payload_json,'$.turn_id'))"""
    # Aggregate, profile, audit and short-term fields can have hidden dependencies.
    return "0"
