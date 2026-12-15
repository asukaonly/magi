"""The SQLite literal prefilter must preserve the full Unicode title predicate."""

from contextlib import closing
import sqlite3

from _shared.db_schema import apply_chain_schema
from magi.memory.l1.ports import EventHistoryQuery
from magi.memory.l1.storage.connection import _casefold
from magi.memory.l1.storage.event_queries import _history_statement


def test_title_prefilter_handles_escaped_keys_and_skips_unrelated_metadata(tmp_path):
    path = tmp_path / "events.db"
    apply_chain_schema("l1", path)
    metadata = {
        "empty": "{}",
        "null": None,
        "other": '{"origin": "Straße"}',
        "invalid": '{"title": "Straße"',
        "nested": '{"activity_snapshot":{"title":"Straße"}}',
        "fallback": '{"activity_snapshot":{"title":""},"title":"Straße"}',
        "shadowed": '{"activity_snapshot":{"title":"京都"},"title":"Straße"}',
        "unrelated": '{"other":{"title":"Straße"}}',
        "escaped": r'{"\u0074itle":"Straße"}',
        "body": "{}",
    }
    with closing(sqlite3.connect(path)) as db:
        db.executemany(
            """INSERT INTO fact_events(
                   event_id, timestamp, created_at, event_type, source, user_id, memory_domain,
                   content, author_type, content_type, l1_retrieval_scope, metadata_json
               ) VALUES (?, 10, 1, 'note', 'journal', 'owner', 1, ?, 1, 1, 2, ?)""",
            [(key, "Straße" if key == "body" else "text", value) for key, value in metadata.items()],
        )
        folds = []

        def fold(value):
            folds.append(value)
            return _casefold(value)

        db.create_function("magi_casefold", 1, fold, deterministic=True)
        db.row_factory = sqlite3.Row
        sql, args = _history_statement(EventHistoryQuery("owner", len(metadata), text="STRASS"))
        matches = {row["event_id"] for row in db.execute(sql, args)}
        expected = {"nested", "fallback", "body"}
        # Preserve the active SQLite build's lookup of escaped JSON path labels.
        if db.execute("SELECT json_extract(?, '$.title')", (metadata["escaped"],)).fetchone()[0]:
            expected.add("escaped")
        assert matches == expected
        assert len(folds) == len(metadata) + 5
