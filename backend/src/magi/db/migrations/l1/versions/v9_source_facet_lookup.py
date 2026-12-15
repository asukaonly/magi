"""Support exact facet lookup across all providers without a source catalog."""

from alembic import op

revision = "v9_source_facet_lookup"
down_revision = "v8_owner_history_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE INDEX idx_l1_facet_lookup "
        "ON l1_source_facets(facet_name, normalized_text_value, source, event_id)"
    )


def downgrade() -> None:
    op.execute("DROP INDEX idx_l1_facet_lookup")
