"""A message that waits in a dying session reaches the next session (#87)."""
# Imported fixtures are discovered by pytest from this module.
# ruff: noqa: F401, F811
import pytest
from nexus_connector_core import CoreError

from test_agent_recovery_isolation import eventually
from test_embedded_dispatch import connect_local, local_setup, qualified_contract, wait_receipt
from test_harness_canonical import qualified_bridge
from test_sender_sessions import Peers, complete, configure, sender, turn_for


def delivery(setup, message_id):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return dict(uow.connection.execute(
            'SELECT * FROM delivery_outbox WHERE message_id=?', (message_id,)).fetchone())


def attempts(setup, domain_operation_id):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return [dict(row) for row in uow.connection.execute(
            'SELECT h.*,d.attempt_no,json_extract(d.last_error,\'$.code\') AS code '
            'FROM execution_unsent_delivery_history h JOIN execution_dispatch_outbox d '
            'USING(server_id,executor_id,operation_id) WHERE h.domain_operation_id=?', (domain_operation_id,))]


@pytest.fixture
def agent(local_setup, monkeypatch):
    setup, binding, _ = connect_local(local_setup)
    peers = Peers()
    setup[1].state.embedded_dispatch_owner.native_factory = peers
    configure(setup, binding, 'shared')
    return setup, peers, sender(setup, monkeypatch)


def test_message_queued_in_a_contained_session_moves_to_a_new_session(agent):
    setup, peers, send = agent
    owner, client = setup[1].state.embedded_dispatch_owner, setup[2]
    first = turn_for(setup, send('operator'))
    wait_receipt(setup, first)
    queued_message = send('operator', 'Sent while the process is dying')
    queued = turn_for(setup, queued_message)
    assert queued['session_id'] == first['session_id']
    waiting = delivery(setup, queued_message)
    assert waiting['ack_level'] == 'NONE'

    async def contain():
        owner.agents.recover_session(first['session_id'], error=CoreError('EVENT_STREAM_UNAVAILABLE', 'fixture'))
    client.portal.call(contain)
    eventually(lambda: turn_for(setup, queued_message)['session_id'] != first['session_id'], seconds=20)

    moved = turn_for(setup, queued_message)
    wait_receipt(setup, moved)
    # The queued attempt never crossed the dispatch boundary. The new attempt
    # has its own operation, and the interrupted turn is not repeated.
    assert [(row['operation_id'], row['attempt_no'], row['code']) for row in attempts(setup, waiting['operation_id'])] == [
        (queued['operation_id'], 0, 'SESSION_CLOSED')]
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        conn = uow.connection
        assert conn.execute("SELECT COUNT(*) FROM execution_operations WHERE action='turn.submit'").fetchone()[0] == 3
        interrupted = conn.execute('SELECT status,reason,attempt_count FROM delivery_outbox WHERE operation_id=('
            'SELECT domain_operation_id FROM execution_delivery_releases WHERE operation_id=?)',
            (first['operation_id'],)).fetchone()
        assert tuple(interrupted) == ('OUTCOME_UNKNOWN', 'session_released_without_result', 1)
        assert not conn.execute("SELECT 1 FROM messages WHERE message_id LIKE 'msg_delivery_failed_%'").fetchone()
        assert not conn.execute('PRAGMA foreign_key_check').fetchall()
    complete(setup, peers, moved, 'Recovered response')


@pytest.mark.parametrize('guard,status', [
    ('unsent', 'RETRY_WAIT'), ('acknowledged', 'OUTCOME_UNKNOWN'), ('sending', 'OUTCOME_UNKNOWN')])
def test_uncertain_opening_does_not_lose_its_unsent_message(agent, guard, status):
    """The process started and ended by itself before the message was written.

    The receipt of the opening leaves the delivery in OUTCOME_UNKNOWN. The
    message has its own proof: it never left the queue.
    """
    from okto_nexus.application.execution_initial_turns import settle_unsent_closed_session_operations
    setup, _, send = agent
    wait_receipt(setup, turn_for(setup, send('operator')))
    message = send('operator', 'Second')
    turn = turn_for(setup, message)

    class Rollback(Exception):
        pass
    with pytest.raises(Rollback):
        with setup[0].connection_factory.unit_of_work() as uow:
            conn = uow.connection
            key = conn.execute('SELECT server_id,executor_id FROM execution_sessions').fetchone()
            conn.execute("UPDATE execution_sessions SET lifecycle_state='CLOSED',lease_state='CLOSED'")
            conn.execute("UPDATE delivery_outbox SET status='OUTCOME_UNKNOWN',ack_level=? WHERE message_id=?",
                         ('TRANSPORT_WRITE' if guard == 'acknowledged' else 'NONE', message))
            if guard == 'sending':
                conn.execute("UPDATE execution_dispatch_outbox SET dispatch_state='SENDING' WHERE operation_id=?",
                             (turn['operation_id'],))
            settle_unsent_closed_session_operations(conn, server_id=key[0], executor_id=key[1],
                                                    released_session_id=turn['session_id'])
            row = conn.execute('SELECT status,reason FROM delivery_outbox WHERE message_id=?', (message,)).fetchone()
            assert row['status'] == status
            assert (row['reason'] == 'host_dispatch_not_started') is (status == 'RETRY_WAIT')
            raise Rollback()


def test_released_unknown_delivery_does_not_hold_the_retry_queue(agent):
    """Only the proven release of its session frees the queue."""
    setup, _, send = agent
    owner = setup[1].state.embedded_dispatch_owner
    first_message = send('operator')
    first = turn_for(setup, first_message)
    wait_receipt(setup, first)
    waiting = send('operator', 'Second')
    from okto_nexus.adapters.outbound.sqlite.runtime_outbox_repo import SqliteRuntimeOutboxRepo

    class Rollback(Exception):
        pass
    with pytest.raises(Rollback):
        with setup[0].connection_factory.unit_of_work() as uow:
            conn, now = uow.connection, setup[0].clock.now_iso()
            row = conn.execute('SELECT * FROM delivery_outbox WHERE message_id=?', (waiting,)).fetchone()
            conn.execute('DELETE FROM execution_domain_deliveries WHERE domain_operation_id=?', (row['operation_id'],))
            conn.execute("UPDATE delivery_outbox SET status='RETRY_WAIT',next_attempt_at=? WHERE operation_id=?",
                         (now, row['operation_id']))
            conn.execute("UPDATE delivery_outbox SET status='OUTCOME_UNKNOWN' WHERE message_id=?", (first_message,))
            pending = lambda: [item['message_id'] for item in SqliteRuntimeOutboxRepo().pending(uow, now=now)]
            assert pending() == []
            conn.execute("INSERT INTO execution_delivery_releases SELECT m.domain_operation_id,m.server_id,m.executor_id,"
                "m.operation_id,?,'{}',? FROM execution_domain_deliveries m JOIN delivery_outbox d "
                'ON d.operation_id=m.domain_operation_id WHERE d.message_id=? AND m.operation_id=?',
                (first['session_id'], now, first_message, first['operation_id']))
            assert pending() == [waiting]
            raise Rollback()
    assert owner.failure is None
