"""Retain twelve-hour cache writes without inventing historical counts."""

from alembic import op
import sqlalchemy as sa


revision = "v4"
down_revision = "v3"
branch_labels = None
depends_on = None

_TABLES = ("llm_usage", "llm_usage_rollups", "llm_cache_observations")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("cache_write_12h_tokens", sa.Integer(), nullable=True))


def downgrade() -> None:
    for table in reversed(_TABLES):
        with op.batch_alter_table(table) as batch:
            batch.drop_column("cache_write_12h_tokens")
