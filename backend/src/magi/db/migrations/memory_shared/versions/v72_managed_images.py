"""Track device-bound uploads and enqueue displaced managed images."""

from alembic import op

revision = "v72_managed_images"
down_revision = "v71_detached_drafts"
branch_labels = None
depends_on = None

_UPLOADS = """
CREATE TABLE pending_image_uploads (
    asset_ref TEXT NOT NULL,
    client_id TEXT NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (asset_ref, client_id)
)"""
_EXPIRY = "CREATE INDEX idx_pending_image_expiry ON pending_image_uploads(expires_at)"

# All removal paths, including recovery and explicit forgetting, stage the
# previous references transactionally. Physical release rechecks every owner.
_TRIGGERS = {
    "queue_manual_images_delete": """
        CREATE TRIGGER queue_manual_images_delete AFTER DELETE ON manual_entries
        WHEN json_valid(OLD.attachments_json)
        BEGIN
            INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref)
            SELECT value FROM json_each(OLD.attachments_json)
            WHERE type='text' AND value LIKE 'manual-entry-asset://%';
        END""",
    "queue_manual_images_update": """
        CREATE TRIGGER queue_manual_images_update AFTER UPDATE OF attachments_json, deleted_at ON manual_entries
        WHEN OLD.deleted_at IS NULL AND json_valid(OLD.attachments_json)
          AND (NEW.deleted_at IS NOT NULL OR OLD.attachments_json IS NOT NEW.attachments_json)
        BEGIN
            INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref)
            SELECT value FROM json_each(OLD.attachments_json)
            WHERE type='text' AND value LIKE 'manual-entry-asset://%';
        END""",
}
for table, column, active in (
    ("timeline_cover_preferences", "asset_ref", "NEW.mode='asset'"),
    ("episodes", "representative_asset_ref", "NEW.status!='invalidated'"),
):
    for action, clause in (
        ("DELETE", ""),
        ("UPDATE", f" AND (OLD.{column} IS NOT NEW.{column} OR NOT ({active}))"),
    ):
        name = f"queue_{table}_image_{action.lower()}"
        _TRIGGERS[name] = f"""
            CREATE TRIGGER {name} AFTER {action} ON {table}
            WHEN OLD.{column} LIKE 'manual-entry-asset://%'{clause}
            BEGIN
                INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref) VALUES (OLD.{column});
            END"""

_STATEMENTS = (_UPLOADS, _EXPIRY, *_TRIGGERS.values())
SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("UPDATE experience_cover_reclaims SET asset_ref=asset_ref WHERE 0")
    for statement in _STATEMENTS:
        db.exec_driver_sql(statement)


def downgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("UPDATE experience_cover_reclaims SET asset_ref=asset_ref WHERE 0")
    if db.exec_driver_sql("SELECT 1 FROM pending_image_uploads LIMIT 1").first():
        raise ValueError("Pending uploads must be resolved before downgrade")
    for name in _TRIGGERS:
        db.exec_driver_sql(f"DROP TRIGGER {name}")
    db.exec_driver_sql("DROP TABLE pending_image_uploads")
