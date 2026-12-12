"""Retain the first authorized date and advance existing photo checkpoints."""

import json
import math

from alembic import op

revision = "v6"
down_revision = "v5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE source_checkpoints ADD COLUMN selection_key TEXT")
    op.execute("ALTER TABLE source_checkpoints ADD COLUMN window_start REAL")
    # Convert a saved photo position exactly once. Never interpret an invalid
    # position as permission to restart from the beginning of the library.
    db = op.get_bind()
    rows = db.exec_driver_sql("""
        SELECT connection_id,source_id,source_type,cursor FROM source_checkpoints
        WHERE source_type IN ('photo_library_directory','photo_library_apple_photos')
          AND cursor IS NOT NULL
    """).fetchall()
    for connection, source, kind, raw in rows:
        try:
            old = json.loads(raw)
            if kind == "photo_library_directory" and isinstance(old, (float, int)) and not isinstance(old, bool):
                high = float(old)
            elif isinstance(old, dict) and old.get("version") == 1 and old.get("mode") == "incremental":
                high = float(old["modified_since"])
            elif isinstance(old, dict) and old.get("version") == 1 and old.get("mode") == "backfill":
                # Revisit the boundary second so tied assets are not silently lost.
                end = float(old["capture_before"])
                high = float(old.get("modified_since") or 0)
                if not math.isfinite(end) or not math.isfinite(high) or high < 0:
                    continue
                converted = {"version": 2, "mode": "backfill", "after": [-end, ""], "high": high}
                db.exec_driver_sql(
                    "UPDATE source_checkpoints SET cursor=? WHERE connection_id=? AND source_id=?",
                    (json.dumps(converted, sort_keys=True), connection, source),
                )
                continue
            else:
                continue
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if not math.isfinite(high) or high < 0:
            continue
        converted = {"version": 2, "mode": "incremental", "modified_since": high}
        db.exec_driver_sql(
            "UPDATE source_checkpoints SET cursor=? WHERE connection_id=? AND source_id=?",
            (json.dumps(converted, sort_keys=True), connection, source),
        )


def downgrade() -> None:
    raise RuntimeError("Dropping the live selection would change authorized collection windows")
