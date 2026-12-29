"""SQLite storage for persistent agents and their native sessions."""

from __future__ import annotations

from ....domain.agent_console import ConsoleProfile, ConsoleTurn, NativeSession

_PROFILE = "agent_id, workspace_id, harness, model, instructions, permission_mode, answers_messages, nexus_tools, thinking"
_SESSION = "native_session_id, agent_id, workspace_id, harness, created_at, last_opened_at"
_SESSION_LIMIT = 50


def _profile(row) -> ConsoleProfile:
    *fields, answers, tools, thinking = row
    return ConsoleProfile(*fields, answers_messages=bool(answers), nexus_tools=bool(tools), thinking=thinking)


class SqliteAgentConsoleRepository:
    def profile(self, uow, agent_id):
        row = uow.connection.execute(
            f"SELECT {_PROFILE} FROM agent_console_profiles WHERE agent_id = ?", (agent_id,)).fetchone()
        return _profile(row) if row is not None else None

    def profiles(self, uow):
        columns = ", ".join("p." + name for name in _PROFILE.split(", "))
        return [(_profile(tuple(row)[:-1]), row[-1]) for row in uow.connection.execute(
            f"SELECT {columns}, w.root_realpath FROM agent_console_profiles p "
            "JOIN workspaces w USING (workspace_id) ORDER BY p.created_at, p.agent_id")]

    def save_profile(self, uow, profile, now):
        uow.connection.execute(
            f"INSERT INTO agent_console_profiles ({_PROFILE}, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET workspace_id=excluded.workspace_id, harness=excluded.harness, "
            "model=excluded.model, instructions=excluded.instructions, "
            "permission_mode=excluded.permission_mode, answers_messages=excluded.answers_messages, "
            "nexus_tools=excluded.nexus_tools, thinking=excluded.thinking, "
            "updated_at=excluded.updated_at",
            (profile.agent_id, profile.workspace_id, profile.harness, profile.model, profile.instructions,
             profile.permission_mode, int(profile.answers_messages), int(profile.nexus_tools), profile.thinking, now, now))

    # -- messages that ask for an answer ---------------------------------

    def enqueue_turn(self, uow, *, agent_id, message_id, stateless, final, now, tools=False):
        """Only an agent that answers messages receives a turn. ``tools``: and that has the Nexus tools."""
        return uow.connection.execute(
            "INSERT INTO agent_console_turns (agent_id, message_id, stateless, final, created_at) "
            "SELECT agent_id, ?, ?, ?, ? FROM agent_console_profiles WHERE agent_id = ? AND answers_messages = 1 "
            "AND nexus_tools >= ?", (message_id, int(stateless), int(final), now, agent_id, int(tools))).rowcount > 0

    def _waiting(self, uow, *, since, per_agent):
        """Unread messages of the agents that are below their hourly limit."""
        return [ConsoleTurn(row[0], row[1], bool(row[2]), *tuple(row)[3:8], final=bool(row[8]), direct=bool(row[9]))
                for row in uow.connection.execute(
            "SELECT t.turn_id, t.agent_id, t.stateless, m.message_id, m.workspace_id, m.from_agent_id, m.subject, "
            "m.body, t.final, COALESCE(CASE WHEN json_valid(m.target) THEN json_extract(m.target, '$.strategy') END, '') "
            "= 'direct' FROM agent_console_turns t JOIN messages m USING (message_id) JOIN agents a USING (agent_id) "
            "JOIN agent_console_profiles p USING (agent_id) JOIN message_deliveries d ON d.message_id = t.message_id "
            "AND d.recipient_agent_id = t.agent_id AND d.status = 'unread' "
            "WHERE t.state = 'waiting' AND a.is_active = 1 AND p.answers_messages = 1 AND (SELECT COUNT(*) FROM "
            "agent_console_turns r WHERE r.agent_id = t.agent_id AND r.started_at > ?) < ? ORDER BY t.turn_id",
            (since, per_agent))]

    def live_turns(self, uow, *, agents, since, per_agent):
        """The oldest waiting message of each agent with an open terminal."""
        first = {}
        for turn in self._waiting(uow, since=since, per_agent=per_agent):
            if turn.agent_id in agents and not turn.stateless:
                first.setdefault(turn.agent_id, turn)
        return list(first.values())

    def delivered(self, uow, turn_id, now):
        """The open conversation has it. It counts for the hourly limit too."""
        uow.connection.execute("UPDATE agent_console_turns SET state = 'answered', started_at = ?, finished_at = ? "
                               "WHERE turn_id = ?", (now, now, turn_id))

    def claim_turns(self, uow, *, busy, terminals, limit, since, per_agent, now):
        """Oldest waiting turn of each free agent. An open terminal holds the
        turns that continue its conversation, but not the stateless ones."""
        # A person or a client that already read the message took it over.
        uow.connection.execute(
            "UPDATE agent_console_turns SET state = 'skipped', finished_at = ? WHERE state = 'waiting' "
            "AND NOT EXISTS (SELECT 1 FROM message_deliveries d WHERE d.message_id = agent_console_turns.message_id "
            "AND d.recipient_agent_id = agent_console_turns.agent_id AND d.status = 'unread')", (now,))
        claimed, taken = [], set(busy)
        for turn in self._waiting(uow, since=since, per_agent=per_agent):
            if turn.final and not turn.direct:
                if turn.agent_id not in terminals:  # It stays unread in the inbox.
                    self.set_turn(uow, turn.turn_id, "skipped", now)
                continue
            if len(claimed) >= limit:
                break
            if turn.agent_id in taken or (turn.agent_id in terminals and not turn.stateless):
                continue
            taken.add(turn.agent_id)
            uow.connection.execute("UPDATE agent_console_turns SET state = 'running', started_at = ? WHERE turn_id = ?",
                                   (now, turn.turn_id))
            claimed.append(turn)
        return claimed

    def interrupted_turns(self, uow):
        return [ConsoleTurn(row[0], row[1], bool(row[2]), *tuple(row)[3:8], final=bool(row[8]))
                for row in uow.connection.execute(
            "SELECT t.turn_id, t.agent_id, t.stateless, m.message_id, m.workspace_id, m.from_agent_id, m.subject, "
            "m.body, t.final FROM agent_console_turns t JOIN messages m USING (message_id) WHERE t.state = 'running' "
            "ORDER BY t.turn_id")]

    def set_turn(self, uow, turn_id, state, now):
        waiting = state == "waiting"
        uow.connection.execute(
            "UPDATE agent_console_turns SET state = ?, started_at = CASE WHEN ? THEN NULL ELSE started_at END, "
            "finished_at = ? WHERE turn_id = ?", (state, waiting, None if waiting else now, turn_id))

    def answer(self, uow, *, agent_id, message_id):
        """``(state, answer)`` of one message, or ``None``."""
        row = uow.connection.execute(
            "SELECT t.state, (SELECT r.body FROM messages r WHERE r.parent_message_id = t.message_id "
            "AND r.from_agent_id = t.agent_id ORDER BY r.rowid DESC LIMIT 1) FROM agent_console_turns t "
            "WHERE t.agent_id = ? AND t.message_id = ?", (agent_id, message_id)).fetchone()
        return tuple(row) if row is not None else None

    def confirm_version(self, uow, *, harness, version, now):
        uow.connection.execute("INSERT OR IGNORE INTO agent_console_versions (harness, version, confirmed_at) "
                               "VALUES (?,?,?)", (harness, version, now))

    def confirmed_versions(self, uow):
        return {tuple(row) for row in uow.connection.execute("SELECT harness, version FROM agent_console_versions")}

    def drop_waiting_turns(self, uow, agent_id):
        uow.connection.execute("DELETE FROM agent_console_turns WHERE agent_id = ? AND state = 'waiting'", (agent_id,))

    def turn_counts(self, uow, *, since):
        """``{agent_id: (waiting, started since)}``"""
        return {row[0]: (row[1], row[2]) for row in uow.connection.execute(
            "SELECT agent_id, SUM(state = 'waiting'), SUM(COALESCE(started_at, '') > ?) "
            "FROM agent_console_turns GROUP BY agent_id", (since,))}

    def sessions(self, uow, agent_id):
        return [NativeSession(*row) for row in uow.connection.execute(
            f"SELECT {_SESSION} FROM agent_native_sessions WHERE agent_id = ? "
            "ORDER BY last_opened_at DESC, rowid DESC LIMIT ?", (agent_id, _SESSION_LIMIT))]

    def add_session(self, uow, *, native_session_id, profile, now):
        uow.connection.execute(
            f"INSERT INTO agent_native_sessions ({_SESSION}) VALUES (?,?,?,?,?,?)",
            (native_session_id, profile.agent_id, profile.workspace_id, profile.harness, now, now))

    def report_session(self, uow, *, native_session_id, profile, at):
        """Record a conversation that the person chose inside the harness. A
        conversation of another agent stays with that agent."""
        uow.connection.execute(
            f"INSERT INTO agent_native_sessions ({_SESSION}) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(native_session_id) DO UPDATE SET last_opened_at = excluded.last_opened_at "
            "WHERE agent_id = excluded.agent_id AND last_opened_at < excluded.last_opened_at",
            (native_session_id, profile.agent_id, profile.workspace_id, profile.harness, at, at))

    def touch_session(self, uow, native_session_id, now):
        uow.connection.execute(
            "UPDATE agent_native_sessions SET last_opened_at = ? WHERE native_session_id = ?",
            (now, native_session_id))
