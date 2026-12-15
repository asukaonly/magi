"""SQLite archive schema shared by writers and vault validation."""

ARCHIVE_SCHEMA_SQL = {
    "archived_l1_events": (
        """
        CREATE TABLE IF NOT EXISTS archived_l1_events (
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
        CREATE INDEX IF NOT EXISTS idx_archived_l1_events_date
        ON archived_l1_events(archived_date, event_timestamp)
        """,
    ),
    "archived_l3_summaries": (
        """
        CREATE TABLE IF NOT EXISTS archived_l3_summaries (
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
        CREATE INDEX IF NOT EXISTS idx_archived_l3_summaries_date
        ON archived_l3_summaries(archived_date, period_end)
        """,
    ),
}

DEVICE_INDEX_SQL = {
    "retained_vectors": (
        """
        CREATE TABLE IF NOT EXISTS retained_vectors (
            event_id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL,
            dimension INTEGER NOT NULL,
            chunks INTEGER NOT NULL,
            embedding BLOB NOT NULL
        ) WITHOUT ROWID
        """,
        """
        CREATE TRIGGER IF NOT EXISTS release_retained_vectors AFTER DELETE ON archived_l1_events
        BEGIN
            DELETE FROM retained_vectors WHERE event_id=OLD.event_id;
        END
        """,
    ),
}
