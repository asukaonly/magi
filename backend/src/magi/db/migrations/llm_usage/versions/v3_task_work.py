"""Index adapter dispatches by their owning admission and branch."""

from alembic import op

revision = "v3"
down_revision = "v2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for name in ("root_kind", "root_id", "branch_id", "dispatch_id", "decision_id"):
        op.execute(f"ALTER TABLE llm_usage ADD COLUMN {name} TEXT")
    op.execute("ALTER TABLE llm_usage ADD COLUMN attempt INTEGER")
    op.execute("CREATE UNIQUE INDEX idx_usage_dispatch ON llm_usage(dispatch_id) WHERE dispatch_id IS NOT NULL")
    op.execute("CREATE INDEX idx_usage_root ON llm_usage(root_kind, root_id, branch_id) WHERE root_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP INDEX idx_usage_root")
    op.execute("DROP INDEX idx_usage_dispatch")
    for name in ("root_kind", "root_id", "branch_id", "dispatch_id", "decision_id", "attempt"):
        op.execute(f"ALTER TABLE llm_usage DROP COLUMN {name}")
