"""Read why a runtime delivery failed and which agents cannot start (#100, #105)."""
from __future__ import annotations

import json
import re

from ....domain.chain_limits import CHAIN_LIMIT_REACHED
from ....domain.delivery_failures import BLOCKING_CODES, LAUNCH_CHANGED, LAUNCH_CHANGED_STAGE, describe_failure

# "Session <id>: CoreError: PROFILE_DRIFT at local_configuration"
_BLOCK_CODE = re.compile(r"^Session \S+: \w+: ([A-Za-z][A-Za-z0-9_.-]{0,79}) at (\S+)")

# The event table has no index and keeps every event, so read only its tail.
_RECENT_BLOCKS = ("code='RECOVERY_SESSION_BLOCKED' AND id>(SELECT COALESCE(max(id),0)-20000 FROM runtime_recovery_events)")

_ATTEMPTS = ("SELECT server_id,executor_id,operation_id FROM execution_domain_deliveries WHERE domain_operation_id=:op "
             "UNION SELECT server_id,executor_id,operation_id FROM execution_delivery_attempt_history WHERE domain_operation_id=:op "
             "UNION SELECT server_id,executor_id,operation_id FROM execution_unsent_delivery_history WHERE domain_operation_id=:op")


def _block_code(message: str) -> str | None:
    found = _BLOCK_CODE.match(message or "")
    if found is None:
        return None
    return LAUNCH_CHANGED if found.group(2) == LAUNCH_CHANGED_STAGE else found.group(1)


def _attempts(conn, operation_id):
    return conn.execute(
        "SELECT p.action,p.session_id,d.last_error,(SELECT r.error_code FROM execution_receipts r "
        "WHERE r.server_id=p.server_id AND r.executor_id=p.executor_id AND r.operation_id=p.operation_id "
        "ORDER BY r.receipt_revision DESC LIMIT 1) AS receipt_code,"
        "EXISTS (SELECT 1 FROM execution_receipts r WHERE r.server_id=p.server_id AND r.executor_id=p.executor_id "
        "AND r.operation_id=p.operation_id AND (r.possible_effect=1 OR r.stage IN ('SUBMITTED','RUNNING'))) AS effect "
        "FROM (" + _ATTEMPTS + ") a JOIN execution_operations p USING(server_id,executor_id,operation_id) "
        "LEFT JOIN execution_dispatch_outbox d USING(server_id,executor_id,operation_id) "
        "ORDER BY p.created_at DESC,p.operation_id LIMIT 8", {"op": operation_id}).fetchall()


def _failure_code(conn, row, attempts) -> str | None:
    """The most specific recorded cause: session block, receipt, dispatch, outbox."""
    for attempt in attempts:
        event = conn.execute(f"SELECT message FROM runtime_recovery_events WHERE {_RECENT_BLOCKS} "
            "AND agent_id=? AND instr(message,?)=1 ORDER BY id DESC LIMIT 1",
            (row["recipient_agent_id"], f"Session {attempt['session_id']}:")).fetchone()
        if event and _block_code(event["message"]):
            return _block_code(event["message"])
    for attempt in attempts:
        if attempt["receipt_code"]:
            return attempt["receipt_code"]
    if row["reason"] in ("authorization_changed", CHAIN_LIMIT_REACHED):
        return row["reason"]
    for attempt in attempts:
        try:
            error = json.loads(attempt["last_error"] or "null")
        except ValueError:
            continue
        if isinstance(error, dict) and isinstance(error.get("code"), str):
            return CHAIN_LIMIT_REACHED if error.get("cause") == CHAIN_LIMIT_REACHED else error["code"]
    return row["reason"]


def failure_of(conn, delivery_id: str) -> dict | None:
    """The failure of one inbox delivery, or None while it may still succeed."""
    row = conn.execute(
        "SELECT operation_id,recipient_agent_id,status,reason,attempt_id,owner_epoch FROM delivery_outbox "
        "WHERE delivery_id=? AND status IN ('REJECTED','FAILED_FINAL') AND reconciliation_id IS NULL",
        (delivery_id,)).fetchone()
    if row is None:
        return None
    attempts = _attempts(conn, row["operation_id"])
    may_have_run = any(a["action"] == "turn.submit" and a["effect"] for a in attempts)
    return {"operation_id": row["operation_id"], "state": row["status"], "attempt_id": row["attempt_id"],
            "owner_epoch": row["owner_epoch"], "may_have_run": may_have_run,
            **describe_failure(_failure_code(conn, row, attempts), row["recipient_agent_id"], may_have_run=may_have_run)}


