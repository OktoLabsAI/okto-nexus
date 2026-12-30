-- One persistent agent: which harness it uses, where it works and how it behaves.
CREATE TABLE agent_console_profiles (
    agent_id TEXT PRIMARY KEY REFERENCES agents(agent_id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(workspace_id) ON DELETE RESTRICT,
    harness TEXT NOT NULL,
    model TEXT,
    instructions TEXT,
    permission_mode TEXT,
    answers_messages INTEGER NOT NULL DEFAULT 0 CHECK (answers_messages IN (0, 1)),
    nexus_tools INTEGER NOT NULL DEFAULT 1 CHECK (nexus_tools IN (0, 1)),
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

-- Messages that ask a persistent agent for an answer. The row commits with the
-- message. A notice, a receipt and a final message never create one.
CREATE TABLE agent_console_turns (
    turn_id INTEGER PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES agents(agent_id) ON DELETE CASCADE,
    message_id TEXT NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
    stateless INTEGER NOT NULL DEFAULT 0 CHECK (stateless IN (0, 1)),
    state TEXT NOT NULL DEFAULT 'waiting'
        CHECK (state IN ('waiting', 'running', 'answered', 'failed', 'skipped')),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    UNIQUE (agent_id, message_id)
);
CREATE INDEX idx_agent_console_turns ON agent_console_turns(state, agent_id, turn_id);

-- Harness versions that connected on this machine.
CREATE TABLE agent_console_versions (
    harness TEXT NOT NULL,
    version TEXT NOT NULL,
    confirmed_at TEXT NOT NULL,
    PRIMARY KEY (harness, version)
);
