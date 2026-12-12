"""Retain unresolved bounded source windows separately from the latest observation."""

import hashlib
import json

from alembic import op

revision = "v5"
down_revision = "v4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE source_coverage_gaps (
            connection_id TEXT NOT NULL, source_id TEXT NOT NULL,
            selection TEXT NOT NULL, start REAL NOT NULL, end REAL NOT NULL,
            checked_at REAL NOT NULL, CHECK (start < end),
            PRIMARY KEY(connection_id, source_id, selection, start),
            FOREIGN KEY(connection_id,source_id) REFERENCES source_checkpoints(connection_id,source_id)
        )
    """)
    db = op.get_bind()
    for connection, source, raw in db.exec_driver_sql("SELECT connection_id, source_id, coverage_json FROM source_coverage"):
        coverage = json.loads(raw)
        scope = coverage["scope"]
        if coverage["completeness"] == "complete" or scope["start"] is None or scope["end"] is None:
            continue
        key = [scope["query"], sorted(scope["containers"]), sorted(scope["object_ids"]), sorted(coverage["fields"])]
        selection = hashlib.sha256(json.dumps(key).encode()).hexdigest()
        db.exec_driver_sql("INSERT INTO source_coverage_gaps VALUES (?,?,?,?,?,?)",
                           (connection, source, selection, scope["start"], scope["end"], coverage["checked_at"]))


def downgrade() -> None:
    raise RuntimeError("Discarding historical gaps would overstate source coverage")
