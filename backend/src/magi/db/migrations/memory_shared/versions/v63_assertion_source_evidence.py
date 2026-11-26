"""Index assertion provenance and recover completed evidence withdrawals."""

from __future__ import annotations

from alembic import op

revision = "v63_assertion_source_evidence"
down_revision = "v62_graph_source_evidence"
branch_labels = None
depends_on = None


_INDEXES = {
    "idx_tom_assertions_claim": "tom_trait_assertions(claim_fingerprint)",
    "idx_tom_assertions_authority": "tom_trait_assertions(authority_ref) WHERE authority_ref IS NOT NULL",
    "idx_l2_claim_route_value": """
        l2_claim_projection_outcomes(
            target_slot_key, CAST(json_extract(details_json, '$.value_fingerprint') AS TEXT), claim_id
        ) WHERE target_kind = 'route' AND outcome = 'routed' AND invalidated_at IS NULL
    """,
    "idx_l2_projected_assertion_target": """
        l2_claim_projection_outcomes(target_id, claim_id)
        WHERE target_kind = 'assertion' AND outcome = 'projected' AND invalidated_at IS NULL
    """,
}


_RAW_EVENTS = """
    json_each(CASE WHEN NOT json_valid(assertion.evidence_events) THEN '[]'
                   WHEN json_type(assertion.evidence_events) = 'text'
                    AND json_valid(json_extract(assertion.evidence_events, '$'))
                       THEN json_extract(assertion.evidence_events, '$')
                   ELSE assertion.evidence_events END)
"""


def _index_untracked(condition: str) -> str:
    return f"""
        INSERT INTO tom_assertion_untracked_evidence(assertion_id, event_id)
        SELECT assertion.assertion_id, trim(CAST(raw.value AS TEXT))
        FROM tom_trait_assertions AS assertion, {_RAW_EVENTS} AS raw
        WHERE {condition} AND raw.value IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM tom_assertion_evidence_memberships AS member
            WHERE member.assertion_id = assertion.assertion_id
              AND member.claim_fingerprint = assertion.claim_fingerprint
              AND member.event_id = trim(CAST(raw.value AS TEXT))
        ) ON CONFLICT(assertion_id, event_id) DO NOTHING
    """


_UPDATE_SNAPSHOT = _index_untracked("assertion.assertion_id = NEW.assertion_id")
_RESTORE_MEMBER_REF = _index_untracked("""
    assertion.assertion_id = OLD.assertion_id AND assertion.claim_fingerprint = OLD.claim_fingerprint
    AND trim(CAST(raw.value AS TEXT)) = OLD.event_id
""")
_DROP_MEMBER_REF = """
    DELETE FROM tom_assertion_untracked_evidence
    WHERE assertion_id = NEW.assertion_id AND event_id = NEW.event_id AND EXISTS (
        SELECT 1 FROM tom_trait_assertions AS assertion
        WHERE assertion.assertion_id = NEW.assertion_id AND assertion.claim_fingerprint = NEW.claim_fingerprint
    )
"""
_TRIGGERS = {
    "trg_assertion_raw_insert": f"""
        AFTER INSERT ON tom_trait_assertions BEGIN
            DELETE FROM tom_assertion_untracked_evidence WHERE assertion_id = NEW.assertion_id;
            {_UPDATE_SNAPSHOT}; END
    """,
    "trg_assertion_raw_update": f"""
        AFTER UPDATE OF assertion_id, evidence_events, claim_fingerprint ON tom_trait_assertions
        WHEN OLD.assertion_id IS NOT NEW.assertion_id OR OLD.evidence_events IS NOT NEW.evidence_events
          OR OLD.claim_fingerprint IS NOT NEW.claim_fingerprint BEGIN
            DELETE FROM tom_assertion_untracked_evidence WHERE assertion_id = OLD.assertion_id;
            {_UPDATE_SNAPSHOT}; END
    """,
    "trg_assertion_raw_delete": """
        AFTER DELETE ON tom_trait_assertions BEGIN
            DELETE FROM tom_assertion_untracked_evidence WHERE assertion_id = OLD.assertion_id;
            DELETE FROM tom_assertion_evidence_memberships WHERE assertion_id = OLD.assertion_id; END
    """,
    "trg_assertion_member_insert": f"""
        AFTER INSERT ON tom_assertion_evidence_memberships BEGIN {_DROP_MEMBER_REF}; END
    """,
    "trg_assertion_member_delete": f"""
        AFTER DELETE ON tom_assertion_evidence_memberships BEGIN {_RESTORE_MEMBER_REF}; END
    """,
    "trg_assertion_member_update": f"""
        AFTER UPDATE ON tom_assertion_evidence_memberships
        WHEN OLD.assertion_id IS NOT NEW.assertion_id OR OLD.claim_fingerprint IS NOT NEW.claim_fingerprint
          OR OLD.event_id IS NOT NEW.event_id BEGIN {_RESTORE_MEMBER_REF}; {_DROP_MEMBER_REF}; END
    """,
}