def unreported_failures(conn, *, since: str, limit: int = 32):
    """Recent failed conversation deliveries. The caller skips those with a result."""
    return conn.execute(
        "SELECT o.operation_id,o.delivery_id,o.message_id,o.workspace_id,o.recipient_agent_id,o.endpoint_id,"
        "COALESCE(e.revision,0) AS endpoint_revision,substr(o.updated_at,1,10) AS day,m.from_agent_id,m.subject "
        "FROM delivery_outbox o JOIN messages m USING(message_id) LEFT JOIN agent_endpoints e USING(endpoint_id) "
        "WHERE o.status IN ('REJECTED','FAILED_FINAL') AND o.reconciliation_id IS NULL AND o.updated_at>=? "
        "AND NOT EXISTS (SELECT 1 FROM one_shot_calls c WHERE c.call_id=o.operation_id) "
        "AND NOT EXISTS (SELECT 1 FROM runtime_handoff_bindings b WHERE b.operation_id=o.operation_id) "
        "ORDER BY o.updated_at DESC,o.operation_id LIMIT ?", (since, limit)).fetchall()


def has_result(conn, operation_id: str) -> bool:
    """Whether the turn left an output, which the sender receives as a message."""
    return conn.execute("SELECT 1 FROM (" + _ATTEMPTS + ") a JOIN runtime_results r ON r.canonical_server_id=a.server_id "
        "AND r.canonical_executor_id=a.executor_id AND r.canonical_operation_id=a.operation_id LIMIT 1",
        {"op": operation_id}).fetchone() is not None


def blocked_agents(conn) -> dict[str, dict]:
    """Agents whose last start was refused and who neither ran nor were repaired since."""
    rows = conn.execute(
        "SELECT agent_id,executor_id,message,created_at FROM runtime_recovery_events WHERE id IN ("
        f"SELECT max(id) FROM runtime_recovery_events WHERE {_RECENT_BLOCKS} "
        "AND agent_id IS NOT NULL GROUP BY agent_id)").fetchall()
    found = {}
    for row in rows:
        code = _block_code(row["message"])
        if code not in BLOCKING_CODES:
            continue
        # CROSS JOIN pins the order: this agent's operations, then their receipts.
        if conn.execute(
                "SELECT 1 FROM execution_executors x CROSS JOIN execution_operations p ON p.server_id=x.server_id "
                "AND p.subject_agent_id=? CROSS JOIN execution_receipts r ON r.server_id=p.server_id "
                "AND r.executor_id=p.executor_id AND r.operation_id=p.operation_id WHERE x.executor_id=? "
                "AND p.created_at>? AND r.stage IN ('SUBMITTED','RUNNING','SUCCEEDED') LIMIT 1",
                (row["agent_id"], row["executor_id"], row["created_at"])).fetchone():
            continue
        # Finish stages a new approval for the binding that this session used.
        binding = conn.execute(
            "SELECT s.binding_id,l.created_at AS approved_at FROM execution_executors x "
            "JOIN execution_sessions s USING(server_id,executor_id) "
            "JOIN execution_bindings b USING(server_id,executor_id,binding_id) "
            "LEFT JOIN execution_local_realizations l ON l.server_id=b.server_id AND l.executor_id=b.executor_id "
            "AND l.realization_ref=b.realization_ref WHERE x.executor_id=? AND s.session_id=?",
            (row["executor_id"], row["message"].split(":", 1)[0].removeprefix("Session "))).fetchone()
        if binding and (binding["approved_at"] or "") > row["created_at"]:
            continue
        found[row["agent_id"]] = {"since": row["created_at"], "binding_id": binding and binding["binding_id"],
                                  **describe_failure(code, row["agent_id"])}
    return found
