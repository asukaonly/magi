"""SQLite confirmation of durable, readable copies before active retirement."""
from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Any

from .catalogue import MAX_PAYLOAD_BYTES, _open, snapshot
from .sqlite_vectors import batch_day


def verify_transfer(root: Path, events: list[dict[str, Any]], archived_at: float) -> None:
    """Read through a new connection after commit and reject shadowed or incomplete originals."""
    expected = {event["event_id"]: event for event in events}
    if not expected:
        return
    day = batch_day(archived_at)
    filename = f"{day}.db"
    for path in snapshot(root).paths:
        if path.name < filename:
            break
        with closing(_open(path)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archived_l1_events'").fetchone():
                continue
            rows = db.execute(
                """SELECT event_id, archived_date, archived_at, event_timestamp, source, user_id,
                   CASE WHEN length(CAST(payload_json AS BLOB)) <= ? THEN payload_json END
                   FROM archived_l1_events WHERE event_id IN (SELECT value FROM json_each(?))""",
                (MAX_PAYLOAD_BYTES, json.dumps(list(expected))),
            )
            for key, date, stamp, occurred, source, user, payload in rows:
                original = expected.pop(key)
                if (path.name != filename or date != day or stamp != archived_at
                        or occurred != original["timestamp"] or source != original["source"]
                        or user != original.get("user_id") or payload is None
                        or json.loads(payload) != original):
                    raise OSError("Retained original failed transfer verification")
        if path.name == filename:
            break
    if expected:
        raise OSError("Retained original is missing after transfer")


def discard_partial_transfers(root: Path, event_ids: list[str]) -> None:
    """A previous interrupted archive must not reappear after the owner switches to deletion."""
    if not event_ids:
        return
    args = (json.dumps(event_ids),)
    where = "event_id IN (SELECT value FROM json_each(?))"
    for path in snapshot(root).paths:
        with closing(_open(path)) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='archived_l1_events'").fetchone():
                continue
            if not db.execute(f"SELECT 1 FROM archived_l1_events WHERE {where} LIMIT 1", args).fetchone():
                continue
        with closing(sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True)) as writer:
            writer.execute("PRAGMA synchronous=FULL")
            with writer:
                writer.execute(f"DELETE FROM archived_l1_events WHERE {where}", args)
