"""Invalidate derived entity vectors atomically with names and evidence."""

from alembic import op

revision = "v77_entity_index"
down_revision = "v76_chat_followup"
branch_labels = None
depends_on = None

_STATEMENTS = [
    "ALTER TABLE entity_catalog ADD COLUMN embedding_revision BLOB",
    "ALTER TABLE entity_catalog ADD COLUMN embedding_input_profile_id TEXT",
    """CREATE INDEX pending_entity_embeddings ON entity_catalog(entity_id)
       WHERE embedding_status = 'pending'""",
]
_TRIGGERS = []

# Changes to confidence, timestamps or mention counts alone do not change
# either the input text or its authorization. Fence ABA edits with a nonce.
for table, columns in (
    ("entity_catalog", ("canonical_name", "entity_type")),
    ("entity_aliases", ("entity_id", "alias_text", "normalized_alias")),
    ("entity_name_evidence", ("entity_id", "name_kind", "display_name", "event_id")),
):
    for action in (("UPDATE",) if table == "entity_catalog" else ("INSERT", "UPDATE", "DELETE")):
        name = f"invalidate_vectors_{table}_{action.lower()}"
        condition = ""
        target = "OLD.entity_id" if action == "DELETE" else "NEW.entity_id"
        if action == "UPDATE":
            condition = "WHEN " + " OR ".join(f"OLD.{col} IS NOT NEW.{col}" for col in columns)
            target = "OLD.entity_id, NEW.entity_id"
        _TRIGGERS.append(name)
        _STATEMENTS.append(f"""
            CREATE TRIGGER {name} AFTER {action} ON {table} {condition}
            BEGIN
                UPDATE entity_catalog
                SET embedding_status='pending', embedding_revision=randomblob(16),
                    embedding_profile_id=NULL, last_embedded_at=NULL
                WHERE entity_id IN ({target}) AND embedding_status <> 'disabled';
            END
        """)

SCHEMA_SQL = ";\n".join(_STATEMENTS) + ";"


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.get_bind().exec_driver_sql(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP INDEX pending_entity_embeddings")
    op.execute("ALTER TABLE entity_catalog DROP COLUMN embedding_input_profile_id")
    op.execute("ALTER TABLE entity_catalog DROP COLUMN embedding_revision")
