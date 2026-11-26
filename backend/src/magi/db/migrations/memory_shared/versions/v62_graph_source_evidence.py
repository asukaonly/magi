"""Index relationship source lookups and retain evidence withdrawal timestamps."""

from __future__ import annotations

from alembic import op

revision = "v62_graph_source_evidence"
down_revision = "v61_source_records_forget_selector"
branch_labels = None
depends_on = None


_TABLES = (("knowledge_graph", "triple_id"), ("knowledge_graph_versions", "version_id"))
_COLUMN = "ALTER TABLE memory_claim_evidence_events ADD COLUMN support_withdrawn_at REAL"
_INDEXES = {
    "idx_kg_claim_fingerprint": "knowledge_graph(claim_fingerprint)",
    "idx_kg_versions_claim_fingerprint": (
        "knowledge_graph_versions(claim_fingerprint, governance_complete) WHERE governance_complete = 1"
    ),
    "idx_kg_authority_ref": "knowledge_graph(authority_ref) WHERE authority_ref IS NOT NULL",
    "idx_kg_versions_correction_id": (
        "knowledge_graph_versions(correction_id, governance_complete) WHERE governance_complete = 1 AND correction_id IS NOT NULL"
    ),
    "idx_memory_corrections_source_event": (
        "memory_corrections(source_event_id, correction_id) WHERE source_event_id IS NOT NULL"
    ),
    "idx_kg_updated_at": "knowledge_graph(updated_at)",
}


def _index_raw_evidence(table: str, key: str, condition: str, *, skip_if: str | None = None) -> str:
    governed = "edge.governance_complete = 1 AND" if key == "version_id" else ""
    skip = f"WHEN {skip_if} THEN '[]'" if skip_if else ""
    return f"""
        INSERT OR IGNORE INTO {table}_untracked_evidence({key}, event_id)
        SELECT edge.{key}, CAST(raw.value AS TEXT) FROM {table} AS edge,
            json_each(CASE {skip} WHEN json_valid(edge.evidence_event_ids)
                           THEN edge.evidence_event_ids ELSE '[]' END) AS raw
        WHERE {governed} {condition} AND raw.value IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM memory_claim_evidence_events AS ledger
            WHERE ledger.target_kind = 'edge' AND ledger.claim_fingerprint = edge.claim_fingerprint
              AND ledger.event_id = CAST(raw.value AS TEXT)
        )
    """


