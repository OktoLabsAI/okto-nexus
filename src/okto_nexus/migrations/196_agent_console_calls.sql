-- Other agents can call this agent: a new session does one task, answers and ends.
ALTER TABLE agent_console_profiles ADD COLUMN accepts_calls INTEGER NOT NULL DEFAULT 0 CHECK (accepts_calls IN (0, 1));
-- An agent that receives messages at once already answered these calls.
UPDATE agent_console_profiles SET accepts_calls = answers_messages;
-- The handoff that a call works on. Nexus claims it and records its result.
ALTER TABLE agent_console_turns ADD COLUMN handoff_id TEXT;
