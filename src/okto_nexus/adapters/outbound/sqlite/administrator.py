"""SQLite storage for the Administrator, its chat and its changes."""

from __future__ import annotations

import json

from ....domain.administrator import Administrator, AdministratorAction, AdministratorMessage, Plan

_MESSAGE = "message_id, conversation, author, state, body, created_at, ended_at"
_ACTION = ("action_id, message_id, operation, arguments, title, calls, details, reason, state, result, created_at, decided_at")


def _action(row) -> AdministratorAction:
    action_id, message_id, operation, arguments, title, calls, details, reason, *rest = row
    plan = Plan(title, tuple((method, path, body) for method, path, body in json.loads(calls)),
                tuple((name, value) for name, value in json.loads(details)), reason)
    return AdministratorAction(action_id, message_id, operation, json.loads(arguments), plan, *rest)


class SqliteAdministratorRepository:
    def get(self, uow) -> Administrator | None:
        row = uow.connection.execute("SELECT harness, model, thinking, conversation FROM administrator").fetchone()
        return Administrator(*row) if row is not None else None

    def save(self, uow, administrator: Administrator, *, now: str) -> None:
        uow.connection.execute(
            "INSERT INTO administrator (administrator_id, harness, model, thinking, conversation, updated_at) "
            "VALUES (1, ?, ?, ?, ?, ?) ON CONFLICT(administrator_id) DO UPDATE SET harness=excluded.harness, "
            "model=excluded.model, thinking=excluded.thinking, conversation=excluded.conversation, updated_at=excluded.updated_at",
            (administrator.harness, administrator.model, administrator.thinking, administrator.conversation, now))

    # -- the chat --------------------------------------------------------

    def messages(self, uow, conversation: int, *, limit: int) -> list[AdministratorMessage]:
        rows = uow.connection.execute(f"SELECT {_MESSAGE} FROM administrator_messages WHERE conversation = ? "
                                      "ORDER BY message_id DESC LIMIT ?", (conversation, limit)).fetchall()
        return [AdministratorMessage(*row) for row in reversed(rows)]

    def working(self, uow) -> AdministratorMessage | None:
        row = uow.connection.execute(f"SELECT {_MESSAGE} FROM administrator_messages WHERE state = 'working'").fetchone()
        return AdministratorMessage(*row) if row is not None else None

    def add_message(self, uow, *, conversation: int, author: str, state: str, body: str, now: str) -> int:
        return uow.connection.execute(
            "INSERT INTO administrator_messages (conversation, author, state, body, created_at, ended_at) VALUES (?,?,?,?,?,?)",
            (conversation, author, state, body, now, None if state == "working" else now)).lastrowid

    def end_message(self, uow, message_id: int, *, state: str, body: str, now: str) -> None:
        uow.connection.execute("UPDATE administrator_messages SET state = ?, body = ?, ended_at = ? "
                               "WHERE message_id = ? AND state = 'working'", (state, body, now, message_id))

    # -- its changes -----------------------------------------------------

    def actions(self, uow, conversation: int) -> list[AdministratorAction]:
        columns = ", ".join("a." + name for name in _ACTION.split(", "))
        return [_action(row) for row in uow.connection.execute(
            f"SELECT {columns} FROM administrator_actions a JOIN administrator_messages m USING (message_id) "
            "WHERE m.conversation = ? ORDER BY a.action_id", (conversation,))]

    def action(self, uow, action_id: int) -> AdministratorAction | None:
        row = uow.connection.execute(f"SELECT {_ACTION} FROM administrator_actions WHERE action_id = ?", (action_id,)).fetchone()
        return _action(row) if row is not None else None

    def add_action(self, uow, *, message_id: int, operation: str, arguments, plan: Plan, state: str, now: str) -> int:
        return uow.connection.execute(
            f"INSERT INTO administrator_actions ({_ACTION.removeprefix('action_id, ')}) VALUES (?,?,?,?,?,?,?,?,NULL,?,NULL)",
            (message_id, operation, json.dumps(arguments), plan.title, json.dumps(plan.calls), json.dumps(plan.details),
             plan.reason, state, now)).lastrowid

    def move_action(self, uow, action_id: int, *, before: str, state: str, now: str, result: str | None = None) -> bool:
        """``False`` when somebody else moved it first."""
        return uow.connection.execute(
            "UPDATE administrator_actions SET state = ?, result = ?, decided_at = ? WHERE action_id = ? AND state = ?",
            (state, result, now, action_id, before)).rowcount > 0

    def interrupted(self, uow, *, message: str, action: str, now: str) -> None:
        """What a stopped Nexus left open."""
        uow.connection.execute("UPDATE administrator_messages SET state = 'failed', body = ?, ended_at = ? WHERE state = 'working'",
                               (message, now))
        uow.connection.execute("UPDATE administrator_actions SET state = 'failed', result = ?, decided_at = ? WHERE state = 'running'",
                               (action, now))
