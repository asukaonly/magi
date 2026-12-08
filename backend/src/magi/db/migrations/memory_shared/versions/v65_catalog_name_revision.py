"""Track changes to the entity names and aliases used by graph grounding."""

from alembic import op

revision = "v65_catalog_name_revision"
down_revision = "v64_maintenance_indexes"
branch_labels = None
depends_on = None

_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS entity_catalog_name_revision (
        id INTEGER PRIMARY KEY CHECK (id = 1), revision BLOB NOT NULL
    )""",
    "INSERT OR IGNORE INTO entity_catalog_name_revision VALUES (1, randomblob(16))",
]
_TRIGGERS = []
for table, columns in (
    ("entity_catalog", ("entity_id", "canonical_name")),
    ("entity_aliases", ("entity_id", "alias_text")),
):
    for action in ("INSERT", "UPDATE", "DELETE"):
        name = f"trg_{table}_names_{action.lower()}"
        event = action
        condition = ""
        if action == "UPDATE":
            event += " OF " + ", ".join(columns)
            condition = "WHEN " + " OR ".join(f"OLD.{col} IS NOT NEW.{col}" for col in columns)
        _TRIGGERS.append(name)
        _STATEMENTS.append(f"""
            CREATE TRIGGER IF NOT EXISTS {name} AFTER {event} ON {table} {condition}
            BEGIN UPDATE entity_catalog_name_revision SET revision=randomblob(16) WHERE id=1; END
        """)

SCHEMA_SQL = ";\n".join(_STATEMENTS)


def upgrade() -> None:
    for statement in _STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for name in _TRIGGERS:
        op.execute(f"DROP TRIGGER {name}")
    op.execute("DROP TABLE entity_catalog_name_revision")
