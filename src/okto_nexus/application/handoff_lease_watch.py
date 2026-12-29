"""Read helpers for the handoff lease watch (#92).

The helpers read the connection of the caller's unit of work. They never write.
Progress is any message from the claimant to the creator after the lease start.
System notices and read receipts do not count as progress.
"""
from __future__ import annotations

import json
from typing import Any

from ..domain.base import iso_plus, iso_to_epoch

# The server sends notices and receipts in an agent's name. They count as
# neither progress nor an explicit reply. Both queries alias messages as m.
NON_NOTICE_MESSAGE_SQL = (
    "m.message_id NOT LIKE 'msg\\_claimant\\_contained\\_%' ESCAPE '\\' "
    "AND COALESCE(CASE WHEN json_valid(m.body) THEN json_extract(m.body,'$.kind') END,'') "
    "NOT LIKE 'handoff.%' "
    "AND COALESCE(CASE WHEN json_valid(m.body) THEN json_extract(m.body,'$.kind') END,'') "
    "NOT LIKE 'message.%'")


def lease_start(lease_expires_at: str, ttl_seconds: int) -> str:
    """Return the start of the lease in canonical form."""
    return iso_plus(lease_expires_at, -int(ttl_seconds))


def last_progress_at(conn, *, claimant: str, creator: str, since: str) -> str | None:
    """Return the time of the last claimant message to the creator after ``since``."""
    row = conn.execute(
        "SELECT MAX(m.created_at) FROM messages m JOIN message_deliveries d USING(message_id) "
        "WHERE m.from_agent_id=? AND d.recipient_agent_id=? AND m.created_at>=? AND " + NON_NOTICE_MESSAGE_SQL,
        (claimant, creator, since)).fetchone()
    return row[0] if row else None


def claimant_session(conn, *, workspace_id: str, agent_id: str) -> dict[str, Any] | None:
    """Return the state of the newest runtime session of ``agent_id`` or None.

    ``busy`` is True while a turn has no final receipt; ``turn_started_at`` is
    the admission time of that turn (#97). ``last_turn_end_at``,
    ``last_turn_state`` and ``last_error_code`` come from the last final turn
    receipt.
    """
    op = conn.execute(
        "SELECT server_id,executor_id,session_id FROM execution_operations "
        "WHERE subject_agent_id=? AND workspace_id=? ORDER BY created_at DESC LIMIT 1",
        (agent_id, workspace_id)).fetchone()
    if op is None:
        return None
    session = conn.execute(
        "SELECT lifecycle_state FROM execution_sessions WHERE server_id=? AND executor_id=? AND session_id=?",
        (op['server_id'], op['executor_id'], op['session_id'])).fetchone()
    turn = conn.execute(
        "SELECT r.received_at,r.error_code,r.stage FROM execution_operations o JOIN execution_receipts r "
        "ON r.server_id=o.server_id AND r.executor_id=o.executor_id AND r.operation_id=o.operation_id "
        "WHERE o.server_id=? AND o.executor_id=? AND o.session_id=? AND o.action='turn.submit' "
        "AND r.stage IN ('SUCCEEDED','FAILED','CANCELLED') ORDER BY r.received_at DESC LIMIT 1",
        (op['server_id'], op['executor_id'], op['session_id'])).fetchone()
    running = conn.execute(
        "SELECT o.created_at FROM execution_operations o "
        "WHERE o.server_id=? AND o.executor_id=? AND o.session_id=? AND o.action='turn.submit' "
        "AND o.admission_state IN ('ACCEPTED','DISPATCH_PENDING','DISPATCHED') "
        "AND NOT EXISTS (SELECT 1 FROM execution_receipts r WHERE r.server_id=o.server_id "
        "AND r.executor_id=o.executor_id AND r.operation_id=o.operation_id "
        "AND r.stage IN ('SUCCEEDED','FAILED','CANCELLED','UNCERTAIN')) ORDER BY o.created_at LIMIT 1",
        (op['server_id'], op['executor_id'], op['session_id'])).fetchone()
    return {'state': session['lifecycle_state'] if session else None,
            'busy': running is not None,
            'turn_started_at': running['created_at'] if running else None,
            'last_turn_end_at': turn['received_at'] if turn else None,
            'last_turn_state': turn['stage'] if turn else None,
            'last_error_code': turn['error_code'] if turn else None}


