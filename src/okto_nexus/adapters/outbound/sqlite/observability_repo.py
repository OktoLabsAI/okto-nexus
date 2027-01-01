"""SQLite read-only queries for the dashboard (Nexus v2, spec S1 / C6).

Concrete :class:`ObservabilityQueries` adapter. Every method is a SELECT -
this module must never write (rule br_5865bb88). Aggregations carry
defensive LIMITs so a pathological store cannot blow up the API payload.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .delivery_failures import failure_of
from ....application.ports import UnitOfWork
from ....domain.approvals import OPERATOR_AGENT_ID
from ....domain.handoff import (
    EVENT_CLAIMED,
    EVENT_COMPLETED,
    EVENT_CREATED,
    EVENT_REJECTED,
    TERMINAL_STATUSES,
    work_text,
)
from ....domain.message_files import work_files
from ....domain.messages import READ_RECEIPT_KIND
from ....errors import OktoNexusError, db_error_from_exception
from .handoff_repo import dependency_aggregates_for

#: Defensive ceilings (FR5: bounded payloads regardless of store size).
MAX_EDGES = 2000
MAX_HANDOFFS = 1000
MAX_SESSIONS = 2000
MAX_CHANNELS = 500

#: Characters of the body that the messages list shows under the subject.
MESSAGE_PREVIEW_CHARS = 120
#: Characters of the work that a handoff notice shows in a conversation.
HANDOFF_TEXT_CHARS = 2000
#: Characters of the work in a list that shows one line of each.
WORK_LINE_CHARS = 400


def _is_receipt_sql(body: str) -> str:
    """SQL predicate: ``body`` is a read/processing receipt notification.

    The ``instr`` test is a cheap pre-filter. CASE keeps ``json_extract`` safe
    for a non-JSON body, and COALESCE keeps ``NOT (...)`` true for a NULL body.
    """
    return (
        f"COALESCE(instr({body}, '{READ_RECEIPT_KIND}') > 0 "
        f"AND json_extract(CASE WHEN json_valid({body}) THEN {body} "
        f"ELSE '{{}}' END, '$.kind') = '{READ_RECEIPT_KIND}', 0)"
    )


# A recipient can be represented by a direct routing target or by the common
# payload recipient fields.  CASE keeps SQLite's JSON1 functions safe for
# legacy rows whose JSON columns are null or malformed.
_EVENT_RECIPIENT_SQL = """
 AND (
   json_extract(CASE WHEN json_valid(target) THEN target ELSE '{}' END, '$.agent_id') = ?
   OR json_extract(CASE WHEN json_valid(target) THEN target ELSE '{}' END, '$.to_agent_id') = ?
   OR json_extract(CASE WHEN json_valid(payload) THEN payload ELSE '{}' END, '$.recipient_agent_id') = ?
   OR json_extract(CASE WHEN json_valid(payload) THEN payload ELSE '{}' END, '$.to_agent_id') = ?
   OR EXISTS (
     SELECT 1 FROM json_each(
       CASE WHEN json_valid(target) THEN target ELSE '{}' END, '$.recipients'
     ) WHERE value = ?
   )
   OR EXISTS (
     SELECT 1 FROM json_each(
       CASE WHEN json_valid(payload) THEN payload ELSE '{}' END, '$.recipients'
     ) WHERE value = ?
   )
 )
