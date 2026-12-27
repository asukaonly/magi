"""Keep the task partition available after erasing an instruction."""

from hashlib import sha256
import json

from alembic import op
import sqlalchemy as sa

revision = "v82_task_scope"
down_revision = "v81_l4_attempts"
branch_labels = None
depends_on = None

SCHEMA_SQL = """
ALTER TABLE l4_task_defaults ADD COLUMN scope_digest TEXT;
CREATE INDEX idx_l4_default_scope ON l4_task_defaults(scope_digest);
"""


def upgrade() -> None:
    op.add_column("l4_task_defaults", sa.Column("scope_digest", sa.Text(), nullable=True))
    db = op.get_bind()
    rows = db.exec_driver_sql(
        """SELECT skill_id, optimized_params FROM l4_task_defaults JOIN procedural_skills USING(skill_id)
           WHERE skill_category='task_preference' AND deleted_at IS NULL AND json_valid(optimized_params)"""
    ).fetchall()
    for identity, encoded in rows:
        params = json.loads(encoded)
        if not isinstance(params, dict):
            continue
        scope = [params.get(k) for k in ("user_id", "persona_id", "task_category", "scope_words")]
        if all(isinstance(value, str) and value.strip() for value in scope):
            digest = sha256(json.dumps(scope, ensure_ascii=False).encode()).hexdigest()
            db.exec_driver_sql("UPDATE l4_task_defaults SET scope_digest=? WHERE skill_id=?", (digest, identity))
    op.create_index("idx_l4_default_scope", "l4_task_defaults", ["scope_digest"])


def downgrade() -> None:
    op.drop_index("idx_l4_default_scope", table_name="l4_task_defaults")
    op.drop_column("l4_task_defaults", "scope_digest")
