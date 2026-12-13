"""Start a new, user-confirmed experience domain after an empty-domain check."""

from alembic import op

revision = "v68_experience_curation"
down_revision = "v67_source_redactions"
branch_labels = None
depends_on = None

LEGACY_TABLES = (
    "experience_chapters",
    "experience_drafts",
    "experience_seed_evidence",
    "experience_seeds",
    "experience_key_events",
    "experience_members",
    "experiences",
)
CURATION_TABLES = ("experience_dependencies", "experience_feedback", "experience_receipts", "experience_cover_reclaims")
REVIEW_PREDICATE = """
    CASE WHEN json_valid(insight_metadata)
    THEN trim(json_extract(insight_metadata, '$.source_experience_id')) != ''
    ELSE 0 END
"""

_DOMAIN_SQL = "".join(f"DROP TABLE {name};\n" for name in LEGACY_TABLES) + """
CREATE TABLE experiences (
    experience_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'candidate',
    title TEXT,
    time_start REAL NOT NULL,
    time_end REAL NOT NULL,
    experience_type TEXT,
    intent TEXT,
    outcome TEXT,
    magi_interpretation TEXT,
    narrative_score REAL NOT NULL DEFAULT 0.0,
    primary_entity_ids TEXT NOT NULL DEFAULT '[]',
    primary_place_ids TEXT NOT NULL DEFAULT '[]',
    primary_topic_keys TEXT NOT NULL DEFAULT '[]',
    source_episode_count INTEGER NOT NULL DEFAULT 0,
    source_event_count INTEGER NOT NULL DEFAULT 0,
    parent_experience_id TEXT,
    merged_into_experience_id TEXT,
    user_label TEXT,
    user_note TEXT,
    user_pinned INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_recomputed_at REAL,
    source_seed_id TEXT,
    user_cover_asset_ref TEXT,
    owner_id TEXT NOT NULL DEFAULT '',
    progress TEXT NOT NULL DEFAULT 'ongoing' CHECK(progress IN ('ongoing', 'completed')),
    structure_revision INTEGER NOT NULL DEFAULT 1 CHECK(structure_revision > 0),
    decision_revision INTEGER NOT NULL DEFAULT 1 CHECK(decision_revision > 0),
    review_rejected INTEGER NOT NULL DEFAULT 0 CHECK(review_rejected IN (0, 1))
);

CREATE TABLE experience_members (
    experience_id TEXT NOT NULL,
    member_type TEXT NOT NULL,
    member_id TEXT NOT NULL,
    occurred_at REAL,
    role TEXT NOT NULL DEFAULT 'core',
    confidence REAL NOT NULL DEFAULT 0.5,
    added_at REAL NOT NULL,
    PRIMARY KEY (experience_id, member_type, member_id)
);

CREATE TABLE experience_key_events (
    experience_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    role TEXT NOT NULL,
    reason TEXT,
    confidence REAL NOT NULL DEFAULT 0.5,
    added_at REAL NOT NULL,
    PRIMARY KEY (experience_id, event_id, role)
);

CREATE TABLE experience_seeds (
    seed_id TEXT PRIMARY KEY,
    seed_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'candidate',
    title TEXT,
    description TEXT,
    anchor_entity_ids TEXT NOT NULL DEFAULT '[]',
    anchor_place_ids TEXT NOT NULL DEFAULT '[]',
    anchor_topic_keys TEXT NOT NULL DEFAULT '[]',
    time_start REAL,
    time_end REAL,
    confidence REAL NOT NULL DEFAULT 0.0,
    created_by TEXT NOT NULL DEFAULT 'system',
    source_ref_type TEXT,
    source_ref_id TEXT,
    promoted_experience_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_evaluated_at REAL
);

CREATE TABLE experience_seed_evidence (
    seed_id TEXT NOT NULL,
    ref_type TEXT NOT NULL,
    ref_id TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'support',
    confidence REAL NOT NULL DEFAULT 0.5,
    reason TEXT,
    created_at REAL NOT NULL,
    PRIMARY KEY (seed_id, ref_type, ref_id, role)
);

CREATE TABLE experience_drafts (
    draft_id TEXT PRIMARY KEY,
    status TEXT NOT NULL DEFAULT 'editing',
    query_text TEXT NOT NULL,
    title TEXT NOT NULL,
    one_sentence_review TEXT NOT NULL,
    time_start REAL NOT NULL,
    time_end REAL NOT NULL,
    chapters_json TEXT NOT NULL DEFAULT '[]',
    selection_json TEXT NOT NULL DEFAULT '[]',
    possible_evidence_json TEXT NOT NULL DEFAULT '[]',
    excluded_evidence_json TEXT NOT NULL DEFAULT '[]',
    user_cover_asset_ref TEXT,
    owner_id TEXT NOT NULL DEFAULT '',
    target_experience_id TEXT,
    target_revision INTEGER,
    input_fingerprint TEXT NOT NULL DEFAULT '',
    created_experience_id TEXT,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE experience_chapters (
    experience_id TEXT NOT NULL,
    chapter_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    time_start REAL,
    time_end REAL,
    episode_ids_json TEXT NOT NULL DEFAULT '[]',
    event_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (experience_id, chapter_id)
);

CREATE INDEX idx_experiences_status_time
    ON experiences(status, time_start DESC, time_end DESC);

CREATE INDEX idx_experiences_parent
    ON experiences(parent_experience_id)
    WHERE parent_experience_id IS NOT NULL;

CREATE INDEX idx_experiences_merged_into
    ON experiences(merged_into_experience_id)
    WHERE merged_into_experience_id IS NOT NULL;

CREATE INDEX idx_experience_members_member
    ON experience_members(member_type, member_id, role);

CREATE INDEX idx_experience_key_events_event
    ON experience_key_events(event_id);

CREATE INDEX idx_experiences_source_seed
    ON experiences(source_seed_id)
    WHERE source_seed_id IS NOT NULL;

CREATE INDEX idx_experience_seeds_status_time
    ON experience_seeds(status, time_start DESC, time_end DESC);

CREATE INDEX idx_experience_seeds_source_ref
    ON experience_seeds(source_ref_type, source_ref_id)
    WHERE source_ref_type IS NOT NULL AND source_ref_id IS NOT NULL;

CREATE INDEX idx_experience_seed_evidence_ref
    ON experience_seed_evidence(ref_type, ref_id);

CREATE INDEX idx_experience_drafts_status_updated
    ON experience_drafts(status, updated_at DESC);

CREATE INDEX idx_experience_chapters_experience_position
    ON experience_chapters(experience_id, position);

CREATE TABLE experience_dependencies (
    experience_id TEXT NOT NULL,
    field TEXT NOT NULL,
    event_id TEXT NOT NULL,
    PRIMARY KEY (experience_id, field, event_id)
);
CREATE INDEX idx_experience_dependencies_event ON experience_dependencies(event_id, experience_id);

CREATE TABLE experience_feedback (
    owner_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    event_id TEXT NOT NULL,
    PRIMARY KEY (owner_id, kind, event_id)
);
CREATE INDEX idx_experience_feedback_event ON experience_feedback(event_id);

CREATE TABLE experience_receipts (
    owner_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    digest TEXT NOT NULL,
    experience_id TEXT NOT NULL,
    PRIMARY KEY (owner_id, request_id)
);
CREATE INDEX idx_experience_receipts_experience ON experience_receipts(experience_id);
CREATE TABLE experience_cover_reclaims (
    asset_ref TEXT PRIMARY KEY NOT NULL
);
CREATE INDEX idx_experiences_owner_time ON experiences(owner_id, status, time_start DESC, experience_id);
CREATE INDEX idx_experience_drafts_owner ON experience_drafts(owner_id, status, updated_at DESC, draft_id);
"""


