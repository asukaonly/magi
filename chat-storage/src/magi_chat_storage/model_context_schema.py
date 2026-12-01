"""SQLite tables and indices for model context revisions, surfaces and call boundaries."""

MODEL_CONTEXT_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS chat_model_context_heads (
    session_id TEXT COLLATE NOCASE PRIMARY KEY,
    generation INTEGER NOT NULL DEFAULT 1 CHECK (generation > 0),
    revision INTEGER NOT NULL DEFAULT 0 CHECK (revision >= 0),
    accepted_revision INTEGER NOT NULL DEFAULT 0 CHECK (accepted_revision >= 0),
    last_sequence_no INTEGER NOT NULL DEFAULT 0 CHECK (last_sequence_no >= 0),
    updated_at_ms INTEGER NOT NULL,
    CHECK (accepted_revision <= revision)
);

CREATE TABLE IF NOT EXISTS chat_model_context_events (
    event_id TEXT PRIMARY KEY,
    session_id TEXT COLLATE NOCASE NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    sequence_no INTEGER NOT NULL CHECK (sequence_no > 0),
    operation TEXT NOT NULL,
    item_kind TEXT NOT NULL,
    item_json TEXT NOT NULL,
    turn_id TEXT,
    run_id TEXT,
    step_index INTEGER CHECK (step_index IS NULL OR step_index >= 0),
    created_at_ms INTEGER NOT NULL,
    UNIQUE (session_id, generation, sequence_no)
);
CREATE INDEX IF NOT EXISTS idx_chat_model_context_events_session_sequence
    ON chat_model_context_events(session_id, generation, sequence_no);
CREATE INDEX IF NOT EXISTS idx_chat_model_context_events_turn
    ON chat_model_context_events(session_id, turn_id, sequence_no);

CREATE TABLE IF NOT EXISTS chat_model_context_revisions (
    session_id TEXT COLLATE NOCASE NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    revision INTEGER NOT NULL CHECK (revision > 0),
    parent_revision INTEGER NOT NULL CHECK (parent_revision >= 0),
    branch_kind TEXT NOT NULL CHECK (branch_kind IN ('accepted', 'working')),
    run_id TEXT,
    item_count INTEGER NOT NULL CHECK (item_count >= 0),
    created_at_ms INTEGER NOT NULL,
    PRIMARY KEY (session_id, generation, revision)
);

CREATE TABLE IF NOT EXISTS chat_model_context_surface_nodes (
    session_id TEXT COLLATE NOCASE NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    revision INTEGER NOT NULL CHECK (revision > 0),
    position INTEGER NOT NULL CHECK (position >= 0),
    event_sequence_no INTEGER NOT NULL CHECK (event_sequence_no > 0),
    PRIMARY KEY (session_id, generation, revision, position),
    UNIQUE (session_id, generation, revision, event_sequence_no)
);

CREATE TABLE IF NOT EXISTS chat_model_context_run_heads (
    session_id TEXT COLLATE NOCASE NOT NULL,
    run_id TEXT NOT NULL,
    turn_id TEXT,
    generation INTEGER NOT NULL CHECK (generation > 0),
    base_revision INTEGER NOT NULL CHECK (base_revision >= 0),
    working_revision INTEGER NOT NULL CHECK (working_revision >= 0),
    status TEXT NOT NULL CHECK (status IN ('active', 'accepted', 'abandoned')),
    updated_at_ms INTEGER NOT NULL,
    PRIMARY KEY (session_id, run_id),
    CHECK (working_revision >= base_revision)
);
CREATE INDEX IF NOT EXISTS idx_chat_model_context_run_heads_status
    ON chat_model_context_run_heads(session_id, status, updated_at_ms);

CREATE TABLE IF NOT EXISTS chat_model_context_epochs (
    epoch_id TEXT PRIMARY KEY,
    session_id TEXT COLLATE NOCASE NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    system_hash TEXT NOT NULL,
    system_prompt TEXT NOT NULL,
    tools_hash TEXT NOT NULL,
    tools_json TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL,
    UNIQUE (session_id, generation, system_hash, tools_hash)
);

CREATE TABLE IF NOT EXISTS chat_model_context_boundaries (
    boundary_id TEXT PRIMARY KEY,
    session_id TEXT COLLATE NOCASE NOT NULL,
    generation INTEGER NOT NULL CHECK (generation > 0),
    boundary_no INTEGER NOT NULL CHECK (boundary_no > 0),
    surface_revision INTEGER NOT NULL CHECK (surface_revision >= 0),
    epoch_id TEXT NOT NULL,
    boundary_kind TEXT NOT NULL,
    turn_id TEXT,
    run_id TEXT,
    step_index INTEGER CHECK (step_index IS NULL OR step_index >= 0),
    request_options_json TEXT NOT NULL DEFAULT '{}',
    created_at_ms INTEGER NOT NULL,
    UNIQUE (session_id, generation, boundary_no)
);
CREATE INDEX IF NOT EXISTS idx_chat_model_context_boundaries_turn
    ON chat_model_context_boundaries(session_id, turn_id, boundary_no);
"""
