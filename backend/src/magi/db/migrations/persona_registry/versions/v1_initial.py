"""Magi persona registry baseline schema."""

from __future__ import annotations

from alembic import op

revision = "v1"
down_revision = None
branch_labels = None
depends_on = None

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS personas (
    persona_id         TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    slug               TEXT NOT NULL UNIQUE,
    locale             TEXT NOT NULL DEFAULT 'en',
    config_json        TEXT NOT NULL,
    avatar_path        TEXT,
    group_name         TEXT NOT NULL DEFAULT 'general',
    sort_order         INTEGER NOT NULL DEFAULT 0,
    is_builtin         INTEGER NOT NULL DEFAULT 0,
    seed_slug          TEXT,
    seed_user_modified INTEGER NOT NULL DEFAULT 0,
    description        TEXT NOT NULL DEFAULT '',
    created_at         REAL NOT NULL,
    updated_at         REAL NOT NULL,
    deleted_at         REAL
);

CREATE TABLE IF NOT EXISTS persona_active (
    id            INTEGER PRIMARY KEY CHECK (id = 1),
    persona_id    TEXT NOT NULL REFERENCES personas(persona_id)
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_personas_active_builtin_seed
    ON personas(seed_slug)
    WHERE is_builtin = 1 AND seed_slug IS NOT NULL AND deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS persona_reference_dossiers (
    persona_id             TEXT PRIMARY KEY REFERENCES personas(persona_id),
    reference_fingerprint  TEXT NOT NULL,
    grounding_status       TEXT NOT NULL,
    dossier_json           TEXT NOT NULL,
    created_at             REAL NOT NULL,
    updated_at             REAL NOT NULL
);
"""

DROP_SQL = """
DROP TABLE IF EXISTS persona_reference_dossiers;

DROP INDEX IF EXISTS uq_personas_active_builtin_seed;

DROP TABLE IF EXISTS persona_active;

DROP TABLE IF EXISTS personas;
"""


def upgrade() -> None:
    op.get_bind().connection.executescript(SCHEMA_SQL)


def downgrade() -> None:
    op.get_bind().connection.executescript(DROP_SQL)