def _raw_index_schema(table: str, key: str) -> list[str]:
    index = f"{table}_untracked_evidence"
    insert = _index_raw_evidence(table, key, f"edge.{key} = NEW.{key}")
    fields = [key, "evidence_event_ids", "claim_fingerprint"]
    if key == "version_id":
        fields.append("governance_complete")
        # The version writer copies the current edge. Reuse its sparse index
        # when the evidence matches, instead of probing the ledger per raw ID.
        same_current_evidence = """EXISTS (
            SELECT 1 FROM knowledge_graph AS current WHERE current.triple_id = NEW.triple_id
              AND current.claim_fingerprint IS NEW.claim_fingerprint
              AND current.evidence_event_ids IS NEW.evidence_event_ids
        )"""
        insert = f"""
            INSERT OR IGNORE INTO {index}(version_id, event_id)
            SELECT NEW.version_id, event_id FROM knowledge_graph_untracked_evidence
            WHERE triple_id = NEW.triple_id AND NEW.governance_complete = 1 AND {same_current_evidence};
        """ + _index_raw_evidence(
            table, key, "edge.version_id = NEW.version_id", skip_if=same_current_evidence
        )
    changed = " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in fields)
    return [
        f"""CREATE TABLE IF NOT EXISTS {index} (
            {key} TEXT NOT NULL REFERENCES {table}({key}) ON DELETE CASCADE,
            event_id TEXT NOT NULL,
            PRIMARY KEY({key}, event_id)
        ) WITHOUT ROWID""",
        f"CREATE INDEX IF NOT EXISTS idx_{index}_event ON {index}(event_id, {key})",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{index}_insert AFTER INSERT ON {table} BEGIN
            DELETE FROM {index} WHERE {key} = NEW.{key};
            {insert};
        END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{index}_update AFTER UPDATE OF {', '.join(fields)} ON {table}
        WHEN {changed} BEGIN
            DELETE FROM {index} WHERE {key} = OLD.{key};
            {insert};
        END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_{index}_delete AFTER DELETE ON {table} BEGIN
            DELETE FROM {index} WHERE {key} = OLD.{key};
        END""",
    ]


def _ledger_triggers() -> list[str]:
    # Ledger writes precede normal graph writes. Only exceptions have raw index
    # entries. Rekey/delete may expose a raw reference previously covered by the ledger.
    remove = []
    restore = []
    for table, key in _TABLES:
        index = f"{table}_untracked_evidence"
        remove.append(
            f"""DELETE FROM {index} WHERE NEW.target_kind = 'edge' AND event_id = NEW.event_id
            AND EXISTS (SELECT 1 FROM {table} AS edge WHERE edge.{key} = {index}.{key}
                        AND edge.claim_fingerprint = NEW.claim_fingerprint);"""
        )
        restore.append(
            _index_raw_evidence(
                table,
                key,
                "OLD.target_kind = 'edge' AND edge.claim_fingerprint = OLD.claim_fingerprint "
                "AND CAST(raw.value AS TEXT) = OLD.event_id",
            )
            + ";"
        )
    remove_sql = "\n".join(remove)
    restore_sql = "\n".join(restore)
    return [
        f"""CREATE TRIGGER IF NOT EXISTS trg_kg_ledger_insert AFTER INSERT ON memory_claim_evidence_events
            WHEN NEW.target_kind = 'edge' BEGIN {remove_sql} END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_kg_ledger_delete AFTER DELETE ON memory_claim_evidence_events
            WHEN OLD.target_kind = 'edge' BEGIN {restore_sql} END""",
        f"""CREATE TRIGGER IF NOT EXISTS trg_kg_ledger_rekey
            AFTER UPDATE OF target_kind, claim_fingerprint, event_id ON memory_claim_evidence_events
            WHEN OLD.target_kind IS NOT NEW.target_kind OR OLD.claim_fingerprint IS NOT NEW.claim_fingerprint
                OR OLD.event_id IS NOT NEW.event_id
            BEGIN {restore_sql} {remove_sql} END""",
    ]


def _schema() -> list[str]:
    statements = [
        f"CREATE INDEX IF NOT EXISTS {name} ON {definition}"
        for name, definition in _INDEXES.items()
    ]
    for table, key in _TABLES:
        statements.extend(_raw_index_schema(table, key))
    return [*statements, *_ledger_triggers()]


_BACKFILL_WITHDRAWALS = """
    UPDATE memory_claim_evidence_events AS ledger
    SET support_withdrawn_at = matched.withdrawn_at
    FROM (
        SELECT rule.claim_fingerprint, link.event_id, MAX(link.created_at) AS withdrawn_at
        FROM memory_forget_claim_rules AS rule
        JOIN memory_forget_evidence_events AS link ON link.rule_id = rule.rule_id
        WHERE rule.target_kind = 'edge'
        GROUP BY rule.claim_fingerprint, link.event_id
    ) AS matched
    WHERE ledger.target_kind = 'edge' AND ledger.claim_fingerprint = matched.claim_fingerprint
      AND ledger.event_id = matched.event_id AND ledger.support_withdrawn_at IS NULL
"""


def schema_sql_for_fresh_database() -> str:
    return ";\n".join([_COLUMN, *_schema()]) + ";"


def upgrade() -> None:
    db = op.get_bind()
    with db.begin_nested():
        if "support_withdrawn_at" not in {
            row[1] for row in db.exec_driver_sql("PRAGMA table_info(memory_claim_evidence_events)")
        }:
            db.exec_driver_sql(_COLUMN)
        for statement in _schema():
            db.exec_driver_sql(statement)
        for table, key in _TABLES:
            db.exec_driver_sql(_index_raw_evidence(table, key, "1"))
        db.exec_driver_sql(_BACKFILL_WITHDRAWALS)


def downgrade() -> None:
    db = op.get_bind()
    with db.begin_nested():
        if db.exec_driver_sql(
            "SELECT 1 FROM memory_claim_evidence_events WHERE support_withdrawn_at IS NOT NULL LIMIT 1"
        ).first():
            raise RuntimeError("Cannot downgrade retained relationship evidence withdrawals")
        for operation in ("insert", "delete", "rekey"):
            db.exec_driver_sql(f"DROP TRIGGER trg_kg_ledger_{operation}")
        for table, _ in _TABLES:
            for operation in ("insert", "update", "delete"):
                db.exec_driver_sql(f"DROP TRIGGER trg_{table}_untracked_evidence_{operation}")
            db.exec_driver_sql(f"DROP TABLE {table}_untracked_evidence")
        for name in _INDEXES:
            db.exec_driver_sql(f"DROP INDEX {name}")
        db.exec_driver_sql(
            "ALTER TABLE memory_claim_evidence_events DROP COLUMN support_withdrawn_at"
        )
