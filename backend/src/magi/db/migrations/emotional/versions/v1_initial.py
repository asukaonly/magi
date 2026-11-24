"""Magi session micro-state baseline schema."""

from __future__ import annotations

from alembic import op

revision = "v1"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS session_micro_states (
    persona_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    state_tag  TEXT NOT NULL,
    reason     TEXT NOT NULL,
    ttl_turns  INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    last_outcome_id TEXT NOT NULL DEFAULT '',
    session_ref TEXT NOT NULL DEFAULT '',
    reason_refs_json TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (persona_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_session_micro_states_updated
    ON session_micro_states(updated_at DESC);

CREATE TABLE IF NOT EXISTS persona_outcome_receipts (
    persona_id  TEXT NOT NULL,
    outcome_id  TEXT NOT NULL,
    effect_kind TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    PRIMARY KEY (persona_id, outcome_id, effect_kind)
);
"""

DROP_SQL = """
DROP TABLE IF EXISTS persona_outcome_receipts;

DROP INDEX IF EXISTS idx_session_micro_states_updated;

DROP TABLE IF EXISTS session_micro_states;
"""


def upgrade() -> None:
    op.get_bind().connection.executescript(SCHEMA_SQL)


def downgrade() -> None:
    op.get_bind().connection.executescript(DROP_SQL)
