"""Assign one managed preset per identity without combining stored relationships."""

from alembic import op
import sqlalchemy as sa

revision = "v3_shared_presets"
down_revision = "v2_identity_revision"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "translations_json" not in {col["name"] for col in sa.inspect(bind).get_columns("personas")}:
        op.add_column("personas", sa.Column("translations_json", sa.Text(), nullable=False, server_default="{}"))

    for key in ("xiaoman", "qihao", "sichen_studio", "chichi"):
        # Preserve the active choice first, then an explicit edit. Prefer the
        # unsuffixed record on ties. Never transfer an ID or its memory.
        rows = bind.exec_driver_sql(
            """SELECT persona_id FROM personas
               WHERE is_builtin = 1 AND deleted_at IS NULL AND seed_slug IN (?, ?)
               ORDER BY persona_id IN (SELECT persona_id FROM persona_active) DESC,
                        seed_user_modified DESC, seed_slug = ? DESC""",
            (key, f"{key}_en", key),
        ).fetchall()
        for (duplicate_id,) in rows[1:]:
            bind.exec_driver_sql(
                "UPDATE personas SET is_builtin = 0, seed_slug = NULL WHERE persona_id = ?",
                (duplicate_id,),
            )
        # Tombstones share the key too, so reseeding either language respects deletion.
        bind.exec_driver_sql(
            "UPDATE personas SET seed_slug = ? WHERE is_builtin = 1 AND seed_slug = ?",
            (key, f"{key}_en"),
        )


def downgrade() -> None:
    raise NotImplementedError("Restore the registry backup to reverse a preset ownership migration")