_SCHEMA = (
    *(
        f"CREATE INDEX IF NOT EXISTS {name} ON {expression}"
        for name, expression in _INDEXES.items()
    ),
    """CREATE TABLE IF NOT EXISTS tom_assertion_untracked_evidence (
        assertion_id TEXT NOT NULL REFERENCES tom_trait_assertions(assertion_id) ON DELETE CASCADE,
        event_id TEXT NOT NULL,
        PRIMARY KEY(assertion_id, event_id)
    ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS idx_tom_untracked_event
       ON tom_assertion_untracked_evidence(event_id, assertion_id)""",
    """CREATE TABLE IF NOT EXISTS tom_assertion_evidence_memberships (
        assertion_id TEXT NOT NULL REFERENCES tom_trait_assertions(assertion_id) ON DELETE CASCADE,
        claim_fingerprint TEXT NOT NULL,
        event_id TEXT NOT NULL,
        PRIMARY KEY(assertion_id, claim_fingerprint, event_id)
    ) WITHOUT ROWID""",
    """CREATE INDEX IF NOT EXISTS idx_tom_memberships_event
       ON tom_assertion_evidence_memberships(event_id, claim_fingerprint)""",
    *(
        f"CREATE TRIGGER IF NOT EXISTS {name} {definition}"
        for name, definition in _TRIGGERS.items()
    ),
)

_BACKFILL_WITHDRAWALS = """
    UPDATE memory_claim_evidence_events AS ledger SET support_withdrawn_at = applied.withdrawn_at
    FROM (
        SELECT rules.claim_fingerprint, links.event_id, MIN(links.created_at) AS withdrawn_at
        FROM memory_forget_claim_rules AS rules
        JOIN memory_forget_evidence_events AS links ON links.rule_id = rules.rule_id
        WHERE rules.target_kind = 'assertion' GROUP BY rules.claim_fingerprint, links.event_id
    ) AS applied
    WHERE ledger.target_kind = 'assertion' AND ledger.claim_fingerprint = applied.claim_fingerprint
      AND ledger.event_id = applied.event_id AND ledger.support_withdrawn_at IS NULL
"""

# The bounded snapshot is positive evidence of ownership even when the event was
# observed outside the validity period of the materialized assertion.
_BACKFILL_SNAPSHOT_MEMBERSHIPS = f"""
    INSERT INTO tom_assertion_evidence_memberships(assertion_id, claim_fingerprint, event_id)
    SELECT assertion.assertion_id, assertion.claim_fingerprint, ledger.event_id
    FROM tom_trait_assertions AS assertion, {_RAW_EVENTS} AS raw
    JOIN memory_claim_evidence_events AS ledger
      ON ledger.target_kind = 'assertion' AND ledger.claim_fingerprint = assertion.claim_fingerprint
     AND ledger.event_id = trim(CAST(raw.value AS TEXT)) AND ledger.support_withdrawn_at IS NULL
    WHERE raw.value IS NOT NULL ON CONFLICT DO NOTHING
"""

