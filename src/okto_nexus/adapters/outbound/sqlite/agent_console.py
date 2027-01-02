"""SQLite storage for persistent agents and their native sessions."""

from __future__ import annotations

import json
from dataclasses import replace

from ....domain.agent_console import ConsoleProfile, ConsoleTurn, NativeSession
from ....domain.handoff import STATUS_REJECTED, TERMINAL_STATUSES
from ....domain.harness_history import HistoryEntry
from ....domain.message_files import request_words, work_files
from ....domain.messages import LIFECYCLE_NOTICE_KIND_PREFIX, READ_RECEIPT_KIND

# Nexus writes read receipts and handoff notices in the name of an agent.
_KIND = "COALESCE(CASE WHEN json_valid(m.body) THEN json_extract(m.body, '$.kind') END, '')"
_WRITTEN = f"{_KIND} <> '{READ_RECEIPT_KIND}' AND {_KIND} NOT GLOB '{LIFECYCLE_NOTICE_KIND_PREFIX}*'"
#: The work that a notice brought to this agent. An agent can write such a text too, so the handoff must name it.
_WORK = ("h.handoff_id = CASE WHEN json_valid(m.body) AND json_extract(m.body, '$.kind') = 'handoff.directed' "
         "THEN json_extract(m.body, '$.handoff_id') END AND json_valid(h.target) AND json_extract(h.target, '$.agent_id') = :agent")
_PROFILE = "agent_id, workspace_id, harness, model, instructions, permission_mode, answers_messages, nexus_tools, thinking, accepts_calls, machine_id, folder, creates_agents, created_by, creates_elsewhere"
_SESSION = "native_session_id, agent_id, workspace_id, harness, created_at, last_opened_at, copied_from, history"
_SESSION_LIMIT = 50
_TURN = ("t.turn_id, t.agent_id, t.stateless, m.message_id, m.workspace_id, m.from_agent_id, m.subject, m.body, t.final, "
         "COALESCE(CASE WHEN json_valid(m.target) THEN json_extract(m.target, '$.strategy') END, '') = 'direct', "
         "t.handoff_id, m.artifacts, t.started_at")
#: Another session of the agent can take over a message, but never a call.
_UNREAD = ("EXISTS (SELECT 1 FROM message_deliveries d WHERE d.message_id = t.message_id "
           "AND d.recipient_agent_id = t.agent_id AND d.status = 'unread')")


def _profile(row) -> ConsoleProfile:
    *fields, answers, tools, thinking, calls, machine_id, folder, creates_agents, created_by, elsewhere = row
    return ConsoleProfile(*fields, answers_messages=bool(answers), nexus_tools=bool(tools), thinking=thinking,
                          accepts_calls=bool(calls), machine_id=machine_id, folder=folder,
                          creates_agents=bool(creates_agents), created_by=created_by, creates_elsewhere=bool(elsewhere))


def _turn(row) -> ConsoleTurn:
    turn_id, agent_id, stateless, *message, final, direct, handoff_id, artifacts, started_at = row
    return ConsoleTurn(turn_id, agent_id, bool(stateless), *message, final=bool(final), direct=bool(direct),
                       handoff_id=handoff_id, artifacts=tuple(json.loads(artifacts or "[]")), started_at=started_at)


