"""Durable dispatch ownership; unsent recovery never replays a possible send."""

import json

from ....domain.chain_limits import CHAIN_LIMIT_REACHED, limit_of
from ....domain.session_interaction import InputDeliveryState
from ....errors import ErrorCode, OktoNexusError
from .session_interaction import record_input_delivery


_SAVED_OPENING = (
    "AND EXISTS (SELECT 1 FROM execution_sessions s "
    "WHERE s.server_id=execution_dispatch_outbox.server_id "
    "AND s.executor_id=execution_dispatch_outbox.executor_id "
    "AND s.open_operation_id=execution_dispatch_outbox.operation_id "
    "AND s.lifecycle_state='OPEN_PENDING' AND s.saved_resume_json IS NOT NULL)"
)


def _key(reservation):
    return (reservation.server_id, reservation.executor_id, reservation.operation_id,
            reservation.attempt_token, reservation.attempt_no,
            reservation.owner_connection_id, reservation.owner_connection_generation)


def _error(code, message, *, possible_effect, operation_id, **extra):
    return json.dumps(dict(code=code, stage='dispatch', message=message,
        possible_effect=possible_effect, retry_safe=False, operation_id=operation_id,
        action='Query this operation and reconcile its executor before requesting new work.', **extra), separators=(',', ':'))


def reject_unsent_dispatch(factory, *, reservation, error):
    """Resolve a definitive authorization failure without inventing a Core receipt."""
    with factory.unit_of_work() as uow:
        conn = uow.connection
        changed = conn.execute(
            "UPDATE execution_dispatch_outbox SET dispatch_state='RESOLVED_TERMINAL',"
            "reservation_class=NULL,reserved_bytes=0,reserved_at=NULL,last_error=? "
            "WHERE server_id=? AND executor_id=? AND operation_id=? AND attempt_token=? AND attempt_no=? "
            "AND reservation_owner IS ? AND reservation_generation IS ? AND dispatch_state='RESERVED' "
            "AND reservation_class=? AND reserved_bytes=?",
            # The code stays: one-shot calls end on it. The cause is for people.
            (_error(error.code, error.message, possible_effect=False, operation_id=reservation.operation_id,
                    **({'cause': CHAIN_LIMIT_REACHED} if limit_of(error) else {})),
             *_key(reservation), reservation.reservation_class, reservation.reserved_bytes)).rowcount
        if changed != 1:
            # Operator cancellation may atomically resolve this exact RESERVED
            # attempt while the pump waits for its send lock. Its pre-send CAS
            # then refuses as intended; that refusal must not close the healthy
            # executor connection. Other stale reservations still conflict.
            cancelled = conn.execute(
                "SELECT 1 FROM execution_dispatch_outbox WHERE server_id=? AND executor_id=? "
                "AND operation_id=? AND attempt_token=? AND attempt_no=? AND reservation_owner IS ? "
                "AND reservation_generation IS ? AND dispatch_state='RESOLVED_TERMINAL' "
                "AND json_extract(last_error,'$.code') IN ('OPERATOR_CANCELLED','COMPETITIVE_NOTICE_RETIRED','CAPACITY_NOT_CONSUMED','SUPERSEDED_BY_NEWER') "
                "AND json_extract(last_error,'$.possible_effect')=0", _key(reservation)).fetchone()
            if cancelled:
                return
            raise OktoNexusError(ErrorCode.CONFLICT, 'The unsent dispatch reservation changed.', {})
        conn.execute("UPDATE execution_operations SET admission_state='RESOLVED_TERMINAL' "
                     "WHERE server_id=? AND executor_id=? AND operation_id=?", _key(reservation)[:3])
        record_input_delivery(conn, operation_key=_key(reservation)[:3],
                              state=InputDeliveryState.REFUSED_BEFORE_SEND, require_unsent=True)
        conn.execute("UPDATE execution_sessions SET lifecycle_state='FAILED' WHERE server_id=? AND executor_id=? "
                     "AND open_operation_id=? AND lifecycle_state='OPEN_PENDING' AND lease_state='NONE'",
                     _key(reservation)[:3])
        from ....application.execution_initial_turns import settle_failed_initial_turns
        settle_failed_initial_turns(conn, server_id=reservation.server_id, executor_id=reservation.executor_id)
        conn.execute('INSERT OR IGNORE INTO execution_unsent_dispatch_proofs '
            'SELECT server_id,executor_id,operation_id,attempt_no,attempt_token,reservation_owner,reservation_generation,'
            "reservation_owner,reservation_generation,strftime('%Y-%m-%dT%H:%M:%fZ','now') "
            'FROM execution_dispatch_outbox WHERE server_id=? AND executor_id=? AND operation_id=? '
            'AND (EXISTS (SELECT 1 FROM execution_domain_deliveries d JOIN execution_capacity_admissions a '
            'ON a.domain_operation_id=d.domain_operation_id WHERE d.server_id=execution_dispatch_outbox.server_id '
            'AND d.executor_id=execution_dispatch_outbox.executor_id AND d.operation_id=execution_dispatch_outbox.operation_id '
            "AND a.state='CONSUMED') OR EXISTS (SELECT 1 FROM session_interaction_inputs i "
            'WHERE i.server_id=execution_dispatch_outbox.server_id AND i.executor_id=execution_dispatch_outbox.executor_id '
            'AND i.operation_id=execution_dispatch_outbox.operation_id '
            "AND i.capacity_state='CONSUMED' AND i.status='REFUSED_BEFORE_SEND' AND i.possible_effect=0))",
            _key(reservation)[:3])
        from .capacity_admissions import SqliteCapacityAdmissionRepository
        SqliteCapacityAdmissionRepository().queue_unsent_release(uow, server_id=reservation.server_id,
            executor_id=reservation.executor_id, operation_id=reservation.operation_id)


