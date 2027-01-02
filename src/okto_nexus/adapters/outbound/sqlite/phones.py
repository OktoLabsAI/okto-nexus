"""SQLite storage for the phones of the person and for the numbers of their commands."""

from __future__ import annotations

from ....domain.phones import Phone

_COLUMNS = "phone_id, name, model, public_key, relay_pass, app_version, created_at, last_seen_at, removed_at"


class SqlitePhoneRepository:
    def all(self, uow) -> list[Phone]:
        return [Phone(*row) for row in uow.connection.execute(f"SELECT {_COLUMNS} FROM phones ORDER BY created_at, phone_id")]

    def save(self, uow, phone: Phone) -> None:
        uow.connection.execute(
            f"INSERT INTO phones ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(phone_id) DO UPDATE SET name = excluded.name, "
            "model = excluded.model, public_key = excluded.public_key, relay_pass = excluded.relay_pass, "
            "app_version = excluded.app_version, last_seen_at = excluded.last_seen_at, removed_at = excluded.removed_at",
            (phone.phone_id, phone.name, phone.model, phone.public_key, phone.relay_pass, phone.app_version,
             phone.created_at, phone.last_seen_at, phone.removed_at))

    def seen(self, uow, phone_id: str, *, at: str, app_version: str) -> None:
        uow.connection.execute("UPDATE phones SET last_seen_at = ?, app_version = ? WHERE phone_id = ?", (at, app_version, phone_id))

    def delete(self, uow, phone_id: str) -> None:
        self.forget_commands(uow, phone_id)
        uow.connection.execute("DELETE FROM phones WHERE phone_id = ?", (phone_id,))

    def forget_commands(self, uow, phone_id: str) -> None:
        uow.connection.execute("DELETE FROM phone_commands WHERE phone_id = ?", (phone_id,))

    # -- commands ------------------------------------------------------------

    def command(self, uow, phone_id: str, command_id: str, *, after: float) -> tuple[str, str, int | None, bytes | None] | None:
        """``(method, target, status, answer)`` of a number that is not older than ``after``."""
        row = uow.connection.execute(
            "SELECT method, target, status, answer FROM phone_commands WHERE phone_id = ? AND command_id = ? AND created_at > ?",
            (phone_id, command_id, after)).fetchone()
        return tuple(row) if row is not None else None

    def begin_command(self, uow, phone_id: str, command_id: str, *, method: str, target: str, now: float, after: float) -> bool:
        """False when the number is known. Then nothing changes."""
        uow.connection.execute("DELETE FROM phone_commands WHERE created_at <= ?", (after,))
        return uow.connection.execute(
            "INSERT INTO phone_commands (phone_id, command_id, method, target, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT DO NOTHING", (phone_id, command_id, method, target, now)).rowcount == 1

    def finish_command(self, uow, phone_id: str, command_id: str, *, status: int, answer: bytes) -> None:
        uow.connection.execute("UPDATE phone_commands SET status = ?, answer = ? WHERE phone_id = ? AND command_id = ?",
                               (status, answer, phone_id, command_id))

    def undo_command(self, uow, phone_id: str, command_id: str) -> None:
        uow.connection.execute("DELETE FROM phone_commands WHERE phone_id = ? AND command_id = ?", (phone_id, command_id))
