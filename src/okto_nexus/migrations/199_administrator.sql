-- The Administrator of Nexus is not one of the agents. The person chooses only its
-- harness, its model and how much it thinks.
CREATE TABLE administrator (
    administrator_id INTEGER PRIMARY KEY CHECK (administrator_id = 1),
    harness TEXT NOT NULL,
    model TEXT,
    thinking TEXT,
    -- The chat that is open now. The earlier ones stay as a record.
    conversation INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);

CREATE TABLE administrator_messages (
    message_id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation INTEGER NOT NULL,
    author TEXT NOT NULL CHECK (author IN ('person', 'administrator')),
    state TEXT NOT NULL CHECK (state IN ('working', 'done', 'failed', 'stopped')),
    body TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE INDEX administrator_messages_by_chat ON administrator_messages(conversation, message_id);
-- It does one request at a time.
CREATE UNIQUE INDEX administrator_works_once ON administrator_messages(state) WHERE state = 'working';

-- Every change that it made or asked for. ``calls`` is exactly what Nexus does.
CREATE TABLE administrator_actions (
    action_id INTEGER PRIMARY KEY AUTOINCREMENT,
    message_id INTEGER NOT NULL REFERENCES administrator_messages(message_id) ON DELETE CASCADE,
    operation TEXT NOT NULL,
    arguments TEXT NOT NULL,
    title TEXT NOT NULL,
    details TEXT NOT NULL,
    calls TEXT NOT NULL,
    -- Why the person had to allow it.
    reason TEXT,
    state TEXT NOT NULL CHECK (state IN ('waiting', 'running', 'done', 'failed', 'refused')),
    result TEXT,
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX administrator_actions_by_message ON administrator_actions(message_id);

-- The person can let an agent create other agents. They get the access of their creator.
ALTER TABLE agent_console_profiles ADD COLUMN creates_agents INTEGER NOT NULL DEFAULT 0;
ALTER TABLE agent_console_profiles ADD COLUMN created_by TEXT;