def _record_reservation_proofs(conn, connection_id, generation, eligible, scope):
    conn.execute(
        "INSERT INTO execution_unsent_dispatch_proofs SELECT server_id,executor_id,operation_id,attempt_no,"
        "attempt_token,reservation_owner,reservation_generation,?,?,strftime('%Y-%m-%dT%H:%M:%fZ','now') "
        "FROM execution_dispatch_outbox " + eligible + " AND attempt_token IS NOT NULL ON CONFLICT DO NOTHING",
        (connection_id, generation, *scope))


def record_saved_opening_reservation_release(conn, reservation):
    """Keep a saved opening's no-send proof before clearing its exact token."""
    if reservation.owner_connection_id is None or reservation.owner_connection_generation is None:
        return
    _record_reservation_proofs(conn, reservation.owner_connection_id, reservation.owner_connection_generation,
        "WHERE server_id=? AND executor_id=? AND operation_id=? AND attempt_token=? AND attempt_no=? "
        "AND reservation_owner=? AND reservation_generation=? AND dispatch_state='RESERVED' " + _SAVED_OPENING,
        _key(reservation))


def recover_fenced_reservations(factory, *, channel, saved_openings_only=False):
    """The current connection can recover RESERVED rows of fenced known owners.

    The old owner cannot commit SENDING after this CAS because dispatch checks
    both its exact token and current connection ownership. Legacy ownerless
    reservations and all SENDING rows remain fenced for reconciliation.
    """
    with factory.unit_of_work() as uow:
        conn = uow.connection
        owner = conn.execute(
            "SELECT 1 FROM execution_executors WHERE server_id=? AND executor_id=? "
            "AND owner_instance_id=? AND generation=? AND control_state IN ('RECOVERING','CONTROL_READY')",
            (channel.server_id, channel.executor_id, channel.connection_id, channel.connection_generation)).fetchone()
        if owner is None:
            raise OktoNexusError(ErrorCode.CONFLICT, 'The recovery connection is no longer the owner.', {})
        eligible = (
            "WHERE server_id=? AND executor_id=? AND dispatch_state='RESERVED' "
            "AND reservation_owner IS NOT NULL AND reservation_generation IS NOT NULL "
            "AND (reservation_owner<>? OR reservation_generation<>?)"
        )
        if saved_openings_only:
            eligible += " AND attempt_token IS NOT NULL " + _SAVED_OPENING
        scope = (channel.server_id, channel.executor_id, channel.connection_id, channel.connection_generation)
        _record_reservation_proofs(conn, channel.connection_id, channel.connection_generation, eligible, scope)
        return conn.execute(
            "UPDATE execution_dispatch_outbox SET dispatch_state='PENDING',attempt_token=NULL,"
            "reservation_class=NULL,reserved_bytes=0,reserved_at=NULL,reservation_owner=NULL,reservation_generation=NULL "
            + eligible, scope).rowcount


def release_dispatch_owner(factory, *, channel):
    """Release unsent capacity, but retain and expose uncertain sent operations."""
    with factory.unit_of_work() as uow:
        conn = uow.connection
        key = (channel.server_id, channel.executor_id, channel.connection_id, channel.connection_generation)
        owned = "WHERE server_id=? AND executor_id=? AND reservation_owner=? AND reservation_generation=? "
        _record_reservation_proofs(conn, channel.connection_id, channel.connection_generation,
            owned + "AND dispatch_state='RESERVED' " + _SAVED_OPENING, key)
        conn.execute(
            "UPDATE execution_dispatch_outbox SET dispatch_state='PENDING',attempt_token=NULL,"
            "reservation_class=NULL,reserved_bytes=0,reserved_at=NULL,reservation_owner=NULL,reservation_generation=NULL "
            + owned + "AND dispatch_state='RESERVED'", key)
        rows = conn.execute(
            "SELECT operation_id FROM execution_dispatch_outbox WHERE server_id=? AND executor_id=? "
            "AND reservation_owner=? AND reservation_generation=? AND dispatch_state='SENDING'", key).fetchall()
        for row in rows:
            operation_key = (*key[:2], row['operation_id'])
            conn.execute("UPDATE execution_dispatch_outbox SET dispatch_state='RECONCILING',last_error=? "
                         "WHERE server_id=? AND executor_id=? AND operation_id=?",
                         (_error('DISPATCH_CONNECTION_LOST', 'The dispatch connection closed before a durable receipt.',
                                 possible_effect=True, operation_id=row['operation_id']), *operation_key))
            conn.execute("UPDATE execution_operations SET admission_state='RECONCILING' "
                         "WHERE server_id=? AND executor_id=? AND operation_id=?", operation_key)
            record_input_delivery(conn, operation_key=operation_key, state=InputDeliveryState.DELIVERY_UNKNOWN)
