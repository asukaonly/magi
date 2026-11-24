"""Magi growth memory baseline schema."""

from __future__ import annotations

from alembic import op

revision = "v1"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS milestones (
    id          TEXT PRIMARY KEY,
    type        TEXT NOT NULL,
    title       TEXT NOT NULL,
    description TEXT NOT NULL,
    timestamp   REAL NOT NULL,
    metadata    TEXT NOT NULL,
    persona_id  TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS relationships (
    user_id            TEXT NOT NULL,
    depth              REAL NOT NULL,
    first_interaction  REAL NOT NULL,
    last_interaction   REAL NOT NULL,
    total_interactions INTEGER NOT NULL,
    interaction_types  TEXT NOT NULL,
    sentiment_score    REAL NOT NULL,
    trust_level        REAL NOT NULL,
    notes              TEXT NOT NULL,
    updated_at         REAL NOT NULL,
    persona_id         TEXT NOT NULL DEFAULT '',
    active_dates       TEXT NOT NULL DEFAULT '[]',
    PRIMARY KEY (persona_id, user_id)
);

CREATE TABLE IF NOT EXISTS relationship_norms (
    norm_id            TEXT PRIMARY KEY,
    persona_id         TEXT NOT NULL,
    user_id            TEXT NOT NULL,
    category           TEXT NOT NULL,
    content            TEXT NOT NULL,
    evidence_text      TEXT NOT NULL DEFAULT '',
    confidence         REAL NOT NULL DEFAULT 0.8,
    source_turn_id     TEXT NOT NULL DEFAULT '',
    source_session_ref TEXT NOT NULL DEFAULT '',
    source_refs_json   TEXT NOT NULL DEFAULT '[]',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    CHECK (category IN ('style', 'boundary', 'shared_moment'))
);

CREATE TABLE IF NOT EXISTS growth_statistics (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS persona_outcome_receipts (
    persona_id  TEXT NOT NULL,
    outcome_id  TEXT NOT NULL,
    effect_kind TEXT NOT NULL,
    user_id     TEXT NOT NULL,
    created_at  REAL NOT NULL,
    PRIMARY KEY (persona_id, outcome_id, effect_kind)
);

CREATE TABLE IF NOT EXISTS persona_reflections (
    id                  TEXT PRIMARY KEY,
    user_id             TEXT NOT NULL,
    persona_id          TEXT NOT NULL,
    topic               TEXT NOT NULL,
    content_json        TEXT NOT NULL,
    evidence_json       TEXT NOT NULL,
    persona_revision    REAL NOT NULL,
    governance_revision TEXT NOT NULL,
    created_at          REAL NOT NULL,
    status              TEXT NOT NULL DEFAULT 'active',
    shared_at           REAL,
    CHECK (status IN ('active', 'dismissed', 'stale'))
);

CREATE TABLE IF NOT EXISTS persona_reflection_runs (
    run_key    TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL,
    persona_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    status     TEXT NOT NULL,
    attempts   INTEGER NOT NULL DEFAULT 1,
    CHECK (status IN ('running', 'completed', 'failed', 'stale'))
);

CREATE INDEX IF NOT EXISTS idx_milestones_timestamp
    ON milestones(timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_milestones_persona
    ON milestones(persona_id, timestamp DESC);

CREATE INDEX IF NOT EXISTS idx_relationships_updated
    ON relationships(updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_relationships_persona
    ON relationships(persona_id, user_id);

CREATE INDEX IF NOT EXISTS idx_relationship_norms_owner
    ON relationship_norms(persona_id, user_id, updated_at DESC);

CREATE INDEX IF NOT EXISTS idx_relationship_norms_source_turn
    ON relationship_norms(source_turn_id);

CREATE INDEX IF NOT EXISTS idx_reflections_owner
    ON persona_reflections(user_id, persona_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_reflection_runs_owner
    ON persona_reflection_runs(user_id, persona_id, created_at DESC);
"""

DROP_SQL = """
DROP INDEX IF EXISTS idx_reflection_runs_owner;
DROP INDEX IF EXISTS idx_reflections_owner;
DROP INDEX IF EXISTS idx_relationship_norms_source_turn;
DROP INDEX IF EXISTS idx_relationship_norms_owner;
DROP INDEX IF EXISTS idx_relationships_persona;
DROP INDEX IF EXISTS idx_relationships_updated;
DROP INDEX IF EXISTS idx_milestones_persona;
DROP INDEX IF EXISTS idx_milestones_timestamp;

DROP TABLE IF EXISTS persona_reflection_runs;
DROP TABLE IF EXISTS persona_reflections;
DROP TABLE IF EXISTS persona_outcome_receipts;
DROP TABLE IF EXISTS growth_statistics;
DROP TABLE IF EXISTS relationship_norms;
DROP TABLE IF EXISTS relationships;
DROP TABLE IF EXISTS milestones;
"""


def upgrade() -> None:
    op.get_bind().connection.executescript(SCHEMA_SQL)


def downgrade() -> None:
    op.get_bind().connection.executescript(DROP_SQL)
