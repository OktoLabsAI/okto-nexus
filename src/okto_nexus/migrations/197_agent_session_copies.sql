-- The session that a conversation was copied from. The harness makes the copy
-- when it opens the conversation for the first time.
ALTER TABLE agent_native_sessions ADD COLUMN copied_from TEXT;
