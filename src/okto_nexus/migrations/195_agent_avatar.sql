-- The face of an agent in the dashboard, like "face:okto" or "symbol:bug".
-- An agent without a row gets a face from its id. It is presentation, so it
-- stays out of the identity row that guards and sessions read.
CREATE TABLE agent_avatars (
    agent_id TEXT PRIMARY KEY REFERENCES agents(agent_id) ON DELETE CASCADE,
    avatar TEXT NOT NULL
);
