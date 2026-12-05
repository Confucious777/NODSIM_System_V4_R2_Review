"""Additive SQLite schema for V2 workflows in the existing Store database."""

DDL = """
CREATE TABLE IF NOT EXISTS workflow_v2_runs (
    workflow_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    request TEXT NOT NULL, config_hash TEXT NOT NULL, software_version TEXT NOT NULL,
    state TEXT NOT NULL, cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS workflow_v2_project ON workflow_v2_runs(project_id, created_at);
CREATE INDEX IF NOT EXISTS workflow_v2_active ON workflow_v2_runs(state, created_at);
CREATE TABLE IF NOT EXISTS workflow_v2_stages (
    workflow_id TEXT NOT NULL REFERENCES workflow_v2_runs(workflow_id),
    stage_id TEXT NOT NULL, position INTEGER NOT NULL,
    snapshot TEXT NOT NULL, input_hash TEXT NOT NULL,
    PRIMARY KEY (workflow_id, stage_id), UNIQUE (workflow_id, position)
);
CREATE TABLE IF NOT EXISTS workflow_v2_attempts (
    job_id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL, stage_id TEXT NOT NULL,
    attempt INTEGER NOT NULL, parent_job_id TEXT REFERENCES workflow_v2_attempts(job_id),
    state TEXT NOT NULL, error TEXT, execution TEXT, execution_hash TEXT,
    created_at TEXT NOT NULL, started_at TEXT, heartbeat_at TEXT, finished_at TEXT,
    UNIQUE (workflow_id, stage_id, attempt),
    FOREIGN KEY (workflow_id, stage_id) REFERENCES workflow_v2_stages(workflow_id, stage_id)
);
CREATE TABLE IF NOT EXISTS workflow_v2_events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    workflow_id TEXT NOT NULL REFERENCES workflow_v2_runs(workflow_id),
    job_id TEXT REFERENCES workflow_v2_attempts(job_id), stage_id TEXT,
    time TEXT NOT NULL, state TEXT NOT NULL, kind TEXT NOT NULL, error TEXT
);
CREATE INDEX IF NOT EXISTS workflow_v2_event_cursor ON workflow_v2_events(workflow_id, seq);
CREATE TABLE IF NOT EXISTS workflow_v2_results (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES workflow_v2_attempts(job_id),
    role TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL, size_bytes INTEGER NOT NULL, created_at TEXT NOT NULL,
    UNIQUE (job_id, role)
);
"""

CURRENT = """
SELECT a.*, s.snapshot, s.input_hash FROM workflow_v2_stages s
JOIN workflow_v2_attempts a ON a.job_id = (
    SELECT b.job_id FROM workflow_v2_attempts b
    WHERE b.workflow_id=s.workflow_id AND b.stage_id=s.stage_id
    ORDER BY b.attempt DESC LIMIT 1
)
WHERE s.workflow_id=? ORDER BY s.position
"""