"""

#: Bounded scan for the health event correlation (I7): at most this many
#: handoff lifecycle events per read; beyond it the result is flagged
#: truncated so the payload declares the cap instead of hiding it.
MAX_LIFECYCLE_EVENTS = 5000

#: The ONLY event types the health correlation reads (domain constants, never
#: loose strings - br_2cc10eb0).
_LIFECYCLE_TYPES: tuple[str, ...] = (
    EVENT_CREATED,
    EVENT_CLAIMED,
    EVENT_COMPLETED,
    EVENT_REJECTED,
)


def _loads(text: str | None) -> Any:
    if text is None:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _work(text: str | None) -> Any:
    """The payload of a handoff. Agents also write the work as plain text."""
    value = _loads(text)
    return text if value is None else value


def _db_error(action: str, exc: sqlite3.Error) -> OktoNexusError:
    return db_error_from_exception(action, exc)


def _references(artifacts: Any) -> list[str]:
    return [item for item in artifacts if isinstance(item, str)] if isinstance(artifacts, list) else []


def _message_files(conn, named: dict[str, list[str]]) -> dict[tuple[str, str], dict[str, Any]]:
    """What the page shows of each attached file, by its project and identity."""
    wanted = sorted({ref for refs in named.values() for ref in refs})
    found = {}
    for start in range(0, len(wanted), 500):
        part = wanted[start:start + 500]
        for row in conn.execute(
                "SELECT workspace_id, artifact_id, COALESCE(name, filename, artifact_id) AS name, filename, media_type, size_bytes "
                f"FROM artifacts WHERE artifact_id IN ({','.join('?' * len(part))})", part):
            found[row["workspace_id"], row["artifact_id"]] = {
                "artifact_id": row["artifact_id"], "name": row["name"], "filename": row["filename"],
                "media_type": row["media_type"], "size_bytes": row["size_bytes"] or 0}
    return found


def _separate_sessions(conn, message_ids: tuple[str, ...]) -> dict[str, dict[str, Any]]:
    """Questions that a new session answers outside the conversation of the agent
    (``asked``: each agent and its state), and their answers (``answers``: the question)."""
    found: dict[str, dict[str, Any]] = {}
    if not message_ids:
        return found
    marks = ",".join("?" * len(message_ids))
    for message_id, agent_id, state in conn.execute(
            "SELECT message_id, agent_id, state FROM agent_console_turns WHERE stateless = 1 "
            f"AND message_id IN ({marks}) ORDER BY turn_id", message_ids):
        found.setdefault(message_id, {}).setdefault("asked", []).append({"agent_id": agent_id, "state": state})
    # The answer to a handoff is its result, which names the work and not the message.
    for message_id, question in conn.execute(
            "SELECT m.message_id, t.message_id FROM messages m JOIN agent_console_turns t ON t.agent_id = m.from_agent_id "
            "AND t.stateless = 1 AND (t.message_id = m.parent_message_id OR t.handoff_id = CASE WHEN json_valid(m.body) "
            "AND json_extract(m.body, '$.kind') LIKE 'handoff.%' THEN json_extract(m.body, '$.handoff_id') END) "
            f"WHERE m.message_id IN ({marks})", message_ids):
        found.setdefault(message_id, {})["answers"] = question
    return found


def _delivery_row(conn, delivery) -> dict[str, Any]:
    """One inbox delivery, with its runtime failure when it has one (#105)."""
    row = {k: v for k, v in dict(delivery).items() if k != "runtime_recovery" or v is not None}
    failure = failure_of(conn, row["delivery_id"])
    return row | {"runtime_failure": failure} if failure else row


class SqliteObservabilityQueries:
    """Read-only aggregate queries over the live store."""

    # ------------------------------------------------------------------ #
    def agent_rows(self, uow: UnitOfWork) -> list[dict[str, Any]]:
        try:
            rows = uow.connection.execute(
                """
                SELECT a.agent_id, a.role, a.capabilities, a.last_seen_at,
                       a.api_key_hash, a.is_active, a.tags, a.color, a.metadata, v.avatar,
                       COUNT(s.session_id) AS active_sessions,
                       MAX(s.last_heartbeat_at) AS last_heartbeat_at
                FROM agents a
                LEFT JOIN agent_avatars v ON v.agent_id = a.agent_id
                LEFT JOIN sessions s
                    ON s.agent_id = a.agent_id AND s.status = 'active'
                WHERE a.deleted_at IS NULL
                GROUP BY a.agent_id
                ORDER BY a.created_at, a.agent_id
                """
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading agent presence rows", exc) from exc
        return [
            {
                "agent_id": row["agent_id"],
                "role": row["role"],
                "capabilities": _loads(row["capabilities"]) or {},
                "last_seen_at": row["last_seen_at"],
                "api_key_hash": row["api_key_hash"],
                "is_active": bool(row["is_active"]),
                "active_sessions": int(row["active_sessions"] or 0),
                "last_heartbeat_at": row["last_heartbeat_at"],
                "tags": _loads(row["tags"]) or {},
                "color": row["color"],
                "avatar": row["avatar"],
                "metadata": _loads(row["metadata"]) or {},
            }
            for row in rows
        ]

    def inbox_counts(self, uow: UnitOfWork) -> dict[str, dict[str, int]]:
        try:
            rows = uow.connection.execute(
                """
                SELECT recipient_agent_id, status, COUNT(*) AS n
                FROM message_deliveries
                GROUP BY recipient_agent_id, status
                """
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading inbox lane counts", exc) from exc
        counts: dict[str, dict[str, int]] = {}
        for row in rows:
            counts.setdefault(row["recipient_agent_id"], {})[row["status"]] = int(
                row["n"]
            )
        return counts

    def last_actions_by_agent(
        self, uow: UnitOfWork, *, workspace_id: str | None
    ) -> dict[str, dict[str, Any]]:
        # Each actor's MOST RECENT event (highest event_id) in ONE GROUP-BY -
        # never per-agent (the anti-N+1 rule the handoff aggregates set). With
        # a single MAX() aggregate, SQLite pins the bare `type`/`created_at`
        # columns to the very row that holds the maximum event_id, so the verb
        # and stamp are the winning row's - not an arbitrary group member's.
        # Rows with no actor are excluded (a system event attributes to
        # nobody). Scoped to the workspace when given; agents with no events in
        # scope are absent, so their node keeps a null last_action.
        sql = (
            "SELECT actor_agent_id, type, created_at, MAX(event_id) AS event_id "
            "FROM events WHERE actor_agent_id IS NOT NULL"
            # Receipts are not activity: skip events about a receipt message.
            " AND (type NOT LIKE 'message.%' OR NOT EXISTS ("
            "SELECT 1 FROM messages rm WHERE rm.message_id = "
            "json_extract(CASE WHEN json_valid(events.payload) "
            "THEN events.payload ELSE '{}' END, '$.message_id') AND "
            + _is_receipt_sql("rm.body")
            + "))"
        )
        params: list[Any] = []
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        sql += " GROUP BY actor_agent_id"
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading last action per agent", exc) from exc
        return {
            row["actor_agent_id"]: {"type": row["type"], "at": row["created_at"]}
            for row in rows
        }

    def inbox_depth_by_agent(
        self, uow: UnitOfWork, *, workspace_id: str | None
    ) -> dict[str, int]:
        # Per-recipient count of the PHYSICAL not-yet-read lanes (unread +
        # delivered) in ONE GROUP-BY (the anti-N+1 rule the graph aggregates
        # share). Deliveries are global (ADR 0001), so workspace scoping JOINs
        # messages on workspace_id - the same basis as message_edges /
        # workspace_unread_by_agent. ``None`` = all workspaces (no filter).
        # 'read'/'parked' are excluded: this is pending-attention depth, not
        # lifetime volume. Agents with none are absent (the node reads 0).
        sql = (
            "SELECT d.recipient_agent_id AS agent_id, COUNT(*) AS n "
            "FROM message_deliveries d "
            "JOIN messages m ON m.message_id = d.message_id "
            "WHERE d.status IN ('unread', 'delivered')"
        )
        params: list[Any] = []
        if workspace_id is not None:
            sql += " AND m.workspace_id = ?"
            params.append(workspace_id)
        sql += " GROUP BY d.recipient_agent_id"
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading inbox depth per agent", exc) from exc
        return {row["agent_id"]: int(row["n"]) for row in rows}

    def open_handoffs_by_agent(
        self, uow: UnitOfWork, *, workspace_id: str | None
    ) -> dict[str, int]:
        # Per-agent count of NON-TERMINAL handoffs the agent is involved in,
        # attributing each open handoff to BOTH its origin (from_agent_id) and
        # its current holder (claimed_by) via a UNION ALL, in ONE pass
        # (anti-N+1). Non-terminal = OPEN/CLAIMED/VERIFYING (domain
        # V1_STATUSES - TERMINAL_STATUSES); terminal handoffs never count.
        # ``None`` = all workspaces. claimed_by IS NULL until a claim, so the
        # holder arm filters it out; a handoff claimed by its own originator
        # counts twice (awaited + owned) - the UNION ALL intent.
        where = "status IN ('OPEN', 'CLAIMED', 'VERIFYING')"
        params: list[Any] = []
        if workspace_id is not None:
            where += " AND workspace_id = ?"
            params.append(workspace_id)
        sql = (
            "SELECT agent_id, COUNT(*) AS n FROM ("
            f"  SELECT from_agent_id AS agent_id FROM handoffs WHERE {where}"
            "  UNION ALL"
            f"  SELECT claimed_by AS agent_id FROM handoffs "
            f"  WHERE {where} AND claimed_by IS NOT NULL"
            ") GROUP BY agent_id"
        )
        try:
            rows = uow.connection.execute(sql, tuple(params) + tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading open handoffs per agent", exc) from exc
        return {row["agent_id"]: int(row["n"]) for row in rows}

    def message_edges(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        since_iso: str,
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT m.from_agent_id AS from_agent,
                   d.recipient_agent_id AS to_agent,
                   COUNT(*) AS count,
                   MAX(m.created_at) AS last_at,
                   SUM(CASE WHEN d.status = 'unread' THEN 1 ELSE 0 END) AS unread,
                   SUM(CASE WHEN d.status = 'delivered' THEN 1 ELSE 0 END) AS delivered,
                   MAX(COALESCE(d.read_at, d.delivered_at)) AS last_done_at
            FROM message_deliveries d
            JOIN messages m ON m.message_id = d.message_id
            WHERE m.created_at >= ?
        """
        sql += " AND NOT " + _is_receipt_sql("m.body")
        params: list[Any] = [since_iso]
        if workspace_id is not None:
            sql += " AND m.workspace_id = ?"
            params.append(workspace_id)
        sql += (
            " GROUP BY m.from_agent_id, d.recipient_agent_id"
            " ORDER BY count DESC, last_at DESC"
            f" LIMIT {MAX_EDGES}"
        )
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("aggregating message edges", exc) from exc
        return [
            {
                "from": row["from_agent"],
                "to": row["to_agent"],
                "count": int(row["count"]),
                "last_at": row["last_at"],
                "in_flight": {
                    "unread": int(row["unread"] or 0),
                    "delivered": int(row["delivered"] or 0),
                },
                # Most recent COMPLETED hop (pulled or acked) in the pair:
                # the anchor of the dashboard's grey flow-decay edge.
                "last_done_at": row["last_done_at"],
            }
            for row in rows
        ]

    def handoff_rows(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        statuses: tuple[str, ...] | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
        from_agent_id: str | None = None,
        to_agent_id: str | None = None,
        handoff_id: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT handoff_id, workspace_id, status, created_at, updated_at, "
            "from_agent_id, claimed_by, claim_epoch, target, payload, visibility, lease_expires_at, "
            "trace_id, acceptance_criteria, verify_by, verification_feedback, "
            "result, rejected_reason "
            "FROM handoffs WHERE 1=1"
        )
        params: list[Any] = []
        if handoff_id is not None:
            sql += " AND handoff_id = ?"
            params.append(handoff_id)
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            sql += f" AND status IN ({placeholders})"
            params.extend(statuses)
        if since_iso is not None:
            sql += " AND created_at >= ?"
            params.append(since_iso)
        if until_iso is not None:
            sql += " AND created_at <= ?"
            params.append(until_iso)
        if from_agent_id is not None:
            sql += " AND from_agent_id = ?"
            params.append(from_agent_id)
        if to_agent_id is not None:
            sql += (
                " AND ((target IS NOT NULL AND json_valid(target) "
                "AND json_extract(target, '$.agent_id') = ?) OR claimed_by = ?)"
            )
            params.extend((to_agent_id, to_agent_id))
        sql += f" ORDER BY created_at DESC, rowid DESC LIMIT {MAX_HANDOFFS}"
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading handoffs", exc) from exc
        items: list[dict[str, Any]] = []
        for row in rows:
            item = {
                "handoff_id": row["handoff_id"],
                "workspace_id": row["workspace_id"],
                "status": row["status"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "from_agent_id": row["from_agent_id"],
                "claimed_by": row["claimed_by"],
                "target": _loads(row["target"]),
                "payload": _work(row["payload"]),
                "visibility": row["visibility"],
                "lease_expires_at": row["lease_expires_at"],
                "claim_epoch": row["claim_epoch"],
                "trace_id": row["trace_id"],
            }
            # Verification contract (I4/FR6): the three columns surface
            # top-level ONLY when non-NULL - a non-verifiable handoff keeps
            # its pre-I4 row shape. verify_by is always materialised
            # alongside acceptance_criteria (BR8), so it rides that check.
            if row["acceptance_criteria"] is not None:
                item["acceptance_criteria"] = _loads(row["acceptance_criteria"])
                item["verify_by"] = _loads(row["verify_by"])
            if row["verification_feedback"] is not None:
                item["verification_feedback"] = row["verification_feedback"]
            # Terminal outcomes complete the original handoff request in the
            # operator UI. Keep result opaque, matching handoff_get: strings
            # remain byte-for-byte and JSON submitted by an agent stays TEXT.
            if row["result"] is not None:
                item["result"] = row["result"]
            if row["rejected_reason"] is not None:
                item["rejected_reason"] = row["rejected_reason"]
            items.append(item)
        return items

    def team_work(self, uow: UnitOfWork, *, since_iso: str, limit: int, ended_limit: int) -> dict[str, Any]:
        ended = f"({','.join('?' for _ in TERMINAL_STATUSES)})"
        states = sorted(TERMINAL_STATUSES)
        columns = ("handoff_id, status, from_agent_id AS sender, COALESCE(claimed_by, "
                   "json_extract(CASE WHEN json_valid(target) THEN target ELSE '{}' END, '$.agent_id')) AS worker, "
                   "payload, created_at, updated_at")
        try:
            active = uow.connection.execute(
                f"SELECT {columns} FROM handoffs WHERE status NOT IN {ended} "
                "ORDER BY updated_at DESC, handoff_id LIMIT ?", (*states, limit)).fetchall()
            done = uow.connection.execute(
                f"SELECT {columns} FROM handoffs WHERE status IN {ended} AND updated_at >= ? "
                "ORDER BY updated_at DESC, handoff_id LIMIT ?", (*states, since_iso, ended_limit)).fetchall()
            total, completed = uow.connection.execute(
                f"SELECT SUM(status NOT IN {ended}), SUM(status = 'COMPLETED' AND updated_at >= ?) FROM handoffs",
                (*states, since_iso)).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("reading the work of the team", exc) from exc

        def shape(row):
            return {"handoff_id": row["handoff_id"], "status": row["status"], "from": row["sender"], "to": row["worker"],
                    "text": work_text(row["payload"], WORK_LINE_CHARS), "created_at": row["created_at"],
                    "updated_at": row["updated_at"] or row["created_at"]}
        return {"active": [shape(row) for row in active], "ended": [shape(row) for row in done],
                "active_total": int(total or 0), "completed": int(completed or 0)}

    def handoff_runtime_facts(self, uow, handoff_ids):
        from .handoff_runtime_views import SqliteHandoffRuntimeViewRepository
        return SqliteHandoffRuntimeViewRepository().handoffs(uow, handoff_ids)

    def contained_claimant_sessions(self, uow, claims):
        """Latest execution session per claimant, when the hub contained it.

        ``claims`` maps handoff_id to ``(agent_id, claimed_since)``. A handoff
        is listed when the newest session of the agent has a containment
        reason and ``contained_at >= claimed_since``. A newer session means
        the agent restarted and no longer is in the lost state.
        """
        agents = sorted({agent for agent, _ in claims.values()})
        if not agents:
            return {}
        marks = ",".join("?" for _ in agents)
        try:
            rows = uow.connection.execute(
                "SELECT agent_id,session_id,containment_reason,contained_at FROM ("
                "SELECT ep.agent_id,s.session_id,s.containment_reason,s.contained_at,"
                "ROW_NUMBER() OVER (PARTITION BY ep.agent_id ORDER BY s.rowid DESC) AS n "
                "FROM execution_sessions s "
                "JOIN execution_bindings b ON b.server_id=s.server_id AND b.executor_id=s.executor_id "
                "AND b.binding_id=s.binding_id JOIN agent_endpoints ep ON ep.endpoint_id=b.endpoint_id "
                f"WHERE ep.agent_id IN ({marks})) WHERE n=1 AND containment_reason IS NOT NULL",
                agents).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading contained claimant sessions", exc) from exc
        latest = {row["agent_id"]: row for row in rows}
        return {
            handoff_id: {"reason": latest[agent]["containment_reason"],
                         "session_id": latest[agent]["session_id"], "at": latest[agent]["contained_at"]}
            for handoff_id, (agent, since) in claims.items()
            if agent in latest and (latest[agent]["contained_at"] or "") >= since
        }

    def handoff_dependency_aggregates(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        handoff_ids: list[str],
    ) -> dict[str, dict[str, Any]]:
        """Dependency aggregates for a page of handoff ids (I5, one query).

        Thin delegation to the single shared implementation in
        :func:`okto_nexus.adapters.outbound.sqlite.handoff_repo.dependency_aggregates_for`
        - ids absent from the result have no dependencies. Serializers merge
        ``depends_on`` + the counters into a row ONLY when present, so
        dependency-free handoffs keep their exact pre-I5 shape.
        """
        return dependency_aggregates_for(
            uow, workspace_id=workspace_id, handoff_ids=handoff_ids
        )

    def channel_rows(
        self, uow: UnitOfWork, *, workspace_id: str | None
    ) -> list[dict[str, Any]]:
        sql = "SELECT channel_id, workspace_id, name, created_at FROM channels"
        params: tuple[Any, ...] = ()
        if workspace_id is not None:
            sql += " WHERE workspace_id = ?"
            params = (workspace_id,)
        sql += f" ORDER BY created_at, channel_id LIMIT {MAX_CHANNELS}"
        try:
            rows = uow.connection.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading channels", exc) from exc
        return [dict(row) for row in rows]

    def session_rows(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        sql = (
            "SELECT session_id, agent_id, workspace_id, status, started_at, "
            "last_heartbeat_at, closed_at FROM sessions WHERE 1=1"
        )
        params: list[Any] = []
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if status is not None:
            sql += " AND status = ?"
            params.append(status)
        sql += f" ORDER BY started_at DESC, session_id LIMIT {MAX_SESSIONS}"
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading sessions", exc) from exc
        return [dict(row) for row in rows]

    def messages_page(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        agent_id: str | None,
        channel_id: str | None,
        lane: str | None,
        since_iso: str | None,
        until_iso: str | None,
        page: int,
        page_size: int,
        peer_id: str | None = None,
        from_agent_id: str | None = None,
        to_agent_id: str | None = None,
        undelivered_only: bool = False,
        include_body: bool = False,
        message_id: str | None = None,
        include_receipts: bool = False,
        between_agents: bool = False,
    ) -> tuple[list[dict[str, Any]], int]:
        where = ["1=1"]
        params: list[Any] = []
        if message_id is not None:
            where.append("m.message_id = ?")
            params.append(message_id)
        elif not include_receipts:
            where.append("NOT " + _is_receipt_sql("m.body"))
        if between_agents:
            where.append("m.from_agent_id <> ? AND EXISTS (SELECT 1 FROM message_deliveries db "
                         "WHERE db.message_id = m.message_id AND db.recipient_agent_id <> ?)")
            params.extend((OPERATOR_AGENT_ID, OPERATOR_AGENT_ID))
        if workspace_id is not None:
            where.append("m.workspace_id = ?")
            params.append(workspace_id)
        if channel_id is not None:
            where.append("m.channel_id = ?")
            params.append(channel_id)
        if since_iso is not None:
            where.append("m.created_at >= ?")
            params.append(since_iso)
        if until_iso is not None:
            where.append("m.created_at <= ?")
            params.append(until_iso)
        if agent_id is not None and peer_id is not None:
            # The pair's CONVERSATION, both directions (chat panel).
            where.append(
                "((m.from_agent_id = ? AND EXISTS (SELECT 1 FROM message_deliveries dd "
                "WHERE dd.message_id = m.message_id AND dd.recipient_agent_id = ?)) OR "
                "(m.from_agent_id = ? AND EXISTS (SELECT 1 FROM message_deliveries dd "
                "WHERE dd.message_id = m.message_id AND dd.recipient_agent_id = ?)))"
            )
            params.extend([agent_id, peer_id, peer_id, agent_id])
        elif agent_id is not None:
            where.append(
                "(m.from_agent_id = ? OR EXISTS (SELECT 1 FROM message_deliveries dd "
                "WHERE dd.message_id = m.message_id AND dd.recipient_agent_id = ?))"
            )
            params.extend([agent_id, agent_id])
        # Independent, AND-combined directional filters (dashboard DE/PARA).
        # Compose with agent/peer above and with each other.
        if from_agent_id is not None:
            where.append("m.from_agent_id = ?")
            params.append(from_agent_id)
        if to_agent_id is not None:
            where.append(
                "EXISTS (SELECT 1 FROM message_deliveries dr "
                "WHERE dr.message_id = m.message_id AND dr.recipient_agent_id = ?)"
            )
            params.append(to_agent_id)
        if undelivered_only:
            # Persisted sends that fanned out to NOBODY (failed tab); only
            # meaningful for the agent's OWN sends.
            if agent_id is not None:
                where.append("m.from_agent_id = ?")
                params.append(agent_id)
            where.append(
                "NOT EXISTS (SELECT 1 FROM message_deliveries dn "
                "WHERE dn.message_id = m.message_id)"
            )
        if lane is not None:
            where.append(
                "EXISTS (SELECT 1 FROM message_deliveries dl "
                "WHERE dl.message_id = m.message_id AND dl.status = ?)"
            )
            params.append(lane)
        where_sql = " AND ".join(where)

        try:
            total_row = uow.connection.execute(
                f"SELECT COUNT(*) FROM messages m WHERE {where_sql}", tuple(params)
            ).fetchone()
            total = int(total_row[0])

            offset = (page - 1) * page_size
            rows = uow.connection.execute(
                f"""
                SELECT m.message_id, m.workspace_id, m.channel_id, m.from_agent_id,
                       m.created_at, m.subject, m.body, m.target, m.artifacts,
                       m.trace_id, {_is_receipt_sql("m.body")} AS is_receipt
                FROM messages m WHERE {where_sql}
                ORDER BY m.created_at DESC, m.rowid DESC
                LIMIT ? OFFSET ?
                """,
                tuple(params) + (page_size, offset),
            ).fetchall()

            # Correlate only persisted runtime publications, never agent-written
            # titles/body claims. This also labels historical partial replies.
            runtime_results = {}
            if rows:
                placeholders = ','.join('?' for _ in rows)
                runtime_results = {r['publication_message_id']: r for r in uow.connection.execute(
                    f'SELECT publication_message_id,delivery_outcome,output_truncated,relay_state,relay_reason FROM runtime_results '
                    f'WHERE publication_message_id IN ({placeholders})',
                    tuple(row['message_id'] for row in rows)).fetchall()}
            # A handoff notice names the work only by its id. The person reads
            # the work itself and its present state.
            handoffs = {}
            if rows:
                handoffs = {r[0]: r for r in uow.connection.execute(
                    f"""SELECT m.message_id, h.handoff_id, h.status, h.payload
                    FROM messages m JOIN handoffs h ON h.workspace_id = m.workspace_id AND h.handoff_id =
                        CASE WHEN json_valid(m.body) AND json_extract(m.body, '$.kind') LIKE 'handoff.%'
                             THEN json_extract(m.body, '$.handoff_id') END
                    WHERE m.message_id IN ({placeholders})""",
                    tuple(row['message_id'] for row in rows))}
            named = {row["message_id"]: _references(_loads(row["artifacts"])) or (
                work_files(handoffs[row["message_id"]][3]) if row["message_id"] in handoffs else []) for row in rows}
            files = _message_files(uow.connection, named)
            separate = _separate_sessions(uow.connection, tuple(row["message_id"] for row in rows))
            items: list[dict[str, Any]] = []
            for row in rows:
                deliveries = uow.connection.execute(
                    """
                    SELECT delivery_id, recipient_agent_id, status, created_at,
                           delivered_at, read_at,
                           (SELECT p.status FROM runtime_pending_deliveries p WHERE p.delivery_id=message_deliveries.delivery_id AND p.status IN ('waiting','attention')) runtime_recovery
                    FROM message_deliveries WHERE message_id = ?
                    ORDER BY created_at, delivery_id
                    """,
                    (row["message_id"],),
                ).fetchall()
                body = row["body"] or ""
                item = {
                    "message_id": row["message_id"],
                    "workspace_id": row["workspace_id"],
                    "channel_id": row["channel_id"],
                    "from_agent_id": row["from_agent_id"],
                    "created_at": row["created_at"],
                    "subject": row["subject"],
                    "target": _loads(row["target"]),
                    "trace_id": row["trace_id"],
                    "kind": "receipt" if row["is_receipt"] else "message",
                    "preview": body[:MESSAGE_PREVIEW_CHARS],
                    "deliveries": [_delivery_row(uow.connection, d) for d in deliveries],
                }
                work = handoffs.get(row["message_id"])
                # A preview that cuts the data of a notice cannot be read.
                if include_body or work is not None:
                    item["body"] = body
                    if work is not None:
                        item["handoff"] = {"handoff_id": work[1], "status": work[2],
                                           "text": work_text(work[3], HANDOFF_TEXT_CHARS)}
                if row["message_id"] in separate:
                    item["separate"] = separate[row["message_id"]]
                result = runtime_results.get(row['message_id'])
                if result is not None:
                    item['runtime_result'] = {
                        'outcome': result['delivery_outcome'],
                        'partial': result['delivery_outcome'] in ('interrupted', 'failed') or bool(result['output_truncated']),
                        'relay_state': result['relay_state'],
                        'relay_reason': result['relay_reason'],
                    }
                artifacts = _loads(row["artifacts"])
                if isinstance(artifacts, list) and artifacts:
                    item["artifacts"] = artifacts
                if named[row["message_id"]]:
                    # A name for the person. A file that is gone has none.
                    item["files"] = [files.get((row["workspace_id"], ref), {"artifact_id": ref})
                                     for ref in named[row["message_id"]]]
                items.append(item)
        except sqlite3.Error as exc:
            raise _db_error("reading message history", exc) from exc
        return items, total

    def agent_unread_deliveries(
        self,
        uow: UnitOfWork,
        *,
        agent_id: str,
        since_iso: str | None,
        limit: int,
    ) -> tuple[list[dict[str, Any]], int]:
        """Unread deliveries addressed to one agent: (newest ``limit`` rows, count).

        Counts only deliveries whose own status is ``unread`` and whose own
        recipient is ``agent_id``. Read receipt notifications do not count.
        ``since_iso`` keeps only deliveries created strictly after that
        timestamp.
        """
        # A read receipt is a notification about a message, not a message.
        # CASE keeps json_extract away from bodies that are not JSON.
        where = (
            "d.recipient_agent_id = ? AND d.status = 'unread' "
            "AND NOT COALESCE(CASE WHEN json_valid(m.body) "
            "THEN json_extract(m.body, '$.kind') END = 'message.read_receipt', 0)"
        )
        params: list[Any] = [agent_id]
        if since_iso is not None:
            where += " AND d.created_at > ?"
            params.append(since_iso)
        try:
            total = int(
                uow.connection.execute(
                    "SELECT COUNT(*) FROM message_deliveries d "
                    f"JOIN messages m ON m.message_id = d.message_id WHERE {where}",
                    tuple(params),
                ).fetchone()[0]
            )
            rows = uow.connection.execute(
                f"""
                SELECT m.message_id, m.workspace_id, m.from_agent_id, m.subject,
                       substr(m.body, 1, 160) AS preview, d.created_at,
                       CASE WHEN json_valid(m.body) THEN json_extract(m.body, '$.kind') END AS notice, h.payload AS work
                FROM message_deliveries d
                JOIN messages m ON m.message_id = d.message_id
                LEFT JOIN handoffs h ON h.workspace_id = m.workspace_id AND h.handoff_id =
                    CASE WHEN json_valid(m.body) AND json_extract(m.body, '$.kind') LIKE 'handoff.%'
                         THEN json_extract(m.body, '$.handoff_id') END
                WHERE {where}
                ORDER BY d.created_at DESC, m.rowid DESC
                LIMIT ?
                """,
                (*params, limit),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading unread deliveries", exc) from exc
        items = []
        for row in rows:
            item = {name: row[name] for name in ("message_id", "workspace_id", "from_agent_id", "subject", "preview", "created_at")}
            if row["work"] is not None:  # The words of the work, because the notice has only an id.
                item["handoff"] = {"kind": row["notice"], "text": work_text(row["work"], WORK_LINE_CHARS)}
            items.append(item)
        return items, total

    def conversation_peers(self, uow: UnitOfWork, *, agent_id: str) -> dict[str, Any]:
        """Aggregate conversation partners + failed-send count in SQL.

        One UNION of the outbound (per-delivery recipient) and inbound
        (per-sender) directions, grouped per peer - O(peers) rows out,
        regardless of history size, so the chat's peer picker scales.
        """
        try:
            rows = uow.connection.execute(
                """
                SELECT peer, COUNT(*) AS count, MAX(at) AS last_at FROM (
                    SELECT d.recipient_agent_id AS peer, m.created_at AS at
                    FROM messages m
                    JOIN message_deliveries d ON d.message_id = m.message_id
                    WHERE m.from_agent_id = ?
                    UNION ALL
                    SELECT m.from_agent_id AS peer, m.created_at AS at
                    FROM messages m
                    JOIN message_deliveries d ON d.message_id = m.message_id
                    WHERE d.recipient_agent_id = ? AND m.from_agent_id != ?
                )
                GROUP BY peer
                ORDER BY last_at DESC
                """,
                (agent_id, agent_id, agent_id),
            ).fetchall()
            failed_row = uow.connection.execute(
                """
                SELECT COUNT(*) FROM messages m
                WHERE m.from_agent_id = ?
                  AND NOT EXISTS (SELECT 1 FROM message_deliveries dn
                                  WHERE dn.message_id = m.message_id)
                """,
                (agent_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("aggregating conversation peers", exc) from exc
        return {
            "items": [dict(row) for row in rows],
            "failed_count": int(failed_row[0]),
        }

    def events_after(
        self,
        uow: UnitOfWork,
        *,
        cursor: int,
        workspace_id: str | None,
        stream: str | None,
        limit: int,
        type_: str | None = None,
        actor_agent_id: str | None = None,
        trace_id: str | None = None,
        recipient_agent_id: str | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        # type_/actor_agent_id are optional equality filters (dashboard FR1):
        # absent -> no filter (byte-for-byte the prior behaviour). visibility
        # and target travel with the row so the detail modal can show them.
        sql = (
            "SELECT event_id, workspace_id, stream, type, created_at, "
            "actor_agent_id, payload, visibility, target FROM events "
            "WHERE event_id > ?"
        )
        params: list[Any] = [cursor]
        if workspace_id is not None:
            sql += " AND workspace_id = ?"
            params.append(workspace_id)
        if stream is not None:
            sql += " AND stream = ?"
            params.append(stream)
        if type_ is not None:
            sql += " AND type = ?"
            params.append(type_)
        if actor_agent_id is not None:
            sql += " AND actor_agent_id = ?"
            params.append(actor_agent_id)
        if trace_id is not None:
            # Payload-level filter (I1): the trace has no events column - it
            # rides the JSON payload, so the predicate must stay in SQL for
            # LIMIT/next_cursor to keep their meaning across filtered pages.
            sql += (
                " AND payload IS NOT NULL AND json_valid(payload)"
                " AND json_extract(payload, '$.trace_id') = ?"
            )
            params.append(trace_id)
        if since_iso is not None:
            sql += " AND created_at >= ?"
            params.append(since_iso)
        if until_iso is not None:
            sql += " AND created_at <= ?"
            params.append(until_iso)
        if recipient_agent_id is not None:
            sql += _EVENT_RECIPIENT_SQL
            params.extend([recipient_agent_id] * 6)
        sql += " ORDER BY event_id ASC LIMIT ?"
        params.append(limit)
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading events after cursor", exc) from exc
        items: list[dict[str, Any]] = []
        for row in rows:
            payload = _loads(row["payload"])
            items.append(
                {
                    "event_id": int(row["event_id"]),
                    "workspace_id": row["workspace_id"],
                    "stream": row["stream"],
                    "type": row["type"],
                    "created_at": row["created_at"],
                    "actor_agent_id": row["actor_agent_id"],
                    "payload": payload,
                    "trace_id": payload.get("trace_id")
                    if isinstance(payload, dict)
                    else None,
                    "visibility": row["visibility"],
                    "target": _loads(row["target"]),
                }
            )
        return items

    def event_timeline(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        stream: str | None,
        type_: str | None,
        actor_agent_id: str | None,
        recipient_agent_id: str | None,
        trace_id: str | None,
        since_iso: str,
        until_iso: str,
        bucket_seconds: int,
    ) -> list[dict[str, Any]]:
        where = ["created_at >= ?", "created_at <= ?", "unixepoch(created_at) IS NOT NULL"]
        params: list[Any] = [since_iso, until_iso]
        if workspace_id is not None:
            where.append("workspace_id = ?")
            params.append(workspace_id)
        if stream is not None:
            where.append("stream = ?")
            params.append(stream)
        if type_ is not None:
            where.append("type = ?")
            params.append(type_)
        if actor_agent_id is not None:
            where.append("actor_agent_id = ?")
            params.append(actor_agent_id)
        if trace_id is not None:
            where.append(
                "payload IS NOT NULL AND json_valid(payload) "
                "AND json_extract(payload, '$.trace_id') = ?"
            )
            params.append(trace_id)
        recipient_sql = ""
        if recipient_agent_id is not None:
            recipient_sql = _EVENT_RECIPIENT_SQL
            params.extend([recipient_agent_id] * 6)
        sql = f"""
            SELECT CAST(unixepoch(created_at) / ? AS INTEGER) * ? AS bucket_epoch,
                   type, COUNT(*) AS count
            FROM events
            WHERE {' AND '.join(where)} {recipient_sql}
            GROUP BY bucket_epoch, type
            ORDER BY bucket_epoch, type
        """
        try:
            rows = uow.connection.execute(
                sql, (bucket_seconds, bucket_seconds, *params)
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("aggregating event timeline", exc) from exc
        grouped: dict[int, dict[str, Any]] = {}
        for row in rows:
            epoch = int(row["bucket_epoch"])
            item = grouped.setdefault(epoch, {"bucket_epoch": epoch, "by_type": {}})
            item["by_type"][row["type"]] = int(row["count"])
        return list(grouped.values())

    def workspace_message_count(
        self, uow: UnitOfWork, *, workspace_id: str, since_iso: str
    ) -> int:
        # TRUE total of the workspace's messages in the window (workspace-scoped,
        # idx_messages_workspace on (workspace_id, created_at) keeps this cheap).
        try:
            row = uow.connection.execute(
                "SELECT COUNT(*) FROM messages "
                "WHERE workspace_id = ? AND created_at >= ?",
                (workspace_id, since_iso),
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("counting workspace messages", exc) from exc
        return int(row[0])

    def workspace_message_rows(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str,
        since_iso: str,
        limit: int,
    ) -> list[dict[str, Any]]:
        # Bounded fetch of the window's rows, NEWEST first (so a truncated window
        # keeps the most recent messages). Tokens are NOT computed here -
        # length() counts characters, not tokens; the service tokenises in
        # Python over these rows behind the Tokenizer port.
        try:
            rows = uow.connection.execute(
                """
                SELECT message_id, from_agent_id, body, created_at
                FROM messages
                WHERE workspace_id = ? AND created_at >= ?
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (workspace_id, since_iso, int(limit)),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading workspace message rows", exc) from exc
        return [
            {
                "message_id": row["message_id"],
                "from_agent_id": row["from_agent_id"],
                "body": row["body"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def workspace_event_stats(
        self, uow: UnitOfWork, *, workspace_id: str, since_iso: str
    ) -> dict[str, Any]:
        # Windowed COUNT + overall MAX(created_at) in one pass, workspace-scoped.
        try:
            row = uow.connection.execute(
                """
                SELECT
                    SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS n_window,
                    MAX(created_at) AS last_at
                FROM events
                WHERE workspace_id = ?
                """,
                (since_iso, workspace_id),
            ).fetchone()
        except sqlite3.Error as exc:
            raise _db_error("reading workspace event stats", exc) from exc
        return {
            "count": int(row["n_window"] or 0),
            "last_event_at": row["last_at"],
        }

    def workspace_delivery_health(
        self, uow: UnitOfWork, *, workspace_id: str
    ) -> dict[str, int]:
        # Inbox health for a workspace: deliveries are GLOBAL (ADR 0001) so JOIN
        # to messages on workspace_id. Physical lane (same basis as inbox_counts).
        try:
            rows = uow.connection.execute(
                """
                SELECT d.status AS status, COUNT(*) AS n
                FROM message_deliveries d
                JOIN messages m ON m.message_id = d.message_id
                WHERE m.workspace_id = ? AND d.status IN ('unread', 'parked')
                GROUP BY d.status
                """,
                (workspace_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading workspace delivery health", exc) from exc
        out = {"unread": 0, "parked": 0}
        for row in rows:
            out[row["status"]] = int(row["n"])
        return out

    def handoff_lifecycle_events(
        self, uow: UnitOfWork, *, workspace_id: str, since_iso: str
    ) -> tuple[list[tuple[str, str, str]], bool]:
        """Windowed handoff lifecycle events as ``(handoff_id, type, created_at)``.

        Only the four types the health correlation reads (created/claimed/
        completed/rejected), workspace-scoped, created at/after ``since_iso``,
        in ``event_id`` (i.e. append) order, capped at
        :data:`MAX_LIFECYCLE_EVENTS`. ``handoff_id`` is parsed HERE from the
        JSON payload (events keep it payload-level, same as trace_id); a row
        without a string handoff_id is skipped - it can neither correlate nor
        be attributed. Returns ``(tuples, truncated)``.
        """
        placeholders = ",".join("?" for _ in _LIFECYCLE_TYPES)
        try:
            rows = uow.connection.execute(
                f"""
                SELECT type, created_at, payload
                FROM events
                WHERE workspace_id = ? AND created_at >= ?
                  AND type IN ({placeholders})
                ORDER BY event_id
                LIMIT ?
                """,
                (workspace_id, since_iso, *_LIFECYCLE_TYPES, MAX_LIFECYCLE_EVENTS + 1),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading handoff lifecycle events", exc) from exc
        truncated = len(rows) > MAX_LIFECYCLE_EVENTS
        items: list[tuple[str, str, str]] = []
        for row in rows[:MAX_LIFECYCLE_EVENTS]:
            payload = _loads(row["payload"])
            handoff_id = (
                payload.get("handoff_id") if isinstance(payload, dict) else None
            )
            if isinstance(handoff_id, str) and handoff_id:
                items.append((handoff_id, row["type"], row["created_at"]))
        return items, truncated

    def workspace_unread_by_agent(
        self, uow: UnitOfWork, *, workspace_id: str
    ) -> list[dict[str, Any]]:
        """Unread delivery counts per recipient for THIS workspace (snapshot).

        Deliveries are global (ADR 0001), so this JOINs to ``messages`` on
        ``workspace_id`` - the same basis as ``workspace_delivery_health``,
        broken down by recipient. Ordered by count DESC (agent_id ASC on
        ties, for determinism).
        """
        try:
            rows = uow.connection.execute(
                """
                SELECT d.recipient_agent_id AS agent_id, COUNT(*) AS n
                FROM message_deliveries d
                JOIN messages m ON m.message_id = d.message_id
                WHERE m.workspace_id = ? AND d.status = 'unread'
                GROUP BY d.recipient_agent_id
                ORDER BY n DESC, d.recipient_agent_id
                """,
                (workspace_id,),
            ).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("reading workspace unread by agent", exc) from exc
        return [{"agent_id": row["agent_id"], "unread": int(row["n"])} for row in rows]

    def distinct_event_types(
        self, uow: UnitOfWork, *, workspace_id: str | None
    ) -> list[str]:
        # Powers the dashboard type filter (FR2): the type vocabulary is open,
        # so the picker is derived from the data, never hardcoded.
        sql = "SELECT DISTINCT type FROM events"
        params: list[Any] = []
        if workspace_id is not None:
            sql += " WHERE workspace_id = ?"
            params.append(workspace_id)
        sql += " ORDER BY type ASC"
        try:
            rows = uow.connection.execute(sql, tuple(params)).fetchall()
        except sqlite3.Error as exc:
            raise _db_error("listing distinct event types", exc) from exc
        return [row["type"] for row in rows]
