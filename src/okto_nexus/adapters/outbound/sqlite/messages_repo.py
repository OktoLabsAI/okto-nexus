"""SQLite outbound adapters for the Channels & Messages slice.

Concrete implementations of :class:`ChannelRepo` and :class:`MessageRepo` (from
:mod:`okto_nexus.application.ports`). Every method operates on ``uow.connection``
inside the caller's active transaction, so the message row and its
``message.created`` event commit atomically within a single unit of work.

This is an outbound adapter, so it MAY import ``sqlite3`` and the domain
dataclasses. JSON-ish columns (``artifacts``) are (de)serialised here; the
routing ``target`` is stored as opaque TEXT (already serialised by the domain
layer). Messages are ordered by ``rowid`` ASC, which - because the table is
append-only and SQLite's WAL serialises writers - is exactly the order in which
``event_id`` values were assigned. Timestamps default to the injected clock
(falling back to :func:`utc_now_iso`).
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Optional, Sequence

from ....application.ports import Clock, UnitOfWork
from ....application.read_receipts import read_receipt_sql
from ....domain.base import utc_now_iso
from ....domain.inbox import (
    DELIVERY_DELIVERED,
    DELIVERY_PARKED,
    DELIVERY_READ,
    DELIVERY_UNREAD,
)
from ....domain.models import Channel, Message, MessageDelivery
from ....errors import ErrorCode, OktoNexusError, db_error_from_exception


def _dumps_list(value: Any) -> str:
    items = list(value) if value is not None else []
    return json.dumps(items, ensure_ascii=False)


def _loads_list(text: str | None) -> list[Any]:
    if text is None:
        return []
    try:
        parsed = json.loads(text)
    except (TypeError, ValueError):
        return []
    return list(parsed) if isinstance(parsed, list) else []


def _db_error(action: str, exc: sqlite3.Error) -> OktoNexusError:
    # Centralised classification: lock/busy contention => retryable=True.
    return db_error_from_exception(action, exc)


class _ClockBacked:
    """Mixin providing a ``_now`` timestamp from an optional injected clock."""

    def __init__(self, clock: Optional[Clock] = None) -> None:
        self._clock = clock

    def _now(self) -> str:
        if self._clock is not None:
            return self._clock.now_iso()
        return utc_now_iso()


class SqliteChannelRepo(_ClockBacked):
    """Persistence for ``channels`` rows (unique per ``(workspace_id, name)``)."""

    _COLUMNS = "channel_id, workspace_id, name, created_at"

    def create(
        self,
        uow: UnitOfWork,
        *,
        channel_id: str,
        workspace_id: str,
        name: str,
        created_at: str | None = None,
    ) -> Channel:
        now = created_at or self._now()
        try:
            uow.connection.execute(
                """
                INSERT INTO channels (channel_id, workspace_id, name, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (channel_id, workspace_id, name, now),
            )
        except sqlite3.Error as exc:
            raise _db_error("creating channel", exc) from exc
        row = self.get(uow, workspace_id=workspace_id, channel_id=channel_id)
        if row is None:  # pragma: no cover - defensive
            raise OktoNexusError(
                ErrorCode.DB_ERROR,
                "Channel missing immediately after insert.",
                {"channel_id": channel_id},
            )
        return row

    def get(
        self, uow: UnitOfWork, *, workspace_id: str, channel_id: str
    ) -> Channel | None:
        try:
            cur = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM channels "
                "WHERE workspace_id = ? AND channel_id = ?",
                (workspace_id, channel_id),
            )
            row = cur.fetchone()
        except sqlite3.Error as exc:
            raise _db_error("reading channel", exc) from exc
        return self._row_to_channel(row) if row is not None else None

    def get_by_name(
        self, uow: UnitOfWork, *, workspace_id: str, name: str
    ) -> Channel | None:
        try:
            cur = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM channels "
                "WHERE workspace_id = ? AND name = ?",
                (workspace_id, name),
            )
            row = cur.fetchone()
        except sqlite3.Error as exc:
            raise _db_error("reading channel by name", exc) from exc
        return self._row_to_channel(row) if row is not None else None

    def list(self, uow: UnitOfWork, *, workspace_id: str) -> list[Channel]:
        try:
            cur = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM channels "
                "WHERE workspace_id = ? ORDER BY created_at, name",
                (workspace_id,),
            )
            rows = cur.fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing channels", exc) from exc
        return [self._row_to_channel(row) for row in rows]

    @staticmethod
    def _row_to_channel(row: Any) -> Channel:
        return Channel(
            channel_id=row["channel_id"],
            workspace_id=row["workspace_id"],
            name=row["name"],
            created_at=row["created_at"],
        )


