-- One persistent agent: which harness it uses, where it works and how it behaves.
CREATE TABLE agent_console_profiles (
    agent_id TEXT PRIMARY KEY REFERENCES agents(agent_id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE RESTRICT,
    harness TEXT NOT NULL,
    model TEXT,
    instructions TEXT,
    permission_mode TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- Conversations live in the harness. Nexus keeps only the identity it needs to resume them.
CREATE TABLE agent_native_sessions (
    native_session_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE RESTRICT,
    harness TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_opened_at TEXT NOT NULL
);
CREATE INDEX idx_agent_native_sessions ON agent_native_sessions(agent_id, last_opened_at DESC);