def previous_claim(conn, *, workspace_id: str, handoff_id: str, creator: str,
                   created_at: str) -> tuple[str, str] | None:
    """Return (claimant, last progress) of the last ended claim of an OPEN handoff (#98).

    The claim is no longer in the handoff row, so its last ``handoff.claimed``
    event names the claimant and the start. None when the event was pruned.
    """
    row = conn.execute(
        "SELECT json_extract(payload,'$.claimed_by') AS claimant,created_at FROM events "
        "WHERE workspace_id=? AND stream='handoff' AND type IN ('handoff.claimed','handoff.execution_requested') "
        "AND created_at>=? AND json_extract(payload,'$.handoff_id')=? ORDER BY event_id DESC LIMIT 1",
        (workspace_id, created_at, handoff_id)).fetchone()
    if row is None or not row['claimant']:
        return None
    return row['claimant'], (last_progress_at(conn, claimant=row['claimant'], creator=creator,
                                              since=row['created_at']) or row['created_at'])


def earliest_lease(conn) -> str | None:
    """Return the earliest claimed lease end, or None when no handoff is claimed.

    One probe of the partial index of migration 156.
    """
    row = conn.execute("SELECT MIN(lease_expires_at) FROM handoffs WHERE status='CLAIMED'").fetchone()
    return row[0] if row else None


def stranded_claims(conn, *, limit: int = 50) -> list[Any]:
    """Return claims that only a closed session could finish (#102).

    A claim made inside a managed session is bound to that session. Nexus
    writes ``lease_state='CLOSED'`` only with a proof that the process stopped,
    for a local session and for a Connector session. INDEXED BY keeps the read
    on the claimed handoffs.
    """
    return conn.execute(
        "SELECT h.handoff_id,h.workspace_id,h.claim_epoch,h.claimed_by,t.session_id "
        "FROM handoffs h INDEXED BY idx_handoffs_claimed_lease "
        "CROSS JOIN execution_tool_claims t ON t.handoff_id=h.handoff_id AND t.claim_epoch=h.claim_epoch "
        "CROSS JOIN execution_sessions s ON s.server_id=t.server_id AND s.executor_id=t.executor_id "
        "AND s.session_id=t.session_id "
        "WHERE h.status='CLAIMED' AND h.lease_expires_at>='' AND s.lease_state='CLOSED' "
        "AND s.lifecycle_state IN ('CLOSED','FAILED') "
        # A managed delivery with an unknown outcome needs a reconciliation.
        "AND NOT EXISTS (SELECT 1 FROM runtime_handoff_bindings b JOIN delivery_outbox o ON o.operation_id=b.operation_id "
        "WHERE b.handoff_id=h.handoff_id AND b.claim_epoch=h.claim_epoch AND o.reconciliation_id IS NULL) "
        "ORDER BY h.lease_expires_at,h.handoff_id LIMIT ?", (limit,)).fetchall()


def silence_marked(conn, handoff_id: str, claim_epoch: int) -> bool:
    return conn.execute('SELECT 1 FROM handoff_silence_notices WHERE handoff_id=? AND claim_epoch=?',
                        (handoff_id, claim_epoch)).fetchone() is not None


def contained(conn, *, claimant: str, handoff_id: str, since: str) -> bool:
    """Return True when a containment notice exists for this claim."""
    return conn.execute(
        "SELECT 1 FROM messages WHERE from_agent_id=? AND created_at>=? "
        "AND message_id LIKE 'msg\\_claimant\\_contained\\_%' ESCAPE '\\' AND subject=? LIMIT 1",
        (claimant, since, f'handoff {handoff_id} claimant session contained')).fetchone() is not None


def minutes(a: str, b: str) -> int:
    """Return whole minutes from ``a`` to ``b``; never negative."""
    return max(0, int((iso_to_epoch(b) - iso_to_epoch(a)) // 60))
