-- The phones that the person allowed. A removed one stays until it knows it, at most seven days.
CREATE TABLE phones (
    phone_id     TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    model        TEXT NOT NULL,
    public_key   TEXT NOT NULL UNIQUE,      -- P-256, base64url of SubjectPublicKeyInfo
    relay_pass   TEXT NOT NULL,             -- Each entry gives it back. It opens nothing in Nexus.
    app_version  TEXT NOT NULL,
    created_at   TEXT NOT NULL,
    last_seen_at TEXT,                      -- NULL: allowed, but it never entered.
    removed_at   REAL                       -- Unix seconds
);
-- One row for each command, written before it starts. Without a status it runs, or Nexus ended meanwhile.
CREATE TABLE phone_commands (
    phone_id   TEXT NOT NULL,
    command_id TEXT NOT NULL,
    method     TEXT NOT NULL,
    target     TEXT NOT NULL,               -- Path and query
    status     INTEGER,
    answer     BLOB,
    created_at REAL NOT NULL,               -- Unix seconds
    PRIMARY KEY (phone_id, command_id)
) WITHOUT ROWID;
CREATE INDEX phone_commands_age ON phone_commands(created_at);