class SqliteMessageRepo(_ClockBacked):
    """Persistence for ``messages`` rows (workspace-scoped, append-only)."""

    _COLUMNS = (
        "message_id, workspace_id, channel_id, from_agent_id, from_session_id, "
        "target, subject, body, artifacts, parent_message_id, trace_id, "
        "created_at"
    )

    # Transport evidence and causal admission are durable fences, not ordinary
    # message history. Keep the same predicate for dry-run and actual pruning.
    _RETAIN_RUNTIME = (
        "NOT EXISTS (SELECT 1 FROM delivery_outbox o WHERE o.message_id=messages.message_id) "
        "AND NOT EXISTS (SELECT 1 FROM runtime_results r WHERE r.publication_message_id=messages.message_id) "
        "AND NOT EXISTS (SELECT 1 FROM runtime_message_causality n WHERE n.message_id=messages.message_id) "
        "AND NOT EXISTS (SELECT 1 FROM runtime_message_causality n WHERE n.parent_message_id=messages.message_id)"
    )

    def create(
        self,
        uow: UnitOfWork,
        *,
        message_id: str,
        workspace_id: str,
        from_agent_id: str,
        channel_id: str | None = None,
        from_session_id: str | None = None,
        target: str | None = None,
        subject: str | None = None,
        body: str | None = None,
        artifacts: Sequence[Any] | None = None,
        parent_message_id: str | None = None,
        trace_id: str | None = None,
        created_at: str | None = None,
    ) -> Message:
        now = created_at or self._now()
        try:
            uow.connection.execute(
                """
                INSERT INTO messages
                    (message_id, workspace_id, channel_id, from_agent_id,
                     from_session_id, target, subject, body, artifacts,
                     parent_message_id, trace_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    message_id,
                    workspace_id,
                    channel_id,
                    from_agent_id,
                    from_session_id,
                    target,
                    subject,
                    body,
                    _dumps_list(artifacts),
                    parent_message_id,
                    trace_id,
                    now,
                ),
            )
        except sqlite3.Error as exc:
            raise _db_error("creating message", exc) from exc
        row = self.get(uow, workspace_id=workspace_id, message_id=message_id)
        if row is None:  # pragma: no cover - defensive
            raise OktoNexusError(
                ErrorCode.DB_ERROR,
                "Message missing immediately after insert.",
                {"message_id": message_id},
            )
        return row

    def get(
        self, uow: UnitOfWork, *, workspace_id: str, message_id: str
    ) -> Message | None:
        try:
            cur = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM messages "
                "WHERE workspace_id = ? AND message_id = ?",
                (workspace_id, message_id),
            )
            row = cur.fetchone()
        except sqlite3.Error as exc:
            raise _db_error("reading message", exc) from exc
        return self._row_to_message(row) if row is not None else None

    def count_since(self, uow: UnitOfWork, *, from_agent_id: str, since: str) -> int:
        """Count messages sent by the agent at/after ``since`` (GLOBAL).

        Canonical fixed-width timestamps make the lexicographic ``>=``
        chronological. Backs ``limits.messages_per_minute``.
        """
        try:
            row = uow.connection.execute(
                "SELECT COUNT(*) FROM messages "
                "WHERE from_agent_id = ? AND created_at >= ?",
                (from_agent_id, since),
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("counting recent messages", exc) from exc
        return int(row[0])

    def count_before(self, uow: UnitOfWork, *, cutoff: str) -> int:
        """Count messages with ``created_at < cutoff`` (the reaper dry-run view).

        By age, excluding durable runtime references, independent of delivery status; matches
        :meth:`prune_before` exactly (spec D-EMB-6 / rule br_cff2f2db).
        """
        try:
            row = uow.connection.execute(
                "SELECT COUNT(*) FROM messages WHERE created_at < ? AND " + self._RETAIN_RUNTIME, (cutoff,)
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("counting prunable messages", exc) from exc
        return int(row[0])

    def prune_before(self, uow: UnitOfWork, *, cutoff: str, limit: int) -> int:
        """Delete up to ``limit`` messages with ``created_at < cutoff``; return count.

        The messages reaper (spec D-EMB-6): purges by age except runtime fences, regardless of
        delivery lane, deliberately relaxing the "never delete an undelivered
        message" invariant. Inbound FKs are RESTRICT, so within this ONE batch
        transaction the order is:

        1. delete the batch's ``message_deliveries`` (the inbox rows);
        2. NULL out ``parent_message_id`` on any message that referenced a
           message in the batch (a surviving reply keeps existing as a thread
           root instead of dangling against a deleted parent - the self-FK);
        3. delete the batch's ``messages``.

        The embedding rows in ``message_embeddings`` drop automatically via
        ``ON DELETE CASCADE`` (D-EMB-5) - no explicit delete needed, no orphan
        left. Oldest first, bounded by ``limit`` so each batch holds the WAL
        writer lock only briefly (rule br_2d26fb6d).
        """
        try:
            ids = [
                row["message_id"]
                for row in uow.connection.execute(
                    "SELECT message_id FROM messages WHERE created_at < ? AND " + self._RETAIN_RUNTIME +
                    " ORDER BY created_at ASC, rowid ASC LIMIT ?",
                    (cutoff, int(limit)),
                ).fetchall()
            ]
            if not ids:
                return 0
            placeholders = ",".join("?" * len(ids))
            uow.connection.execute(
                f"DELETE FROM message_deliveries WHERE message_id IN ({placeholders})",
                tuple(ids),
            )
            # Clear self-FK references from ANY surviving message so deleting the
            # batch never trips the RESTRICT on messages.parent_message_id.
            uow.connection.execute(
                f"UPDATE messages SET parent_message_id = NULL "
                f"WHERE parent_message_id IN ({placeholders})",
                tuple(ids),
            )
            cur = uow.connection.execute(
                f"DELETE FROM messages WHERE message_id IN ({placeholders})",
                tuple(ids),
            )
        except sqlite3.Error as exc:
            raise _db_error("pruning messages", exc) from exc
        return int(cur.rowcount)

    def list(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str,
        channel_id: str | None = None,
        target: str | None = None,
        limit: int = 100,
    ) -> list[Message]:
        sql = f"SELECT {self._COLUMNS} FROM messages WHERE workspace_id = ?"
        params: list[Any] = [workspace_id]
        if channel_id is not None:
            sql += " AND channel_id = ?"
            params.append(channel_id)
        if target is not None:
            sql += " AND target = ?"
            params.append(target)
        # rowid ASC == insertion order == event_id order (append-only table).
        sql += " ORDER BY rowid ASC LIMIT ?"
        params.append(int(limit))
        try:
            cur = uow.connection.execute(sql, tuple(params))
            rows = cur.fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing messages", exc) from exc
        return [self._row_to_message(row) for row in rows]

    def list_by_ids(
        self, uow: UnitOfWork, *, message_ids: Sequence[str]
    ) -> list[Message]:
        ids = [m for m in message_ids if m]
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        try:
            rows = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM messages "
                f"WHERE message_id IN ({placeholders})",
                tuple(ids),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing messages by id", exc) from exc
        return [self._row_to_message(row) for row in rows]

    def is_final(self, uow: UnitOfWork, *, message: Message) -> bool:
        # The row does not say it. The event of its creation does, until retention removes that event.
        return bool(uow.connection.execute(
            "SELECT EXISTS(SELECT 1 FROM runtime_results WHERE publication_message_id = ?1) OR COALESCE(("
            "SELECT json_extract(payload, '$.no_reply') FROM events WHERE workspace_id = ?2 AND created_at >= ?3 "
            "AND type = 'message.created' AND json_extract(payload, '$.message_id') = ?1 ORDER BY created_at LIMIT 1), 0)",
            (message.message_id, message.workspace_id, message.created_at)).fetchone()[0])

    @staticmethod
    def _row_to_message(row: Any) -> Message:
        return Message(
            message_id=row["message_id"],
            workspace_id=row["workspace_id"],
            from_agent_id=row["from_agent_id"],
            created_at=row["created_at"],
            channel_id=row["channel_id"],
            from_session_id=row["from_session_id"],
            target=row["target"],
            subject=row["subject"],
            body=row["body"],
            artifacts=_loads_list(row["artifacts"]),
            parent_message_id=row["parent_message_id"],
            trace_id=row["trace_id"],
        )


class SqliteMessageDeliveryRepo(_ClockBacked):
    """Persistence for ``message_deliveries`` rows - the GLOBAL inbox (ADR 0001).

    Deliberately NOT ``workspace_id``-scoped: an agent's inbox spans every
    workspace. The ``unread`` -> ``delivered`` (leased) -> ``read`` lanes back the
    at-least-once pull/ack with lease-based redelivery; ``parked`` is the
    dead-letter lane for deliveries that exhausted their claim ``attempts``.
    A read receipt goes from ``unread`` to ``read`` in the claim itself.

    Reads are strictly READ-ONLY: an in-flight row whose lease elapsed is
    PROJECTED as ``unread`` via SQL CASE (never swept by an UPDATE), so peek /
    count / history polling never competes for the WAL writer lock. The only
    physical writes are recipient-scoped: ``claim_pending`` / ``mark_read`` /
    ``extend_leases``.
    """

    _COLUMNS = (
        "delivery_id, message_id, recipient_agent_id, status, "
        "delivered_at, lease_expires_at, read_at, created_at"
    )

    _RETAIN_RUNTIME = (
        "NOT EXISTS (SELECT 1 FROM delivery_outbox o WHERE o.delivery_id=message_deliveries.delivery_id) "
        "AND NOT EXISTS (SELECT 1 FROM runtime_relay_decisions r WHERE r.delivery_id=message_deliveries.delivery_id)"
    )

    # An in-flight row whose lease elapsed at :now - the read-time projection
    # shows/counts it as 'unread' (redeliverable). Parameters: (delivered, now).
    _EXPIRED = "(status = ? AND lease_expires_at IS NOT NULL AND lease_expires_at < ?)"

    #: 1 when the delivery carries a read receipt, which then sorts last.
    _IS_RECEIPT = ("EXISTS (SELECT 1 FROM messages m WHERE m.message_id = message_deliveries.message_id "
                   "AND " + read_receipt_sql("m") + ")")

    def create(
        self,
        uow: UnitOfWork,
        *,
        delivery_id: str,
        message_id: str,
        recipient_agent_id: str,
        status: str,
        created_at: str | None = None,
    ) -> MessageDelivery:
        now = created_at or self._now()
        try:
            uow.connection.execute(
                "INSERT INTO message_deliveries "
                "(delivery_id, message_id, recipient_agent_id, status, read_at, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (delivery_id, message_id, recipient_agent_id, status,
                 now if status == DELIVERY_READ else None, now),
            )
        except sqlite3.Error as exc:
            raise _db_error("creating message delivery", exc) from exc
        return MessageDelivery(
            delivery_id=delivery_id,
            message_id=message_id,
            recipient_agent_id=recipient_agent_id,
            status=status,
            read_at=now if status == DELIVERY_READ else None,
            created_at=now,
        )

    def claim_pending(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        limit: int,
        now: str,
        lease_expires_at: str,
        max_attempts: int,
    ) -> list[MessageDelivery]:
        # A SINGLE recipient-scoped statement claims unread rows AND the
        # recipient's own lease-expired redeliveries (no global sweep). The
        # write lock is taken by this first statement, so a concurrent pull
        # serialises here instead of failing on a stale read snapshot.
        # RETURNING tells us exactly which rows THIS call touched; rows whose
        # attempts were already exhausted are parked (dead-letter), not
        # redelivered, and are filtered out of the returned batch. A read
        # receipt is read by this claim: no lease, no attempt limit. Receipts
        # only fill the room that messages leave in the page.
        try:
            rows = uow.connection.execute(
                f"""
                UPDATE message_deliveries SET
                    consumer_kind = 'pull',
                    status = CASE WHEN claim.receipt THEN ?
                                  WHEN attempts < ? THEN ? ELSE ? END,
                    attempts = CASE WHEN claim.receipt OR attempts < ?
                                    THEN attempts + 1 ELSE attempts END,
                    delivered_at = CASE WHEN claim.receipt OR attempts < ?
                                        THEN ? ELSE NULL END,
                    lease_expires_at = CASE WHEN NOT claim.receipt AND attempts < ?
                                            THEN ? ELSE NULL END,
                    read_at = CASE WHEN claim.receipt THEN ? ELSE read_at END
                FROM (
                    SELECT delivery_id AS claimed_id, {self._IS_RECEIPT} AS receipt
                    FROM message_deliveries
                    WHERE recipient_agent_id = ?
                      AND (consumer_kind IS NULL OR consumer_kind = 'pull')
                      AND (status = ? OR {self._EXPIRED})
                    ORDER BY receipt ASC, created_at ASC, rowid ASC
                    LIMIT ?
                ) AS claim
                WHERE delivery_id = claim.claimed_id
                RETURNING rowid, {self._COLUMNS}
                """,
                (
                    DELIVERY_READ,
                    int(max_attempts),
                    DELIVERY_DELIVERED,
                    DELIVERY_PARKED,
                    int(max_attempts),
                    int(max_attempts),
                    now,
                    int(max_attempts),
                    lease_expires_at,
                    now,
                    recipient_agent_id,
                    DELIVERY_UNREAD,
                    DELIVERY_DELIVERED,
                    now,
                    int(limit),
                ),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("claiming inbox deliveries", exc) from exc
        claimed = [r for r in rows if r["status"] != DELIVERY_PARKED]
        claimed.sort(key=lambda r: (r["created_at"], r["rowid"]))
        return [self._row(r) for r in claimed]

    def mark_read(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        message_ids: Sequence[str],
        read_at: str,
    ) -> list[str]:
        ids = [m for m in message_ids if m]
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        try:
            # RETURNING (SQLite >= 3.35, guaranteed by the supported Python
            # builds) surfaces exactly WHICH deliveries transitioned, so the
            # caller can emit one message.read receipt per real transition
            # (an already-read or unknown id never produces a receipt). A late
            # acknowledgement also counts for a parked delivery: its recipient
            # had pulled it, and nothing else takes it out of that lane.
            rows = uow.connection.execute(
                f"UPDATE message_deliveries SET status = ?, read_at = ? "
                f"WHERE recipient_agent_id = ? AND status IN (?, ?, ?) "
                f"AND (consumer_kind IS NULL OR consumer_kind = 'pull') "
                f"AND message_id IN ({placeholders}) RETURNING message_id",
                (
                    DELIVERY_READ,
                    read_at,
                    recipient_agent_id,
                    DELIVERY_UNREAD,
                    DELIVERY_DELIVERED,
                    DELIVERY_PARKED,
                    *ids,
                ),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("acknowledging inbox deliveries", exc) from exc
        return sorted({row["message_id"] for row in rows})

    def settle_read_receipts(self, uow: UnitOfWork, *, at: str) -> int:
        try:
            return uow.connection.execute(
                "UPDATE message_deliveries SET status = ?, read_at = ?, lease_expires_at = NULL "
                "WHERE status IN (?, ?) AND (consumer_kind IS NULL OR consumer_kind = 'pull') "
                f"AND {self._IS_RECEIPT}",
                (DELIVERY_READ, at, DELIVERY_DELIVERED, DELIVERY_PARKED),
            ).rowcount
        except sqlite3.Error as exc:
            raise _db_error("settling read receipts", exc) from exc

    def release_runtime_reservation(self, uow, *, operation_id):
        return uow.connection.execute("UPDATE message_deliveries SET consumer_kind=NULL,consumer_operation_id=NULL,"
            "status='unread',lease_expires_at=NULL WHERE consumer_kind='push' AND consumer_operation_id=? "
            "AND status IN ('unread','delivered')", (operation_id,)).rowcount == 1

    def dismiss_failed_delivery(self, uow, *, operation_id, at):
        """Close the inbox row of a delivery that the operator gave up on (#100)."""
        return uow.connection.execute("UPDATE message_deliveries SET status='read',read_at=?,lease_expires_at=NULL "
            "WHERE delivery_id=(SELECT delivery_id FROM delivery_outbox WHERE operation_id=?) AND status IN ('unread','delivered')",
            (at, operation_id)).rowcount == 1

    def reopen_parked(self, uow, *, delivery_id):
        """The same delivery starts over, with all its claims. ``None`` when it is not parked."""
        row = uow.connection.execute("UPDATE message_deliveries SET status='unread',attempts=0,delivered_at=NULL,"
            "lease_expires_at=NULL,consumer_kind=NULL,consumer_operation_id=NULL WHERE delivery_id=? AND status='parked' "
            f"RETURNING {self._COLUMNS}", (delivery_id,)).fetchone()
        return self._row(row) if row is not None else None

    def dismiss_parked(self, uow, *, delivery_id, at):
        """Close a delivery that its recipient did not confirm. Nobody gets a receipt."""
        return uow.connection.execute("UPDATE message_deliveries SET status='read',read_at=?,lease_expires_at=NULL "
            "WHERE delivery_id=? AND status='parked'", (at, delivery_id)).rowcount == 1

    def mark_runtime_superseded(self, uow, *, operation_id, at):
        """Consume a superseded push reservation; its text travels in the newer turn (#93).

        The row stays owned by the cancelled operation, as the runtime path keeps it.
        """
        return uow.connection.execute("UPDATE message_deliveries SET status='read',"
            "delivered_at=COALESCE(delivered_at,?),read_at=? "
            "WHERE status IN ('unread','delivered') AND consumer_kind='push' AND consumer_operation_id=? "
            "AND delivery_id IN (SELECT o.delivery_id FROM delivery_outbox o WHERE o.operation_id=? "
            "AND o.status='CANCELLED' AND substr(o.reason,1,14)='superseded_by:')",
            (at, at, operation_id, operation_id)).rowcount == 1

    def mark_external_work_ack(self, uow, *, operation_id, session_id, at):
        """CAS after application authentication; no native terminal is fabricated."""
        return uow.connection.execute("UPDATE message_deliveries SET status='read',read_at=? "
            "WHERE status IN ('unread','delivered') AND consumer_kind='push' AND consumer_operation_id=? "
            "AND delivery_id IN (SELECT o.delivery_id FROM delivery_outbox o JOIN runtime_handoff_bindings b "
            "USING(operation_id) WHERE o.operation_id=? AND b.external_session_id=? "
            "AND b.external_acked_at IS NULL AND o.reconciliation_id IS NULL "
            "AND o.status IN ('SENDING','SENT_UNCONFIRMED','ACCEPTED','OUTCOME_UNKNOWN'))",
            (at, operation_id, operation_id, session_id)).rowcount == 1

    def mark_runtime_processed(self, uow, *, operation_id, terminal_event_id, at):
        """Consume only the matching push reservation with durable terminal proof."""
        rows = uow.connection.execute("UPDATE message_deliveries SET status='read',read_at=? "
            "WHERE status IN ('unread','delivered') AND consumer_kind='push' AND consumer_operation_id=? "
            "AND delivery_id IN (SELECT o.delivery_id FROM delivery_outbox o JOIN runtime_results r "
            "ON r.operation_id=o.operation_id AND r.attempt_id=o.attempt_id AND r.event_id=o.terminal_event_id "
            "WHERE o.operation_id=? AND o.status='ACCEPTED' AND o.reconciliation_id IS NULL AND o.terminal_event_id=?) "
            "RETURNING recipient_agent_id,message_id", (at, operation_id, operation_id, terminal_event_id)).fetchall()
        return [dict(row) for row in rows]

    def extend_leases(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        message_ids: Sequence[str],
        now: str,
        lease_expires_at: str,
    ) -> list[str]:
        ids = [m for m in message_ids if m]
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        try:
            rows = uow.connection.execute(
                # Only genuinely in-flight rows: delivered AND lease not yet
                # elapsed (an expired lease is redeliverable, not extendable).
                f"UPDATE message_deliveries SET lease_expires_at = ? "
                f"WHERE recipient_agent_id = ? AND status = ? "
                f"AND lease_expires_at IS NOT NULL AND lease_expires_at >= ? "
                f"AND message_id IN ({placeholders}) "
                f"RETURNING message_id",
                (lease_expires_at, recipient_agent_id, DELIVERY_DELIVERED, now, *ids),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("extending inbox leases", exc) from exc
        return [r["message_id"] for r in rows]

    def list_by_status(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        statuses: Sequence[str],
        now: str,
        limit: int,
    ) -> list[MessageDelivery]:
        sts = list(statuses)
        if not sts:
            return []
        placeholders = ",".join("?" * len(sts))
        # READ-ONLY: the effective lane (and the cleared lease fields of an
        # expired in-flight row) is projected in the SELECT, never UPDATEd.
        try:
            rows = uow.connection.execute(
                f"SELECT delivery_id, message_id, recipient_agent_id, "
                f"CASE WHEN {self._EXPIRED} THEN ? ELSE status END AS status, "
                f"CASE WHEN {self._EXPIRED} THEN NULL ELSE delivered_at END "
                f"AS delivered_at, "
                f"CASE WHEN {self._EXPIRED} THEN NULL ELSE lease_expires_at END "
                f"AS lease_expires_at, "
                f"read_at, created_at "
                f"FROM message_deliveries "
                f"WHERE recipient_agent_id = ? "
                f"AND CASE WHEN {self._EXPIRED} THEN ? ELSE status END "
                f"IN ({placeholders}) "
                f"ORDER BY {self._IS_RECEIPT} ASC, rowid ASC LIMIT ?",
                (
                    DELIVERY_DELIVERED,
                    now,
                    DELIVERY_UNREAD,
                    DELIVERY_DELIVERED,
                    now,
                    DELIVERY_DELIVERED,
                    now,
                    recipient_agent_id,
                    DELIVERY_DELIVERED,
                    now,
                    DELIVERY_UNREAD,
                    *sts,
                    int(limit),
                ),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing inbox deliveries", exc) from exc
        return [self._row(r) for r in rows]

    def counts(
        self, uow: UnitOfWork, *, recipient_agent_id: str, now: str
    ) -> dict[str, int]:
        try:
            rows = uow.connection.execute(
                f"SELECT CASE WHEN {self._EXPIRED} THEN ? ELSE status END "
                "AS lane, COUNT(*) AS n FROM message_deliveries "
                "WHERE recipient_agent_id = ? GROUP BY lane",
                (DELIVERY_DELIVERED, now, DELIVERY_UNREAD, recipient_agent_id),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("counting inbox deliveries", exc) from exc
        return {row["lane"]: row["n"] for row in rows}

    def list_history(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        before: tuple[str, str] | None = None,
        limit: int = 100,
    ) -> list[MessageDelivery]:
        sql = (
            f"SELECT {self._COLUMNS} FROM message_deliveries "
            "WHERE recipient_agent_id = ? AND status = ? "
        )
        params: list[Any] = [recipient_agent_id, DELIVERY_READ]
        if before is not None:
            # Keyset boundary (exclusive): strictly older than the last row of
            # the previous page, so interleaved acks can never duplicate items.
            sql += "AND (read_at, delivery_id) < (?, ?) "
            params.extend(before)
        sql += "ORDER BY read_at DESC, delivery_id DESC LIMIT ?"
        params.append(int(limit))
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing inbox history", exc) from exc
        return [self._row(r) for r in rows]

    def list_for_messages(
        self,
        uow: UnitOfWork,
        *,
        recipient_agent_id: str,
        message_ids: Sequence[str],
    ) -> list[MessageDelivery]:
        ids = [m for m in message_ids if m]
        if not ids:
            return []
        placeholders = ",".join("?" * len(ids))
        try:
            rows = uow.connection.execute(
                f"SELECT {self._COLUMNS} FROM message_deliveries "
                f"WHERE recipient_agent_id = ? AND message_id IN ({placeholders}) "
                f"ORDER BY rowid ASC",
                (recipient_agent_id, *ids),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading inbox deliveries", exc) from exc
        return [self._row(r) for r in rows]

    def list_direct_replies(
        self, uow: UnitOfWork, *, message_id: str, workspace_id: str,
        sender_agent_id: str, peer_agent_id: str, now: str, limit: int,
    ) -> list[dict[str, Any]]:
        """Observe one directed exchange without consuming any delivery lane.

        Correlation and provenance ordering precede LIMIT. An unrelated inbox
        backlog or unconfirmed same-parent noise cannot hide a confirmed reply.
        Runtime provenance mirrors the canonical publication source fence; no
        output text, credential, approval payload or runtime payload is returned.
        """
        sql = """
            WITH replies AS (
                SELECT m.message_id,m.parent_message_id,m.workspace_id,m.from_agent_id,m.created_at,
                    CASE WHEN d.status='delivered' AND d.lease_expires_at<:now
                        THEN 'unread' ELSE d.status END AS delivery_status,d.read_at,
                    EXISTS(SELECT 1 FROM coordination_requests c
                        JOIN execution_installation i ON i.singleton=1 AND i.server_id=c.server_id
                        WHERE c.operation='message_create' AND c.state='created'
                        AND c.resource_id=m.message_id AND c.actor_agent_id=m.from_agent_id
                        AND c.workspace_id=m.workspace_id) AS coordination_proven,
                    (SELECT r.delivery_outcome FROM runtime_results r
                        JOIN delivery_outbox o ON o.operation_id=r.operation_id
                        WHERE r.publication_message_id=m.message_id AND r.publication_state='PUBLISHED'
                        AND o.message_id=m.parent_message_id AND o.workspace_id=m.workspace_id
                        AND o.actor_agent_id=:sender AND o.recipient_agent_id=m.from_agent_id
                        AND r.delivery_outcome IN ('success','failed','interrupted')
                        AND ((r.canonical_server_id IS NULL AND r.event_id=o.terminal_event_id
                            AND r.runtime_session_id=o.runtime_session_id)
                        OR EXISTS(SELECT 1 FROM execution_results e
                            JOIN execution_domain_deliveries b USING(server_id,executor_id,operation_id)
                            WHERE e.server_id=r.canonical_server_id AND e.executor_id=r.canonical_executor_id
                            AND e.operation_id=r.canonical_operation_id AND b.domain_operation_id=o.operation_id
                            AND o.canonical_terminal_operation_id=e.operation_id AND e.terminal_sequence IS NOT NULL
                            AND e.delivery_outcome=r.delivery_outcome AND e.output_text=r.output_text
                            AND e.output_truncated=r.output_truncated AND e.output_event_count=r.output_event_count))
                        ORDER BY CASE r.delivery_outcome WHEN 'success' THEN 0 ELSE 1 END,r.result_id LIMIT 1
                    ) AS runtime_outcome
                FROM messages m JOIN message_deliveries d ON d.message_id=m.message_id
                WHERE m.parent_message_id=:parent AND m.workspace_id=:workspace AND m.from_agent_id=:peer
                    AND d.recipient_agent_id=:sender
                    AND CASE WHEN json_valid(m.target) THEN
                        lower(trim(CASE WHEN json_type(m.target,'$.strategy') IS NOT NULL
                            THEN json_extract(m.target,'$.strategy') ELSE json_extract(m.target,'$.kind') END))='direct'
                        AND json_extract(m.target,'$.agent_id')=:sender ELSE 0 END
            )
            SELECT * FROM replies ORDER BY CASE
                WHEN runtime_outcome='success' OR (runtime_outcome IS NULL AND coordination_proven) THEN 0
                WHEN runtime_outcome IS NOT NULL THEN 1 ELSE 2 END,created_at,message_id LIMIT :limit
        """
        try:
            rows = uow.connection.execute(sql, dict(parent=message_id, workspace=workspace_id,
                sender=sender_agent_id, peer=peer_agent_id, now=now, limit=int(limit))).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("observing direct message replies", exc) from exc
        result = []
        for row in rows:
            item = {name: row[name] for name in ('message_id', 'parent_message_id', 'workspace_id',
                'from_agent_id', 'created_at', 'delivery_status', 'read_at')}
            item['target'] = {'strategy': 'direct', 'agent_id': sender_agent_id}
            item['authority_kind'] = ('runtime_result' if row['runtime_outcome'] is not None
                else 'coordination_request' if row['coordination_proven'] else 'unconfirmed')
            item['runtime_outcome'] = 'completed' if row['runtime_outcome'] == 'success' else row['runtime_outcome']
            result.append(item)
        return result

    def list_for_message(
        self, uow: UnitOfWork, *, message_id: str, now: str
    ) -> list[dict[str, Any]]:
        try:
            rows = uow.connection.execute(
                f"SELECT recipient_agent_id, "
                f"CASE WHEN {self._EXPIRED} THEN ? ELSE status END AS status, "
                f"attempts, read_at "
                f"FROM message_deliveries WHERE message_id = ? ORDER BY rowid ASC",
                (DELIVERY_DELIVERED, now, DELIVERY_UNREAD, message_id),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading message delivery status", exc) from exc
        return [
            {
                "recipient_agent_id": r["recipient_agent_id"],
                "status": r["status"],
                "attempts": r["attempts"],
                "read_at": r["read_at"],
            }
            for r in rows
        ]

    def count_read_before(self, uow: UnitOfWork, *, cutoff: str) -> int:
        """Count ``read`` (history) rows acknowledged before ``cutoff``.

        The prune dry-run view: matches EXACTLY the predicate of
        :meth:`prune_read_before` (defensive ``COALESCE(read_at, created_at)``
        for a hypothetical read row missing its ``read_at`` stamp).
        """
        try:
            row = uow.connection.execute(
                "SELECT COUNT(*) FROM message_deliveries "
                "WHERE status = ? AND COALESCE(read_at, created_at) < ? AND " + self._RETAIN_RUNTIME,
                (DELIVERY_READ, cutoff),
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("counting prunable deliveries", exc) from exc
        return int(row[0])

    def prune_read_before(self, uow: UnitOfWork, *, cutoff: str, limit: int) -> int:
        """Delete up to ``limit`` ``read`` rows acknowledged before ``cutoff``.

        The ONLY delete path on ``message_deliveries``, used exclusively by the
        retention slice. The ``status = 'read'`` predicate is baked into the
        SQL, so the protected lanes are unreachable BY CONSTRUCTION:
        ``unread`` (queued), ``delivered`` (in-flight under a lease) and
        ``parked`` (dead-letter awaiting an operator) rows are never deleted,
        regardless of age - pruning history must never lose an undelivered or
        quarantined message. Bounded by ``limit`` per batch so the WAL writer
        lock is held briefly.
        """
        try:
            cur = uow.connection.execute(
                f"""
                DELETE FROM message_deliveries WHERE delivery_id IN (
                    SELECT delivery_id FROM message_deliveries
                    WHERE status = ? AND COALESCE(read_at, created_at) < ?
                      AND {self._RETAIN_RUNTIME}
                    ORDER BY COALESCE(read_at, created_at) ASC, delivery_id ASC
                    LIMIT ?
                )
                """,
                (DELIVERY_READ, cutoff, int(limit)),
            )
        except sqlite3.Error as exc:
            raise _db_error("pruning read deliveries", exc) from exc
        return int(cur.rowcount)

    @staticmethod
    def _row(row: Any) -> MessageDelivery:
        return MessageDelivery(
            delivery_id=row["delivery_id"],
            message_id=row["message_id"],
            recipient_agent_id=row["recipient_agent_id"],
            status=row["status"],
            created_at=row["created_at"],
            delivered_at=row["delivered_at"],
            lease_expires_at=row["lease_expires_at"],
            read_at=row["read_at"],
        )
