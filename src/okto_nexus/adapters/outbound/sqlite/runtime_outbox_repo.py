"""Transport intents refer to existing inbox deliveries, never independent work."""
import json
import os
import socket
import sqlite3

from ....errors import ErrorCode, OktoNexusError


# The proven end of its session releases an uncertain delivery. It keeps its
# unknown outcome and is never sent again, but it no longer holds the queue.
_NOT_RELEASED = ("NOT EXISTS (SELECT 1 FROM execution_delivery_releases released "
                 "WHERE released.domain_operation_id={}.operation_id) AND ")


def require_capture_available(uow):
    """Transactional health fence shared by independent canonical writers."""
    row = uow.connection.execute("SELECT capture_available FROM runtime_writer_contract WHERE singleton=1").fetchone()
    if not row or not row[0]:
        raise OktoNexusError(ErrorCode.CONFLICT,
            "Runtime capture is unavailable; new executions are paused.", {"reason": "runtime_capture_unavailable"})


class SqliteRuntimeOutboxRepo:
    def has_history(self, uow):
        return uow.connection.execute("SELECT 1 FROM harness_sessions UNION ALL SELECT 1 FROM delivery_outbox "
            "UNION ALL SELECT 1 FROM runtime_commands UNION ALL SELECT 1 FROM runtime_open_requests LIMIT 1").fetchone() is not None

    def live_sessions(self, uow, *, endpoint_id):
        return [dict(row, compatibility_report=json.loads(row["compatibility_report"])) for row in uow.connection.execute(
            "SELECT session_id,owner_epoch,compatibility_report FROM harness_sessions WHERE endpoint_id=? AND lifecycle_state='protocol_ready' "
            "AND owner_epoch=(SELECT epoch FROM runtime_dispatcher_owner WHERE owner_key='dispatcher') ORDER BY started_at,session_id",
            (endpoint_id,))]

    def enqueue(self, uow, *, envelope, context, endpoint, profile, session_id, now, authorization_revision):
        existing = uow.connection.execute("SELECT request_hash FROM delivery_outbox WHERE operation_id=?",
                                          (envelope.operation_id,)).fetchone()
        if existing:
            if existing[0] != envelope.request_hash():
                raise OktoNexusError(ErrorCode.CONFLICT, "Operation identity already binds different content.", {})
            return
        require_capture_available(uow)
        encoded = envelope.canonical_json()
        claimed = uow.connection.execute(
            "UPDATE message_deliveries SET consumer_kind='push',consumer_operation_id=? "
            "WHERE delivery_id=? AND status='unread' AND consumer_kind IS NULL",
            (envelope.operation_id, envelope.delivery_id))
        if claimed.rowcount != 1:
            raise OktoNexusError(ErrorCode.CONFLICT, "Logical delivery already has an executor.", {})
        try:
            uow.connection.execute(
                "INSERT INTO delivery_outbox(operation_id,delivery_id,message_id,workspace_id,actor_agent_id,credential_binding,"
                "recipient_agent_id,endpoint_id,endpoint_revision,profile_revision,runtime_session_id,envelope,request_hash,"
                "root_operation_id,created_at,updated_at,authorization_revision) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (envelope.operation_id, envelope.delivery_id, envelope.message_id, envelope.workspace_id,
                 context.actor_agent_id, context.credential_binding, envelope.recipient_agent_id, endpoint["endpoint_id"],
                 endpoint["revision"], profile["revision"] if profile else None, session_id, encoded,
                 envelope.request_hash(), envelope.root_operation_id, now, now, authorization_revision))
        except sqlite3.IntegrityError as exc:
            if str(exc) == "runtime_delivery_backpressure":
                raise OktoNexusError(ErrorCode.QUOTA_EXCEEDED,
                    "Runtime delivery backlog capacity exhausted; no new delivery was accepted.",
                    {"reason": "runtime_delivery_backpressure"}) from exc
            raise

    def agents_for_operations(self, uow, operation_ids):
        if not operation_ids:
            return ()
        placeholders = ",".join("?" for _ in operation_ids)
        rows = uow.connection.execute(
            "SELECT recipient_agent_id FROM delivery_outbox WHERE operation_id IN (" + placeholders + ") "
            "UNION SELECT e.agent_id FROM runtime_commands c JOIN agent_endpoints e USING(endpoint_id) "
            "WHERE c.operation_id IN (" + placeholders + ")", (*operation_ids, *operation_ids))
        return tuple(row[0] for row in rows)

    def pending(self, uow, *, limit=32, blocked_agents=(), now=None):
        # Recovery is temporary admission unavailability, not a failed attempt.
        # Filter before ranking/limit so one recovering subject cannot consume
        # another agent's dispatch capacity. Readiness and claim share the UoW.
        query = (
            "SELECT pending.*,ROW_NUMBER() OVER(PARTITION BY pending.recipient_agent_id "
            "ORDER BY pending.created_at,pending.operation_id) AS agent_rank "
            "FROM (SELECT *,COALESCE(json_extract(next_binding,'$.endpoint_id'),endpoint_id) AS dispatch_endpoint_id "
            "FROM delivery_outbox) pending WHERE (pending.status='PENDING' OR "
            "(pending.status='RETRY_WAIT' AND pending.next_attempt_at<=?)) AND pending.reconciliation_id IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM runtime_handoff_notifications notice WHERE notice.message_id=pending.message_id "
            "AND notice.runtime_route IN ('legacy_admitted','competitive')) "
            "AND NOT EXISTS (SELECT 1 FROM execution_bindings b "
            "JOIN execution_executors e USING(server_id,executor_id) "
            "JOIN execution_agent_recovery r USING(server_id,executor_id) "
            "JOIN agent_endpoints ep ON ep.endpoint_id=b.endpoint_id "
            "WHERE b.endpoint_id=pending.dispatch_endpoint_id AND r.agent_id=pending.recipient_agent_id "
            "AND ep.enabled=1 AND e.revoked_at IS NULL "
            "AND (r.state<>'READY' OR r.generation<>e.generation)) "
            "AND NOT EXISTS (SELECT 1 FROM execution_domain_deliveries m WHERE m.domain_operation_id=pending.operation_id) AND NOT EXISTS "
            "(SELECT 1 FROM delivery_outbox busy WHERE busy.endpoint_id=pending.dispatch_endpoint_id AND busy.reconciliation_id IS NULL AND busy.external_completed_at IS NULL AND "
            + _NOT_RELEASED.format("busy") +
            "(busy.status IN ('CLAIMED','SENDING','OUTCOME_UNKNOWN') OR "
            "(busy.status IN ('SENT_UNCONFIRMED','ACCEPTED') AND busy.terminal_event_id IS NULL AND busy.canonical_terminal_operation_id IS NULL))) "
            "AND NOT EXISTS (SELECT 1 FROM runtime_commands c WHERE c.endpoint_id=pending.dispatch_endpoint_id AND c.reconciliation_id IS NULL AND "
            "(c.status IN ('CLAIMED','SENDING','OUTCOME_UNKNOWN') OR "
            "(c.starts_turn=1 AND c.status IN ('SENT_UNCONFIRMED','ACCEPTED') AND c.terminal_event_id IS NULL) OR "
            "(c.status='PENDING' AND (c.verb<>'send_turn' OR (c.created_at,c.operation_id)<(pending.created_at,pending.operation_id))))) "
            "AND NOT EXISTS (SELECT 1 FROM delivery_outbox earlier WHERE COALESCE(json_extract(earlier.next_binding,'$.endpoint_id'),earlier.endpoint_id)=pending.dispatch_endpoint_id "
            "AND earlier.status IN ('PENDING','RETRY_WAIT') AND earlier.reconciliation_id IS NULL "
            "AND (earlier.created_at,earlier.operation_id)<(pending.created_at,pending.operation_id)) "
            "AND NOT EXISTS (SELECT 1 FROM delivery_outbox active WHERE active.recipient_agent_id=pending.recipient_agent_id "
            "AND active.reconciliation_id IS NULL AND active.external_completed_at IS NULL AND "
            + _NOT_RELEASED.format("active") +
            "active.status IN ('CLAIMED','SENDING','OUTCOME_UNKNOWN')) "
            "AND NOT EXISTS (SELECT 1 FROM runtime_commands active JOIN agent_endpoints endpoint USING(endpoint_id) "
            "WHERE endpoint.agent_id=pending.recipient_agent_id AND active.verb='send_turn' "
            "AND active.reconciliation_id IS NULL AND active.status IN ('CLAIMED','SENDING','OUTCOME_UNKNOWN'))")
        if blocked_agents:
            query += " AND pending.recipient_agent_id NOT IN (" + ",".join("?" for _ in blocked_agents) + ")"
        return [dict(row) for row in uow.connection.execute("WITH eligible AS (" + query + ") "
            "SELECT o.* FROM delivery_outbox o JOIN eligible e USING(operation_id) WHERE e.agent_rank=1 "
            "ORDER BY o.created_at,o.operation_id LIMIT ?", (now, *blocked_agents, limit))]

    def next_retry_deadline(self, uow, *, after):
        # An overdue but occupied lane waits for a completion wake or bounded
        # recovery scan. It must not create a zero-timeout coordinator loop.
        return uow.connection.execute("SELECT min(next_attempt_at) FROM delivery_outbox "
            "WHERE status='RETRY_WAIT' AND reconciliation_id IS NULL AND next_attempt_at>?", (after,)).fetchone()[0]

    def attempted_endpoints(self, uow, *, operation_id):
        return {row[0] for row in uow.connection.execute("SELECT DISTINCT endpoint_id FROM runtime_delivery_attempt_events "
            "WHERE operation_id=? AND state='SENDING'", (operation_id,))}

    def retry_not_sent(self, uow, *, operation_id, epoch, attempt_id, now, next_attempt_at, max_attempts=3, fallback=None):
        basis = "APPROVED_ENDPOINT_BEFORE_WRITE" if fallback else "LANE_BUSY_BEFORE_WRITE"
        return uow.connection.execute(
            "UPDATE delivery_outbox SET status=CASE WHEN attempt_count<? THEN 'RETRY_WAIT' ELSE 'REJECTED' END,"
            "next_attempt_at=CASE WHEN attempt_count<? THEN ? ELSE NULL END,retry_basis=?,next_binding=?,"
            "admission_binding=COALESCE(admission_binding,?),"
            "reason='native_write_not_started',ack_level='NONE',updated_at=? "
            "WHERE operation_id=? AND owner_epoch=? AND attempt_id=? AND status='SENDING' "
            "AND ack_level='NONE' AND terminal_event_id IS NULL AND native_thread_id IS NULL AND native_turn_id IS NULL "
            "AND reconciliation_id IS NULL",
            (max_attempts, max_attempts, next_attempt_at, basis,
             json.dumps(fallback, sort_keys=True) if fallback else None,
             json.dumps(fallback["admission"], sort_keys=True) if fallback else None,
             now, operation_id, epoch, attempt_id)).rowcount == 1

    def get(self, uow, operation_id):
        row = uow.connection.execute("SELECT * FROM delivery_outbox WHERE operation_id=?", (operation_id,)).fetchone()
        return dict(row) if row else None

    def acquire_owner(self, uow, *, owner_id, now, lease_expires_at, process_pid=None, process_host=None):
        contract = uow.connection.execute("SELECT required_contract FROM runtime_writer_contract WHERE singleton=1").fetchone()
        if not contract or contract[0] > 1:
            raise OktoNexusError(ErrorCode.CONFIG_ERROR,
                "runtime_writer_incompatible: this package cannot own the store's writer contract.", {})
        row = uow.connection.execute("SELECT * FROM runtime_dispatcher_owner WHERE owner_key='dispatcher'").fetchone()
        if row and row["owner_id"] != owner_id:
            from ..process_liveness import process_exited
            local_process = (process_host is not None and row['process_host'] == process_host
                             and row['process_pid'] is not None)
            # Sleep pauses every heartbeat. Never evict a live local writer
            # merely because its timer expired; a proved dead PID can be replaced.
            if ((local_process and process_exited(row['process_pid']) is not True)
                    or (not local_process and row['lease_expires_at'] > now)):
                return None
        epoch = row["epoch"] + 1 if row else 1
        uow.connection.execute("UPDATE runtime_writer_contract SET required_contract=1, "
            "admission_enabled=EXISTS(SELECT 1 FROM pragma_function_list "
            "WHERE name='nexus_runtime_admission_on' AND builtin=0 AND narg=0), owner_id=?,owner_epoch=? "
            "WHERE singleton=1", (owner_id, epoch))
        uow.connection.execute(
            "INSERT INTO runtime_dispatcher_owner(owner_key,epoch,owner_id,lease_expires_at,process_pid,process_host) VALUES('dispatcher',?,?,?,?,?) "
            "ON CONFLICT(owner_key) DO UPDATE SET epoch=excluded.epoch,owner_id=excluded.owner_id,lease_expires_at=excluded.lease_expires_at,"
            "recovery_store_id=NULL,recovery_watermark=NULL,process_pid=excluded.process_pid,process_host=excluded.process_host",
            (epoch, owner_id, lease_expires_at, process_pid, process_host))
        # A previous external call might still finish. Never retry SENDING.
        uow.connection.execute("UPDATE delivery_outbox SET status='OUTCOME_UNKNOWN',reason='owner_lost',updated_at=? "
            "WHERE status IN ('SENDING','SENT_UNCONFIRMED','ACCEPTED') AND terminal_event_id IS NULL "
            "AND canonical_terminal_operation_id IS NULL AND external_completed_at IS NULL", (now,))
        uow.connection.execute("UPDATE delivery_outbox SET status='PENDING',owner_epoch=NULL,attempt_id=NULL,updated_at=? WHERE status='CLAIMED'", (now,))
        uow.connection.execute("UPDATE runtime_commands SET status='OUTCOME_UNKNOWN',reason='owner_lost',updated_at=? "
            "WHERE status IN ('SENDING','SENT_UNCONFIRMED','ACCEPTED') AND terminal_event_id IS NULL", (now,))
        uow.connection.execute("UPDATE runtime_commands SET status='CANCELLED',reason='session_owner_lost_before_send',updated_at=? "
            "WHERE status IN ('PENDING','CLAIMED') AND expected_owner_epoch<>?", (now, epoch))
        return epoch

    def set_capture_available(self, uow, *, owner_id, epoch, available, now):
        if not self.owns(uow, owner_id=owner_id, epoch=epoch, now=now):
            return False
        return uow.connection.execute("UPDATE runtime_writer_contract SET capture_available=? "
            "WHERE singleton=1 AND owner_id=? AND owner_epoch=?", (int(available), owner_id, epoch)).rowcount == 1

    def set_recovery_boundary(self, uow, *, owner_id, epoch, store_id, watermark, now):
        return uow.connection.execute(
            "UPDATE runtime_dispatcher_owner SET recovery_store_id=?,recovery_watermark=? "
            "WHERE owner_key='dispatcher' AND owner_id=? AND epoch=? AND lease_expires_at>? "
            "AND recovery_watermark IS NULL", (store_id, watermark, owner_id, epoch, now)).rowcount == 1

    def finish_recovery(self, uow, *, epoch, now):
        # Captured acceptance alone is not a live connection or finished result.
        # Preserve its native identifiers for explicit reconciliation, not retry.
        uow.connection.execute("UPDATE delivery_outbox SET status='OUTCOME_UNKNOWN',reason='owner_lost',updated_at=? "
            "WHERE owner_epoch<>? AND terminal_event_id IS NULL AND canonical_terminal_operation_id IS NULL "
            "AND external_completed_at IS NULL AND status IN ('SENDING','SENT_UNCONFIRMED','ACCEPTED')",
            (now, epoch))
        uow.connection.execute("UPDATE runtime_commands SET status='OUTCOME_UNKNOWN',reason='owner_lost',updated_at=? "
            "WHERE owner_epoch<>? AND terminal_event_id IS NULL AND status IN ('SENDING','SENT_UNCONFIRMED','ACCEPTED')", (now, epoch))
        # Readiness is scoped to its process owner. Closing canonical presence
        # means loss of this connection only, never proof of native process exit.
        stale = "(owner_epoch IS NULL OR owner_epoch<>?) AND lifecycle_state IN ('protocol_ready','stop_requested','tracked','legacy_unlinked') AND status IN ('STARTING','RUNNING','INTERRUPTING','ERRORED')"
        uow.connection.execute("UPDATE agent_endpoints SET health='quarantined',health_reason='owner_lost',updated_at=? "
            "WHERE endpoint_id IN (SELECT endpoint_id FROM harness_sessions WHERE " + stale + ") "
            "OR endpoint_id IN (SELECT endpoint_id FROM runtime_open_requests WHERE status='RESERVED' "
            "AND (owner_epoch IS NULL OR owner_epoch<>?))", (now, epoch, epoch))
        uow.connection.execute("UPDATE sessions SET status='closed',closed_at=? WHERE status<>'closed' "
            "AND session_id IN (SELECT presence_session_id FROM harness_sessions WHERE " + stale + ")", (now, epoch))
        uow.connection.execute("UPDATE harness_sessions SET lifecycle_state='unknown',status='ERRORED',updated_at=? WHERE " + stale, (now, epoch))
        uow.connection.execute("UPDATE runtime_open_requests SET status='OUTCOME_UNKNOWN' WHERE status='RESERVED' "
            "AND (owner_epoch IS NULL OR owner_epoch<>?)", (epoch,))

    def heartbeat_owner(self, uow, *, owner_id, epoch, lease_expires_at, now):
        renewed = uow.connection.execute(
            "UPDATE runtime_dispatcher_owner SET lease_expires_at=? WHERE owner_key='dispatcher' AND owner_id=? AND epoch=? "
            "AND (lease_expires_at>? OR (process_pid=? AND process_host=?))",
            (lease_expires_at, owner_id, epoch, now, os.getpid(), socket.gethostname())).rowcount == 1
        if renewed:
            # Contact is host evidence, independent of agent messages and
            # inventory scans. A fenced writer cannot refresh a new owner's
            # status; both facts commit in the same owner transaction.
            uow.connection.execute(
                "UPDATE execution_executors SET last_seen_at=? WHERE kind='embedded' "
                "AND owner_instance_id=? AND revoked_at IS NULL "
                "AND control_state IN ('RECOVERING','CONTROL_READY')", (now, owner_id))
        return renewed

    def owns(self, uow, *, owner_id, epoch, now):
        return uow.connection.execute(
            "SELECT 1 FROM runtime_dispatcher_owner WHERE owner_key='dispatcher' AND owner_id=? AND epoch=? "
            "AND (lease_expires_at>? OR (process_pid=? AND process_host=?))",
            (owner_id, epoch, now, os.getpid(), socket.gethostname())).fetchone() is not None

    def release_owner(self, uow, *, owner_id, epoch, now):
        uow.connection.execute(
            "UPDATE runtime_dispatcher_owner SET lease_expires_at=?,process_pid=NULL,process_host=NULL "
            "WHERE owner_key='dispatcher' AND owner_id=? AND epoch=?",
            (now, owner_id, epoch))

    def claim(self, uow, *, operation_id, epoch, attempt_id, lease_expires_at, now):
        changed = uow.connection.execute(
            "UPDATE delivery_outbox SET status='CLAIMED',attempt_count=attempt_count+1,owner_epoch=?,attempt_id=?,lease_expires_at=?,updated_at=?,"
            "endpoint_id=COALESCE(json_extract(next_binding,'$.endpoint_id'),endpoint_id),"
            "endpoint_revision=COALESCE(json_extract(next_binding,'$.endpoint_revision'),endpoint_revision),"
            "profile_revision=CASE WHEN next_binding IS NULL THEN profile_revision ELSE json_extract(next_binding,'$.profile_revision') END,"
            "runtime_session_id=CASE WHEN next_binding IS NULL THEN runtime_session_id ELSE json_extract(next_binding,'$.runtime_session_id') END,"
            "next_attempt_at=NULL,retry_basis=NULL,reason=NULL,next_binding=NULL "
            "WHERE operation_id=? AND reconciliation_id IS NULL AND (status='PENDING' OR (status='RETRY_WAIT' AND next_attempt_at<=?))",
            (epoch, attempt_id, lease_expires_at, now, operation_id, now))
        return changed.rowcount == 1

    def postpone(self, uow, *, operation_id, until):
        uow.connection.execute("UPDATE delivery_outbox SET next_attempt_at=? WHERE operation_id=? AND status='RETRY_WAIT'",
                               (until, operation_id))

    def bind_runtime(self, uow, *, operation_id, session_id, epoch, attempt_id):
        return uow.connection.execute("UPDATE delivery_outbox SET runtime_session_id=? WHERE operation_id=? "
            "AND status='SENDING' AND owner_epoch=? AND attempt_id=?",
            (session_id, operation_id, epoch, attempt_id)).rowcount == 1

    def observe(self, uow, *, operation_id, epoch, attempt_id, expected, status, now, reason=None, ack_level="NONE"):
        changed = uow.connection.execute(
            "UPDATE delivery_outbox SET status=?,reason=?,ack_level=?,updated_at=? WHERE operation_id=? "
            "AND owner_epoch=? AND attempt_id=? AND status=?", (status, reason, ack_level, now, operation_id, epoch, attempt_id, expected))
        if changed.rowcount == 1 and expected == "CLAIMED" and status in {"REJECTED", "CANCELLED"}:
            uow.connection.execute("UPDATE message_deliveries SET consumer_kind=NULL,consumer_operation_id=NULL "
                                   "WHERE consumer_operation_id=? AND consumer_kind='push'", (operation_id,))
        return changed.rowcount == 1

    @staticmethod
    def decode(row):
        return json.loads(row["envelope"])
