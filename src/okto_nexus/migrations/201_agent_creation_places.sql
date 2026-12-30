-- An agent that creates agents does it in its own folder, unless the person allows the other projects too.
ALTER TABLE agent_console_profiles ADD COLUMN creates_elsewhere INTEGER NOT NULL DEFAULT 0;