# An asset can have several owners. Never unlink it in a database transaction.
_COVER_TRIGGERS = {
    f"queue_{table}_cover_{action}": f"""
        CREATE TRIGGER queue_{table}_cover_{action} AFTER {action} ON {table}
        WHEN OLD.user_cover_asset_ref LIKE 'manual-entry-asset://%'{condition}
        BEGIN
            INSERT OR IGNORE INTO experience_cover_reclaims(asset_ref) VALUES (OLD.user_cover_asset_ref);
        END
    """
    for table, active in (("experiences", "NEW.status != 'invalidated'"), ("experience_drafts", "NEW.status = 'editing'"))
    for action, condition in (
        ("DELETE", ""),
        ("UPDATE", f" AND (OLD.user_cover_asset_ref IS NOT NEW.user_cover_asset_ref OR NOT ({active}))"),
    )
}

SCHEMA_SQL = _DOMAIN_SQL + ";\n".join(_COVER_TRIGGERS.values()) + ";"


def _require_empty_domain(tables: tuple[str, ...]) -> None:
    db = op.get_bind()
    # Start the SQLite write transaction before checking the rows. Keep DDL
    # and Alembic's revision write in that transaction, including on Python 3.10.
    db.exec_driver_sql("UPDATE experiences SET status = status WHERE 0")
    if any(db.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first() for table in tables) or (
        db.exec_driver_sql(f"SELECT 1 FROM summaries WHERE {REVIEW_PREDICATE} LIMIT 1").first()
    ):
        raise ValueError(
            "Experience content requires an offline backup and explicit consent. "
            "Run python -m magi.db experience-cutover --root <data-root> to inspect it."
        )


def upgrade() -> None:
    _require_empty_domain(LEGACY_TABLES)
    db = op.get_bind()
    for statement in (*_DOMAIN_SQL.split(";"), *_COVER_TRIGGERS.values()):
        if statement.strip():
            db.exec_driver_sql(statement)


def downgrade() -> None:
    _require_empty_domain(LEGACY_TABLES + CURATION_TABLES)
    db = op.get_bind()
    for name in _COVER_TRIGGERS:
        db.exec_driver_sql(f"DROP TRIGGER {name}")
    for name in CURATION_TABLES:
        db.exec_driver_sql(f"DROP TABLE {name}")
    db.exec_driver_sql("DROP INDEX idx_experiences_owner_time")
    db.exec_driver_sql("DROP INDEX idx_experience_drafts_owner")
    db.exec_driver_sql("DROP INDEX idx_experience_members_member")
    db.exec_driver_sql("CREATE INDEX idx_experience_members_member ON experience_members(member_type, member_id)")
    for column in ("owner_id", "progress", "structure_revision", "decision_revision", "review_rejected"):
        db.exec_driver_sql(f"ALTER TABLE experiences DROP COLUMN {column}")
    db.exec_driver_sql("ALTER TABLE experience_members DROP COLUMN occurred_at")
    for column in ("owner_id", "target_experience_id", "target_revision", "input_fingerprint", "selection_json"):
        db.exec_driver_sql(f"ALTER TABLE experience_drafts DROP COLUMN {column}")
