"""Adopt the frequency-admission counter and event receipts into memory.db."""

import re

from alembic import op

revision = "v66_promotion_counter"
down_revision = "v65_catalog_name_revision"
branch_labels = None
depends_on = None

_COUNTER = "l2_promotion_counter"
_SEEN = "l2_promotion_seen"
_COLUMNS = {
    _COUNTER: (
        "source_type TEXT NOT NULL",
        "key TEXT NOT NULL",
        "count INTEGER NOT NULL DEFAULT 0",
        "promoted INTEGER NOT NULL DEFAULT 0",
        "first_seen REAL NOT NULL",
        "last_seen REAL NOT NULL",
        "promoted_at REAL",
        "last_llm_extracted_at REAL",
    ),
    _SEEN: ("event_id TEXT PRIMARY KEY", "seen_at REAL NOT NULL", "admitted INTEGER NOT NULL DEFAULT 0"),
}
_INDEXES = {
    "idx_l2_promotion_promoted_at": "l2_promotion_counter(promoted_at)",
    "idx_l2_promotion_last_seen": "l2_promotion_counter(promoted, last_seen)",
    "idx_l2_promotion_seen_at": "l2_promotion_seen(seen_at)",
}


def _table_sql(name: str, count: int) -> str:
    columns = list(_COLUMNS[name][:count])
    if name == _COUNTER:
        columns.append("PRIMARY KEY (source_type, key)")
    return f"CREATE TABLE {name} ( {', '.join(columns)} )"


def _signature(sql: str) -> str:
    # Historical ALTER TABLE statements changed spacing next to commas and parentheses.
    return re.sub(r"\s*([(),])\s*", r"\1", " ".join(sql.lower().split()))


def legacy_schema_object(kind: str, name: str, table: str, sql: str) -> bool:
    """Match only DDL shipped by the counter before Alembic owned its schema."""
    if not sql.isascii():
        return False
    if kind == "table" and name == table and name in _COLUMNS:
        first_version = 6 if name == _COUNTER else 2
        return any(
            _signature(sql) == _signature(_table_sql(name, count))
            for count in range(first_version, len(_COLUMNS[name]) + 1)
        )
    if kind == "index" and name in _INDEXES:
        target = _INDEXES[name]
        return target.partition("(")[0] == table and _signature(sql) == _signature(
            f"CREATE INDEX {name} ON {target}"
        )
    return False


_TABLE_SQL = {name: _table_sql(name, len(columns)) for name, columns in _COLUMNS.items()}
_INDEX_SQL = [f"CREATE INDEX IF NOT EXISTS {name} ON {target}" for name, target in _INDEXES.items()]
SCHEMA_SQL = ";\n".join([
    *(sql.replace("CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1) for sql in _TABLE_SQL.values()),
    *_INDEX_SQL,
])


def upgrade() -> None:
    db = op.get_bind()
    db.exec_driver_sql("SAVEPOINT adopt_promotion_tables")
    try:
        for name, sql in _TABLE_SQL.items():
            previous = db.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (name,)
            ).scalar()
            if previous is None:
                db.exec_driver_sql(sql)
            elif " ".join(previous.split()).lower() != sql.lower():
                if not legacy_schema_object("table", name, name, previous):
                    raise ValueError(f"Unrecognized promotion table definition: {name}")
                # Recreate the table with exactly the schema a fresh installation gets.
                # Defaults supply columns absent from older counters and replay receipts.
                count = len(db.exec_driver_sql(f"PRAGMA table_info({name})").all())
                columns = ", ".join(column.split()[0] for column in _COLUMNS[name][:count])
                old = f"v66_old_{name}"
                db.exec_driver_sql(f"ALTER TABLE {name} RENAME TO {old}")
                db.exec_driver_sql(sql)
                db.exec_driver_sql(f"INSERT INTO {name} ({columns}) SELECT {columns} FROM {old}")
                db.exec_driver_sql(f"DROP TABLE {old}")
        for name, target in _INDEXES.items():
            sql = f"CREATE INDEX {name} ON {target}"
            previous = db.exec_driver_sql(
                "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
            ).scalar()
            if previous is not None and " ".join(previous.split()).lower() != sql.lower():
                db.exec_driver_sql(f"DROP INDEX {name}")
                previous = None
            if previous is None:
                db.exec_driver_sql(sql)
    except BaseException:
        db.exec_driver_sql("ROLLBACK TO adopt_promotion_tables")
        raise
    finally:
        db.exec_driver_sql("RELEASE adopt_promotion_tables")


def downgrade() -> None:
    for name in _COLUMNS:
        op.execute(f"DROP TABLE {name}")
