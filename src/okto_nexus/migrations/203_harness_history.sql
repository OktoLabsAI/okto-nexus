-- How much of the chat a conversation gets at its first start, when the agent had another harness before.
ALTER TABLE agent_native_sessions ADD COLUMN history TEXT CHECK (history IN ('short', 'medium', 'long'));
