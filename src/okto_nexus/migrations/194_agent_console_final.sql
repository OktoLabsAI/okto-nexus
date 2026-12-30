-- A final message enters an open terminal, but it never starts the harness.
ALTER TABLE agent_console_turns ADD COLUMN final INTEGER NOT NULL DEFAULT 0 CHECK (final IN (0, 1));
