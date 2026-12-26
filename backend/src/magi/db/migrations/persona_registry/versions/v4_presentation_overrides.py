"""Keep localized display edits separate from authored persona resources."""

from alembic import op
import sqlalchemy as sa

revision = "v4_presentation_overrides"
down_revision = "v3_shared_presets"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = sa.inspect(op.get_bind()).get_columns("personas")
    if "presentation_json" not in {column["name"] for column in columns}:
        op.add_column("personas", sa.Column("presentation_json", sa.Text(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("personas", "presentation_json")