class SqliteAgentConsoleRepository:
    def profile(self, uow, agent_id):
        row = uow.connection.execute(
            f"SELECT {_PROFILE} FROM agent_console_profiles WHERE agent_id = ?", (agent_id,)).fetchone()
        return _profile(row) if row is not None else None

    def profiles(self, uow):
        columns = ", ".join("p." + name for name in _PROFILE.split(", "))
        return [(_profile(tuple(row)[:-1]), row[-1]) for row in uow.connection.execute(
            f"SELECT {columns}, COALESCE(p.folder, w.root_realpath) FROM agent_console_profiles p "
            "JOIN workspaces w USING (workspace_id) ORDER BY p.created_at, p.agent_id")]

    def save_profile(self, uow, profile, now):
        uow.connection.execute(
            f"INSERT INTO agent_console_profiles ({_PROFILE}, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(agent_id) DO UPDATE SET workspace_id=excluded.workspace_id, harness=excluded.harness, "
            "model=excluded.model, instructions=excluded.instructions, "
            "permission_mode=excluded.permission_mode, answers_messages=excluded.answers_messages, "
            "nexus_tools=excluded.nexus_tools, thinking=excluded.thinking, accepts_calls=excluded.accepts_calls, "
            "machine_id=excluded.machine_id, folder=excluded.folder, creates_agents=excluded.creates_agents, "
            "creates_elsewhere=excluded.creates_elsewhere, "
            "updated_at=excluded.updated_at",
            (profile.agent_id, profile.workspace_id, profile.harness, profile.model, profile.instructions,
             profile.permission_mode, int(profile.answers_messages), int(profile.nexus_tools), profile.thinking,
             int(profile.accepts_calls), profile.machine_id, profile.folder, int(profile.creates_agents),
             profile.created_by, int(profile.creates_elsewhere), now, now))

    def created_by(self, uow, agent_id):
        return uow.connection.execute("SELECT COUNT(*) FROM agent_console_profiles WHERE created_by = ?", (agent_id,)).fetchone()[0]

    # -- messages that ask for an answer ---------------------------------

    def call(self, uow, *, agent_id, message_id, now, final=False, handoff_id=None):
        """One task for a separate session. The caller checked that the agent accepts it."""
        uow.connection.execute("INSERT INTO agent_console_turns (agent_id, message_id, stateless, final, created_at, handoff_id) "
                               "VALUES (?, ?, 1, ?, ?, ?)", (agent_id, message_id, int(final), now, handoff_id))

    def enqueue_turn(self, uow, *, agent_id, message_id, final, now, tools=False):
        """Only an agent that answers messages receives a turn. ``tools``: and that has the Nexus tools."""
        return uow.connection.execute(
            "INSERT INTO agent_console_turns (agent_id, message_id, final, created_at) "
            "SELECT agent_id, ?, ?, ? FROM agent_console_profiles WHERE agent_id = ? AND answers_messages = 1 "
            "AND nexus_tools >= ?", (message_id, int(final), now, agent_id, int(tools))).rowcount > 0

    def reopen_turn(self, uow, *, agent_id, message_id):
        """One that runs at this moment stays as it is: it confirms the message itself. An open terminal
        ignores a turn that it already had, so the turn gets a new number. The earlier start counts for the hour."""
        uow.connection.execute(
            "UPDATE agent_console_turns SET turn_id = (SELECT MAX(turn_id) + 1 FROM agent_console_turns), state = 'waiting', "
            "finished_at = NULL WHERE agent_id = ? AND message_id = ? AND state <> 'running' AND agent_id IN "
            "(SELECT agent_id FROM agent_console_profiles WHERE answers_messages = 1)", (agent_id, message_id))
        return self.answer(uow, agent_id=agent_id, message_id=message_id) is not None

    def _waiting(self, uow, *, since, per_agent, online):
        """Waiting turns of the agents that are below their hourly limit. ``online`` are
        the other computers that are connected. The agents of the rest keep waiting."""
        return [_turn(row) for row in uow.connection.execute(
            f"SELECT {_TURN} FROM agent_console_turns t JOIN messages m USING (message_id) JOIN agents a USING (agent_id) "
            "JOIN agent_console_profiles p USING (agent_id) WHERE t.state = 'waiting' AND a.is_active = 1 "
            "AND (p.machine_id IS NULL OR p.machine_id IN (SELECT value FROM json_each(?))) "
            f"AND (t.stateless = 1 OR (p.answers_messages = 1 AND {_UNREAD})) AND (SELECT COUNT(*) FROM "
            "agent_console_turns r WHERE r.agent_id = t.agent_id AND r.started_at > ?) < ? ORDER BY t.turn_id",
            (json.dumps(sorted(online)), since, per_agent))]

    def live_turns(self, uow, *, agents, since, per_agent, online):
        """The oldest waiting message of each agent with an open terminal."""
        first = {}
        for turn in self._waiting(uow, since=since, per_agent=per_agent, online=online):
            if turn.agent_id in agents and not turn.stateless:
                first.setdefault(turn.agent_id, turn)
        return list(first.values())

    def delivered(self, uow, turn_id, now):
        """The open conversation has it. It counts for the hourly limit too."""
        uow.connection.execute("UPDATE agent_console_turns SET state = 'answered', started_at = ?, finished_at = ? "
                               "WHERE turn_id = ?", (now, now, turn_id))

    def claim_turns(self, uow, *, busy, terminals, limit, since, per_agent, now, online):
        """The oldest waiting turn of each free conversation, and every call. An
        open terminal holds the turns that continue its conversation."""
        # A person or a client that already read the message took it over.
        uow.connection.execute(
            "UPDATE agent_console_turns AS t SET state = 'skipped', finished_at = ? WHERE state = 'waiting' "
            f"AND stateless = 0 AND NOT {_UNREAD}", (now,))
        claimed, taken = [], set(busy)
        for turn in self._waiting(uow, since=since, per_agent=per_agent, online=online):
            if turn.final and not turn.direct and not turn.stateless:
                if turn.agent_id not in terminals:  # It stays unread in the inbox.
                    self.set_turn(uow, turn.turn_id, "skipped", now)
                continue
            if len(claimed) >= limit:
                break
            if not turn.stateless:
                if turn.agent_id in taken or turn.agent_id in terminals:
                    continue
                taken.add(turn.agent_id)
            uow.connection.execute("UPDATE agent_console_turns SET state = 'running', started_at = ? WHERE turn_id = ?",
                                   (now, turn.turn_id))
            claimed.append(replace(turn, started_at=now))
        return claimed

    def interrupted_turns(self, uow):
        return [_turn(row) for row in uow.connection.execute(
            f"SELECT {_TURN} FROM agent_console_turns t JOIN messages m USING (message_id) WHERE t.state = 'running' "
            "ORDER BY t.turn_id")]

    def turn(self, uow, turn_id):
        row = uow.connection.execute(f"SELECT {_TURN} FROM agent_console_turns t JOIN messages m USING (message_id) "
                                     "WHERE t.turn_id = ?", (turn_id,)).fetchone()
        return _turn(row) if row is not None else None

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

    def wrote_to(self, uow, *, agent_id, recipient_id, message_id, since):
        """Nexus writes the read receipts, the handoff notices and the answers of separate sessions in the name of
        the agent, so they do not count."""
        return uow.connection.execute(
            "SELECT 1 FROM messages m JOIN message_deliveries d ON d.message_id = m.message_id AND d.recipient_agent_id = ? "
            "LEFT JOIN messages parent ON parent.message_id = m.parent_message_id WHERE m.from_agent_id = ? AND m.created_at >= ? "
            f"AND {_WRITTEN} AND (parent.message_id IS NULL OR parent.created_at >= "
            "(SELECT created_at FROM messages WHERE message_id = ?)) AND NOT EXISTS (SELECT 1 FROM agent_console_turns t WHERE "
            "t.message_id = m.parent_message_id AND t.agent_id = m.from_agent_id AND t.stateless = 1) LIMIT 1",
            (recipient_id, agent_id, since, message_id)).fetchone() is not None

    def waits_for_others(self, uow, *, agent_id, since):
        # `delivered` gives both times of a turn the same value: an open terminal has the message, and its agent can
        # still answer. Another session ends its turn after its answer. Handoffs have their own state.
        return uow.connection.execute(
            "SELECT 1 FROM messages asked JOIN agent_console_turns t ON t.message_id = asked.message_id AND t.final = 0 "
            "AND t.handoff_id IS NULL AND (t.state IN ('waiting', 'running') OR (t.state = 'answered' AND t.started_at = "
            "t.finished_at)) WHERE asked.from_agent_id = ? AND asked.created_at >= ? AND NOT EXISTS "
            "(SELECT 1 FROM messages m JOIN message_deliveries d ON d.message_id = m.message_id AND d.recipient_agent_id = "
            f"asked.from_agent_id WHERE m.from_agent_id = t.agent_id AND m.created_at >= asked.created_at AND {_WRITTEN}) "
            "UNION ALL SELECT 1 FROM handoffs WHERE from_agent_id = ? AND created_at >= ? AND status NOT IN "
            "(SELECT value FROM json_each(?)) "
            # That answer, or another message, enters the terminal now.
            "UNION ALL SELECT 1 FROM agent_console_turns WHERE agent_id = ? AND state = 'waiting' AND stateless = 0 LIMIT 1",
            (agent_id, since, agent_id, since, json.dumps(sorted(TERMINAL_STATUSES)), agent_id)).fetchone() is not None

    def handoff_payload(self, uow, handoff_id):
        row = uow.connection.execute("SELECT payload FROM handoffs WHERE handoff_id = ?", (handoff_id,)).fetchone()
        return row[0] if row is not None else None

    def history(self, uow, agent_id, *, limit):
        """The newest messages of the chat of this agent, the newest first. Separate sessions never were in it."""
        separate = ("EXISTS (SELECT 1 FROM agent_console_turns t WHERE t.agent_id = :agent AND t.message_id = m.{} "
                    "AND t.stateless = 1)")
        # An index gives each part in its order, so a long chat costs no more than a short one. No index has the time of a
        # received message, but the last ones that the agent read are also the last ones of the chat.
        rows = uow.connection.execute(
            "SELECT m.message_id, m.workspace_id, m.from_agent_id, m.subject, m.body, m.artifacts, m.created_at, h.status, "
            "h.payload, CASE WHEN h.status = :rejected THEN h.rejected_reason ELSE h.result END, n.sent "
            "FROM (SELECT * FROM (SELECT m.rowid AS n, 1 AS sent FROM messages m WHERE m.from_agent_id = :agent "
            f"AND {_WRITTEN} AND NOT {separate.format('parent_message_id')} ORDER BY m.created_at DESC, m.rowid DESC LIMIT :limit) "
            "UNION ALL SELECT * FROM (SELECT m.rowid AS n, 0 AS sent FROM message_deliveries d CROSS JOIN messages m "
            "ON m.message_id = d.message_id WHERE d.recipient_agent_id = :agent AND d.status = 'read' AND m.from_agent_id <> :agent "
            f"AND (({_WRITTEN}) OR EXISTS (SELECT 1 FROM handoffs h WHERE {_WORK})) AND NOT {separate.format('message_id')} "
            "ORDER BY d.read_at DESC LIMIT :limit)) n CROSS JOIN messages m ON m.rowid = n.n "
            f"LEFT JOIN handoffs h ON n.sent = 0 AND {_WORK} ORDER BY m.created_at DESC, m.rowid DESC LIMIT :limit",
            {"agent": agent_id, "limit": limit, "rejected": STATUS_REJECTED}).fetchall()
        to, files = {}, {}
        for message_id, recipient in uow.connection.execute(
                "SELECT message_id, recipient_agent_id FROM message_deliveries WHERE message_id IN (SELECT value FROM json_each(?)) "
                "ORDER BY rowid", (json.dumps([row[0] for row in rows if row[-1]]),)):
            to.setdefault(message_id, []).append(recipient)
        attached = {row[0]: work_files(row[8]) if row[7] else [item for item in json.loads(row[5] or "[]") if isinstance(item, str)]
                    for row in rows}
        for workspace_id, artifact_id, name in uow.connection.execute(
                "SELECT workspace_id, artifact_id, COALESCE(name, filename, artifact_id) FROM artifacts WHERE artifact_id IN "
                "(SELECT value FROM json_each(?))", (json.dumps(sorted({item for found in attached.values() for item in found})),)):
            files[workspace_id, artifact_id] = name
        known = {row[2] for row in rows}.union(*to.values())
        names = dict(uow.connection.execute(
            "SELECT agent_id, CASE WHEN json_valid(metadata) THEN json_extract(metadata, '$.display_name') END FROM agents "
            "WHERE agent_id IN (SELECT value FROM json_each(?))", (json.dumps(sorted(known)),)).fetchall())

        def who(identity):
            return identity, str(names.get(identity) or identity)

        return [HistoryEntry(
            at=at, sender=None if sent else who(sender), recipients=tuple(who(item) for item in to.get(message_id, ())),
            subject=None if state else subject, body=request_words(payload) if state else body, state=state, result=result,
            files=tuple(files[workspace_id, item] for item in attached[message_id] if (workspace_id, item) in files))
            for message_id, workspace_id, sender, subject, body, _, at, state, payload, result, sent in rows]

    def confirm_version(self, uow, *, harness, version, now):
        uow.connection.execute("INSERT OR IGNORE INTO agent_console_versions (harness, version, confirmed_at) "
                               "VALUES (?,?,?)", (harness, version, now))

    def confirmed_versions(self, uow):
        return {tuple(row) for row in uow.connection.execute("SELECT harness, version FROM agent_console_versions")}

    def drop_waiting_turns(self, uow, agent_id):
        """Messages stay in the inbox. A call that waits keeps its turn, because its sender expects an answer."""
        uow.connection.execute("DELETE FROM agent_console_turns WHERE agent_id = ? AND state = 'waiting' AND stateless = 0",
                               (agent_id,))

    def turn_counts(self, uow, *, since):
        """``{agent_id: (waiting, started since)}``"""
        return {row[0]: (row[1], row[2]) for row in uow.connection.execute(
            "SELECT agent_id, SUM(state = 'waiting'), SUM(COALESCE(started_at, '') > ?) "
            "FROM agent_console_turns GROUP BY agent_id", (since,))}

    def sessions(self, uow, agent_id):
        return [NativeSession(*row) for row in uow.connection.execute(
            f"SELECT {_SESSION} FROM agent_native_sessions WHERE agent_id = ? "
            "ORDER BY last_opened_at DESC, rowid DESC LIMIT ?", (agent_id, _SESSION_LIMIT))]

    def session_owners(self, uow):
        return dict(uow.connection.execute("SELECT native_session_id, agent_id FROM agent_native_sessions").fetchall())

    def add_session(self, uow, *, native_session_id, profile, now, copied_from=None, history=None):
        uow.connection.execute(
            f"INSERT INTO agent_native_sessions ({_SESSION}) VALUES (?,?,?,?,?,?,?,?)",
            (native_session_id, profile.agent_id, profile.workspace_id, profile.harness, now, now, copied_from, history))

    def drop_history(self, uow, native_session_id):
        uow.connection.execute("UPDATE agent_native_sessions SET history = NULL WHERE native_session_id = ? AND history IS NOT NULL",
                               (native_session_id,))

    def renew_session(self, uow, native_session_id, *, identity):
        """Only the name changes. The person can already be in a later conversation."""
        uow.connection.execute("UPDATE agent_native_sessions SET native_session_id = ? WHERE native_session_id = ?",
                               (identity, native_session_id))

    def report_session(self, uow, *, native_session_id, profile, at):
        """Record a conversation that the person chose inside the harness. A
        conversation of another agent stays with that agent."""
        uow.connection.execute(
            f"INSERT INTO agent_native_sessions ({_SESSION}) VALUES (?,?,?,?,?,?,NULL,NULL) "
            "ON CONFLICT(native_session_id) DO UPDATE SET last_opened_at = excluded.last_opened_at "
            "WHERE agent_id = excluded.agent_id AND last_opened_at < excluded.last_opened_at",
            (native_session_id, profile.agent_id, profile.workspace_id, profile.harness, at, at))

    def touch_session(self, uow, native_session_id, now):
        uow.connection.execute(
            "UPDATE agent_native_sessions SET last_opened_at = ? WHERE native_session_id = ?",
            (now, native_session_id))
