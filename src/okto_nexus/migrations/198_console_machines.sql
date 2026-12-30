-- Another computer that lends its harnesses to this Nexus. It keeps the key;
-- Nexus knows only its hash. A removed computer keeps its row while it has agents.
CREATE TABLE console_machines (
    machine_id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    key_hash TEXT NOT NULL UNIQUE,
    host_name TEXT,
    platform TEXT,
    connector_version TEXT,
    created_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL,
    removed_at TEXT
);

-- Where the harness of a persistent agent runs, and its project folder there.
-- Without a computer it runs on the one of Nexus.
ALTER TABLE agent_console_profiles ADD COLUMN machine_id TEXT REFERENCES console_machines(machine_id) ON DELETE RESTRICT;
ALTER TABLE agent_console_profiles ADD COLUMN folder TEXT;
