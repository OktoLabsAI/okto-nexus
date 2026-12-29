"""SQLite storage for persistent agents and their native sessions."""

from __future__ import annotations

from ....domain.agent_console import ConsoleProfile, NativeSession

_PROFILE = "agent_id, workspace_id, harness, model, instructions, permission_mode"
_SESSION = "native_session_id, agent_id, workspace_id, harness, created_at, last_opened_at"
_SESSION_LIMIT = 50


class SqliteAgentConsoleRepository:
    def profile(self, uow, agent_id):
        row = uow.connection.execute(
            f"SELECT {_PROFILE} FROM agent_console_profiles WHERE agent_id = ?", (agent_id,)).fetchone()
        return ConsoleProfile(*row) if row is not None else None

    def profiles(self, uow):
        columns = ", ".join("p." + name for name in _PROFILE.split(", "))
        return [(ConsoleProfile(*tuple(row)[:6]), row[6]) for row in uow.connection.execute(
            f"SELECT {columns}, w.root_realpath FROM agent_console_profiles p "
            "JOIN workspaces w USING (workspace_id) ORDER BY p.created_at, p.agent_id")]

    def save_profile(self, uow, profile, now):
        uow.connection.execute(
            f"INSERT INTO agent_console_profiles ({_PROFILE}, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET workspace_id=excluded.workspace_id, harness=excluded.harness, "
            "model=excluded.model, instructions=excluded.instructions, "
            "permission_mode=excluded.permission_mode, updated_at=excluded.updated_at",
            (profile.agent_id, profile.workspace_id, profile.harness, profile.model, profile.instructions,
             profile.permission_mode, now, now))

    def sessions(self, uow, agent_id):
        return [NativeSession(*row) for row in uow.connection.execute(
            f"SELECT {_SESSION} FROM agent_native_sessions WHERE agent_id = ? "
            "ORDER BY last_opened_at DESC, rowid DESC LIMIT ?", (agent_id, _SESSION_LIMIT))]

    def add_session(self, uow, *, native_session_id, profile, now):
        uow.connection.execute(
            f"INSERT INTO agent_native_sessions ({_SESSION}) VALUES (?,?,?,?,?,?)",
            (native_session_id, profile.agent_id, profile.workspace_id, profile.harness, now, now))

    def touch_session(self, uow, native_session_id, now):
        uow.connection.execute(
            "UPDATE agent_native_sessions SET last_opened_at = ? WHERE native_session_id = ?",
            (now, native_session_id))
