"""SQLite storage for the other computers that run harnesses."""

from __future__ import annotations

from ....domain.machines import Machine

_COLUMNS = "machine_id, name, host_name, platform, connector_version, created_at, last_seen_at, removed_at"


class SqliteConsoleMachineRepository:
    def all(self, uow) -> list[Machine]:
        return [Machine(*row) for row in uow.connection.execute(f"SELECT {_COLUMNS} FROM console_machines ORDER BY created_at, name")]

    def by_key(self, uow, key_hash: str) -> Machine | None:
        row = uow.connection.execute(f"SELECT {_COLUMNS} FROM console_machines WHERE key_hash = ?", (key_hash,)).fetchone()
        return Machine(*row) if row is not None else None

    def add(self, uow, machine: Machine, *, key_hash: str) -> None:
        uow.connection.execute(f"INSERT INTO console_machines ({_COLUMNS}, key_hash) VALUES (?,?,?,?,?,?,?,NULL,?)",
                               (machine.machine_id, machine.name, machine.host_name, machine.platform,
                                machine.connector_version, machine.created_at, machine.last_seen_at, key_hash))

    def seen(self, uow, machine: Machine) -> None:
        """What the computer told about itself now. It also takes back a removal."""
        uow.connection.execute(
            "UPDATE console_machines SET name = ?, host_name = ?, platform = ?, connector_version = ?, last_seen_at = ?, "
            "removed_at = ? WHERE machine_id = ?",
            (machine.name, machine.host_name, machine.platform, machine.connector_version, machine.last_seen_at,
             machine.removed_at, machine.machine_id))

    def agents(self, uow) -> dict[str, int]:
        return dict(uow.connection.execute("SELECT machine_id, COUNT(*) FROM agent_console_profiles "
                                           "WHERE machine_id IS NOT NULL GROUP BY machine_id").fetchall())

    def projects(self, uow, machine_id: str) -> list[tuple[str, str]]:
        """``(workspace_id, folder there)``"""
        return uow.connection.execute("SELECT DISTINCT workspace_id, folder FROM agent_console_profiles WHERE machine_id = ?",
                                      (machine_id,)).fetchall()

    def remove(self, uow, machine_id: str, *, now: str) -> None:
        """The agents of a removed computer stay, so its row stays for them."""
        if self.agents(uow).get(machine_id):
            uow.connection.execute("UPDATE console_machines SET removed_at = ? WHERE machine_id = ?", (now, machine_id))
        else:
            uow.connection.execute("DELETE FROM console_machines WHERE machine_id = ?", (machine_id,))
