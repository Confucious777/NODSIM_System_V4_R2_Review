CREATE TABLE IF NOT EXISTS v2_configs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id),
    kind TEXT NOT NULL,
    parent_id TEXT REFERENCES v2_configs(id),
    created_at TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS v2_config_project_kind ON v2_configs(project_id,kind,created_at);
