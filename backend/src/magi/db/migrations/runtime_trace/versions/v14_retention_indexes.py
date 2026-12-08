"""Index operational retention cutoffs for bounded cleanup."""

from alembic import op

revision = "v14"
down_revision = "v13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE INDEX idx_trace_turn_retention ON trace_turns(started_at_ms)")
    op.execute("CREATE INDEX idx_run_plan_retention ON run_plans(created_at_ms)")
    op.execute("CREATE INDEX idx_run_manifest_retention ON agent_run_manifests(created_at_ms)")
    op.execute("CREATE INDEX idx_runtime_notification_retention ON runtime_notifications(created_at_ms)")
    op.execute("CREATE INDEX idx_read_notification_retention ON user_notifications(created_at_ms) WHERE status != 'unread'")
    op.execute("CREATE INDEX idx_receipt_retention ON plugin_rpc_receipts(issued_at_ms)")
    op.execute("CREATE INDEX idx_ingress_retention ON plugin_ingress_events(status, COALESCE(processed_at_ms, created_at_ms))")


def downgrade() -> None:
    op.execute("DROP INDEX idx_trace_turn_retention")
    op.execute("DROP INDEX idx_run_plan_retention")
    op.execute("DROP INDEX idx_run_manifest_retention")
    op.execute("DROP INDEX idx_runtime_notification_retention")
    op.execute("DROP INDEX idx_read_notification_retention")
    op.execute("DROP INDEX idx_receipt_retention")
    op.execute("DROP INDEX idx_ingress_retention")
