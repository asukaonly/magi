"""Decouple the reflection identity from the editor's optimistic version."""

from alembic import op
import sqlalchemy as sa

revision = "v2_identity_revision"
down_revision = "v1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if "identity_revision" not in {col["name"] for col in sa.inspect(bind).get_columns("personas")}:
        op.add_column("personas", sa.Column("identity_revision", sa.REAL(), nullable=False, server_default="0"))
    # The old journal used this exact float. Leave earlier, superseded versions invalid.
    bind.exec_driver_sql("UPDATE personas SET identity_revision = updated_at WHERE identity_revision = 0")


def downgrade() -> None:
    op.drop_column("personas", "identity_revision")