# Older ledgers did not record the accepting row. A shared value can recur in
# different periods. Only infer a missing link when the owner is unambiguous.
_BACKFILL_LEDGER_MEMBERSHIPS = """
    WITH owners AS (
        SELECT assertion_id, claim_fingerprint, COALESCE(valid_from, first_inferred_at) AS start_at,
               valid_to, COUNT(*) OVER (PARTITION BY claim_fingerprint) AS owner_count
        FROM tom_trait_assertions WHERE COALESCE(claim_fingerprint, '') != ''
    )
    INSERT INTO tom_assertion_evidence_memberships(assertion_id, claim_fingerprint, event_id)
    SELECT MIN(owners.assertion_id), ledger.claim_fingerprint, ledger.event_id
    FROM owners JOIN memory_claim_evidence_events AS ledger
      ON ledger.target_kind = 'assertion' AND ledger.claim_fingerprint = owners.claim_fingerprint
    WHERE ledger.support_withdrawn_at IS NULL
      AND (owners.owner_count = 1 OR (
          (owners.valid_to IS NULL OR ledger.observed_from < owners.valid_to)
          AND ledger.observed_to >= owners.start_at
      ))
      AND NOT EXISTS (
          SELECT 1 FROM tom_assertion_evidence_memberships AS explicit
          WHERE explicit.claim_fingerprint = ledger.claim_fingerprint AND explicit.event_id = ledger.event_id
      )
      AND NOT EXISTS (
          SELECT 1 FROM memory_correction_evidence_events AS governed
          JOIN memory_correction_rules AS rule ON rule.correction_id = governed.correction_id
          WHERE governed.event_id = ledger.event_id AND governed.target_kind = 'assertion'
            AND rule.claim_fingerprint = ledger.claim_fingerprint
            AND rule.rule_kind IN ('block_claim', 'scope_only')
            AND ledger.created_at >= rule.created_at
            AND (rule.effective_from IS NULL OR ledger.observed_at >= rule.effective_from)
            AND (rule.effective_to IS NULL OR ledger.observed_at < rule.effective_to)
      )
    GROUP BY ledger.claim_fingerprint, ledger.event_id HAVING COUNT(*) = 1
    ON CONFLICT DO NOTHING
"""


def schema_sql_for_fresh_database() -> str:
    return ";\n".join(_SCHEMA) + ";"


def upgrade() -> None:
    db = op.get_bind()
    with db.begin_nested():
        for statement in _SCHEMA:
            db.exec_driver_sql(statement)
        db.exec_driver_sql(_BACKFILL_WITHDRAWALS)
        db.exec_driver_sql(_BACKFILL_SNAPSHOT_MEMBERSHIPS)
        db.exec_driver_sql(_BACKFILL_LEDGER_MEMBERSHIPS)
        db.exec_driver_sql(_index_untracked("1"))


def downgrade() -> None:
    db = op.get_bind()
    with db.begin_nested():
        if db.exec_driver_sql(
            """SELECT 1 FROM memory_claim_evidence_events
               WHERE target_kind = 'assertion' AND support_withdrawn_at IS NOT NULL LIMIT 1"""
        ).first():
            raise RuntimeError("Cannot downgrade retained assertion evidence withdrawals")
        for name in _TRIGGERS:
            db.exec_driver_sql(f"DROP TRIGGER {name}")
        db.exec_driver_sql("DROP TABLE tom_assertion_untracked_evidence")
        db.exec_driver_sql("DROP TABLE tom_assertion_evidence_memberships")
        for name in _INDEXES:
            db.exec_driver_sql(f"DROP INDEX {name}")
