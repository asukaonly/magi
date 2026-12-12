"""Bind journaled work to the original connection grant and sync operation."""

from alembic import op

revision = "v4"
down_revision = "v3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE source_batches ADD COLUMN backfill_key TEXT")
    op.execute("ALTER TABLE source_batches ADD COLUMN connection_revision INTEGER")
    op.execute("""
        UPDATE source_batches SET connection_revision=(
            SELECT revision FROM source_connections
            WHERE source_connections.connection_id=source_batches.connection_id
        )
    """)
    op.execute("""
        CREATE INDEX idx_source_versions_receipt_event
        ON source_versions(json_extract(receipt_json, '$.event_id'))
    """)


def downgrade() -> None:
    raise RuntimeError("Removing source grant bindings would allow stale work to resume")
