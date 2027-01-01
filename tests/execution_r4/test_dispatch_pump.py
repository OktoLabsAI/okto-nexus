"""Owned sender faults with actual admission, SQLite CAS, and retained barriers."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator
import pytest

from okto_nexus.adapters.outbound.sqlite.execution_dispatch_ownership import recover_fenced_reservations
from okto_nexus.adapters.outbound.sqlite.execution_receipts import read_execution_operation_history
from okto_nexus.adapters.outbound.sqlite.execution_tickets import verify_execution_ticket
from okto_nexus.application import execution_dispatch_pump as pumps
from okto_nexus.application.execution_dispatch import begin_execution_send, reserve_execution_dispatch, release_unsent_dispatch
from okto_nexus.application.execution_leases import ExecutionChannel
from okto_nexus.application.execution_reconciliation import pending_unstarted_session
from okto_nexus.errors import OktoNexusError

from test_ns09 import setup_authority, negotiate, admit


@pytest.fixture
def owner(tmp_path, monkeypatch):
    state = setup_authority(tmp_path, monkeypatch)
    deps, app, access, operator, grant, candidate, info, revisions, link, lane, server, executor = state
    with TestClient(app, base_url='https://127.0.0.1:8202') as client:
        with client.websocket_connect(f'wss://127.0.0.1:8202/v1/runtime/executors/{executor}/link',
                headers={'Authorization': f'Bearer {link}'}, subprotocols=['nxl.v1']) as ws:
            channel = negotiate(ws, info, revisions, lane, server, executor)
            resolution = admit(deps, app)
            yield deps, app, access, operator, grant, channel, resolution, link


def test_waiting_work_stays_behind_the_reply_to_the_attachment(tmp_path, monkeypatch):
    import anyio
    from okto_nexus.adapters.inbound.http import executor_link
    deps, app, _, _, _, _, info, revisions, link, lane, server, executor = setup_authority(tmp_path, monkeypatch)
    monkeypatch.setattr(executor_link, 'ExecutionDispatchPump', pumps.ExecutionDispatchPump)
    run_sync = anyio.to_thread.run_sync
    async def slow_reply(function, *args, **options):
        result = await run_sync(function, *args, **options)
        if getattr(function, '__name__', None) == '_admit_attach':
            await run_sync(admit, deps, app)
            await asyncio.sleep(.5)
        return result
    monkeypatch.setattr(anyio.to_thread, 'run_sync', slow_reply)
    with TestClient(app, base_url='https://127.0.0.1:8202') as client:
        with client.websocket_connect(f'wss://127.0.0.1:8202/v1/runtime/executors/{executor}/link',
                headers={'Authorization': f'Bearer {link}'}, subprotocols=['nxl.v1']) as ws:
            negotiate(ws, info, revisions, lane, server, executor)
            assert ws.receive_json()['type'] == 'operation.submit'


def view(state):
    deps, _, _, _, _, channel, resolution, _ = state
    return read_execution_operation_history(deps.connection_factory,
        server_id=channel.server_id, executor_id=channel.executor_id,
        operation_id=resolution['operation_id'], subject_agent_id='subject').public_view()


def make_pump(state, send, lock, closed, **options):
    deps, app, access, _, _, channel, _, link = state
    def verify():
        return verify_execution_ticket(deps.connection_factory, ticket=link,
            server_id=channel.server_id, executor_id=channel.executor_id, scope='link:connect')
    async def close():
        closed.set()
    return pumps.ExecutionDispatchPump(factory=deps.connection_factory, channel=channel,
        access=access, fresh_publications=app.state.inventory_fresh_publications,
        send=send, send_lock=lock, verify_link=verify, close_link=close, poll_interval=0.01, **options)


@pytest.mark.parametrize('boundary', ['reserve_execution_dispatch', 'begin_execution_send'])
def test_transient_writer_contention_retries_without_closing_executor(owner, monkeypatch, boundary):
    original = getattr(pumps, boundary)
    failures = 0
    def contended(**kwargs):
        nonlocal failures
        if failures < 2:
            failures += 1
            raise OktoNexusError('DB_ERROR', 'writer admission timeout', {}, retryable=True)
        return original(**kwargs)
    monkeypatch.setattr(pumps, boundary, contended)
    async def run():
        closed, delivered = asyncio.Event(), asyncio.Event()
        sent = []
        async def send(frame):
            sent.append(frame)
            delivered.set()
        pump = make_pump(owner, send, asyncio.Lock(), closed)
        pump.start()
        try:
            await asyncio.wait_for(delivered.wait(), 5)
            assert failures == 2
            assert len(sent) == 1
            assert not closed.is_set() and pump.error is None
            assert (await wait_for_state(owner, 'SENDING'))['attempt_no'] == 1
        finally:
            await pump.stop()
    asyncio.run(run())


def test_pending_dispatch_waits_for_matching_inventory_receipt(owner, monkeypatch):
    deps, app, _, _, _, channel, _, _ = owner
    key = (channel.server_id, channel.executor_id)
    original_begin = pumps.begin_execution_send
    original_release = pumps.release_unsent_dispatch
    released = threading.Event()
    stale = True

    def begin_with_publication_gap(**kwargs):
        if stale:
            receipt = app.state.inventory_fresh_publications[key]
            app.state.inventory_fresh_publications[key] = (receipt[0] - 1, *receipt[1:])
        return original_begin(**kwargs)

    def release_pending(**kwargs):
        original_release(**kwargs)
        released.set()

    monkeypatch.setattr(pumps, 'begin_execution_send', begin_with_publication_gap)
    monkeypatch.setattr(pumps, 'release_unsent_dispatch', release_pending)

    async def run():
        nonlocal stale
        closed, delivered = asyncio.Event(), asyncio.Event()
        sent = []
        async def send(frame):
            sent.append(frame)
            delivered.set()
        pump = make_pump(owner, send, asyncio.Lock(), closed)
        pump.start()
        try:
            assert await asyncio.to_thread(released.wait, 3)
            assert not sent and view(owner)['admission_state'] != 'RESOLVED_TERMINAL'
            stale = False
            with deps.connection_factory.unit_of_work(write=False) as uow:
                current = uow.connection.execute(
                    'SELECT publication_sequence FROM execution_inventory_current '
                    'WHERE server_id=? AND executor_id=?', key).fetchone()
            receipt = app.state.inventory_fresh_publications[key]
            app.state.inventory_fresh_publications[key] = (current[0], *receipt[1:])
            await asyncio.wait_for(delivered.wait(), 3)
            assert len(sent) == 1 and not closed.is_set() and pump.error is None
        finally:
            await pump.stop()
    asyncio.run(run())


def test_harness_that_is_not_observed_does_not_stop_the_work_of_another(owner, monkeypatch):
    deps, app, _, _, _, channel, waiting, _ = owner
    key = (channel.server_id, channel.executor_id)
    with deps.connection_factory.unit_of_work() as uow:
        def again(table, **changes):
            names = [row[1] for row in uow.connection.execute(f'PRAGMA table_info({table})')]
            uow.connection.execute(f'INSERT INTO {table} SELECT ' + ','.join(
                f"'{changes[name]}'" if name in changes else name for name in names) + f' FROM {table}')
        again('agent_endpoints', endpoint_id='other')
        again('execution_bindings', binding_id='other', endpoint_id='other')
        again('execution_control_lanes', binding_id='other')
        again('execution_operations', operation_id='other', binding_id='other', session_id='other',
              client_intent_id='other', created_at='2999')
        again('execution_dispatch_outbox', operation_id='other')
    observed, tried = False, []

    def begin(*, reservation, **kwargs):
        tried.append(reservation.operation_id)
        if reservation.operation_id != 'other' and not observed:
            raise OktoNexusError('CONFLICT', 'The dispatch inventory is no longer fresh.', {'transient': 'inventory_not_fresh'})
        return SimpleNamespace(frame=reservation.operation_id)
    monkeypatch.setattr(pumps, 'begin_execution_send', begin)

    async def run():
        nonlocal observed
        closed, sent = asyncio.Event(), asyncio.Queue()
        pump = make_pump(owner, sent.put, asyncio.Lock(), closed)
        pump.start()
        try:
            assert await asyncio.wait_for(sent.get(), 3) == 'other'
            assert tried == [waiting['operation_id'], 'other']
            observed = True
            app.state.inventory_fresh_publications[key] = (1, time.monotonic(), 0)
            assert await asyncio.wait_for(sent.get(), 3) == waiting['operation_id']
            assert not closed.is_set() and pump.error is None
        finally:
            await pump.stop()
    asyncio.run(run())


def test_confirmed_incompatible_inventory_still_rejects_unsent_dispatch(owner):
    deps, app, access, _, _, channel, _, _ = owner
    reservation = reserve_execution_dispatch(deps.connection_factory,
        server_id=channel.server_id, executor_id=channel.executor_id,
        remote_ready=True, channel=channel)
    previous_revision = 'sha256:' + '0' * 64
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute('UPDATE execution_bindings SET inventory_revision=?',
                               (previous_revision,))
        uow.connection.execute(
            'INSERT INTO execution_inventory_revalidation '
            '(server_id,executor_id,approved_revision,candidate_ref,current_revision,'
            'compatible,reason,checked_at) '
            'SELECT b.server_id,b.executor_id,b.inventory_revision,b.candidate_ref,'
            "c.inventory_revision,0,'installation_changed','fixture' "
            'FROM execution_bindings b JOIN execution_inventory_current c '
            'ON c.server_id=b.server_id AND c.executor_id=b.executor_id',
        )
        current = uow.connection.execute(
            'SELECT publication_sequence FROM execution_inventory_current '
            'WHERE server_id=? AND executor_id=?',
            (channel.server_id, channel.executor_id)).fetchone()
    app.state.inventory_fresh_publications[(channel.server_id, channel.executor_id)] = (
        current[0], time.monotonic(), 0)
    with pytest.raises(OktoNexusError, match='inventory is no longer fresh') as denied:
        begin_execution_send(deps.connection_factory, reservation=reservation,
            remote_ready=True, fresh_publications=app.state.inventory_fresh_publications,
            access=access, channel=channel)
    assert not (denied.value.details or {}).get('transient')
    release_unsent_dispatch(deps.connection_factory, reservation=reservation)


def test_send_claim_holds_human_authority_fence_only_for_linked_work(monkeypatch):
    from contextlib import contextmanager
    from dataclasses import replace

    from okto_nexus.application.execution_dispatch import DispatchReservation

    held = False

    @contextmanager
    def fence():
        nonlocal held
        held = True
        try:
            yield lambda reference: reference == 'fixture-author'
        finally:
            held = False

    def begin(**options):
        reservation = options['reservation']
        assert held is (reservation.session_input or reservation.session_control)
        if held:
            assert options['resolve_session_input_human']('fixture-author')
            assert options['session_input_capability_revision'](None, None) == 'fixture-capability'
            assert options['session_interrupt_capability_revision'](None, None) == 'fixture-interrupt'
        else:
            assert 'resolve_session_input_human' not in options
        return 'prepared-frame'

    monkeypatch.setattr(pumps, 'begin_execution_send', begin)
    pump = pumps.ExecutionDispatchPump(factory=None, channel=None, access=None, fresh_publications={},
        send=None, send_lock=None, verify_link=None, close_link=None, session_input_authority_fence=fence,
        session_input_capability_revision=lambda uow, scope: 'fixture-capability',
        session_interrupt_capability_revision=lambda uow, scope: 'fixture-interrupt')
    plain = DispatchReservation('server', 'executor', 'operation', 'attempt', 1, 'regular', 100)
    assert pump._begin_send(reservation=plain) == 'prepared-frame'
    assert pump._begin_send(reservation=replace(plain, session_input=True)) == 'prepared-frame'
    assert pump._begin_send(reservation=replace(plain, session_control=True)) == 'prepared-frame'
    assert not held


async def wait_for_state(state, expected):
    async def wait():
        while True:
            with state[0].connection_factory.unit_of_work(write=False) as uow:
                row = uow.connection.execute('SELECT * FROM execution_dispatch_outbox').fetchone()
                if row['dispatch_state'] == expected:
                    return dict(row)
            await asyncio.sleep(0.01)
    return await asyncio.wait_for(wait(), 3)


def test_dispatch_revalidates_after_writer_wait_and_exposes_terminal_rejection(owner):
    async def run():
        deps, app, access, operator, grant, channel, resolution, _ = owner
        lock, closed, sent = asyncio.Lock(), asyncio.Event(), []
        notified = asyncio.Event()
        def wake_deliveries():
            assert view(owner)['admission_state'] == 'RESOLVED_TERMINAL'
            notified.set()
        async def send(frame):
            sent.append(frame)
        await lock.acquire()
        pump = make_pump(owner, send, lock, closed, wake_deliveries=wake_deliveries)
        pump.start()
        try:
            row = await wait_for_state(owner, 'RESERVED')
            assert row['reserved_bytes'] > 0 and row['reservation_owner'] == channel.connection_id
            access.revoke(operator, grant_id=grant['grant_id'])
            assert not sent and not pump.task.done()  # The lock barrier is still retained.
            lock.release()
            rejected = await wait_for_state(owner, 'RESOLVED_TERMINAL')
            await asyncio.wait_for(notified.wait(), 3)
            assert rejected['reserved_bytes'] == 0 and rejected['reservation_class'] is None
            observed = view(owner)
            assert observed['admission_state'] == 'RESOLVED_TERMINAL'
            assert observed['executor_stage'] is None and observed['receipt_revision'] == 0
            assert not observed['possible_effect'] and not observed['retry_safe']
            assert observed['error']['code'] == 'PERMISSION_DENIED'
            schema = json.loads((Path(__file__).resolve().parents[2] / 'plans/contratos/http-target.schema.json').read_text())
            Draft202012Validator({'$defs': schema['$defs'], **schema['$defs']['OperationView']}).validate(observed)
            with deps.connection_factory.unit_of_work(write=False) as uow:
                assert uow.connection.execute('SELECT lifecycle_state FROM execution_sessions').fetchone()[0] == 'FAILED'
                assert uow.connection.execute('SELECT COUNT(*) FROM execution_receipts').fetchone()[0] == 0
            assert not sent and not closed.is_set()
        finally:
            if lock.locked():
                lock.release()
            await pump.stop()
    asyncio.run(run())


def test_dispatch_send_loss_is_unknown_and_never_requeued(owner):
    async def run():
        deps, app, access, _, _, channel, resolution, _ = owner
        sent, closed = [], asyncio.Event()
        async def send(frame):
            sent.append(frame)
            # Emulates a transport error after bytes may have reached the peer.
            raise OSError('Injected socket failure after possible delivery')
        pump = make_pump(owner, send, asyncio.Lock(), closed)
        pump.start()
        await asyncio.wait_for(asyncio.shield(pump.task), 3)
        assert closed.is_set() and isinstance(pump.error, OSError)
        assert len(sent) == 1 and sent[0]['operation_id'] == resolution['operation_id']
        row = await wait_for_state(owner, 'RECONCILING')
        assert row['reserved_bytes'] > 0 and row['attempt_no'] == 1
        observed = view(owner)
        assert observed['admission_state'] == 'RECONCILING'
        assert observed['possible_effect'] and not observed['retry_safe']
        assert observed['executor_stage'] is None and observed['receipt_revision'] == 0
        assert observed['error']['code'] == 'DISPATCH_CONNECTION_LOST'
        assert reserve_execution_dispatch(deps.connection_factory, server_id=channel.server_id,
            executor_id=channel.executor_id, remote_ready=True, channel=channel) is None
        with pytest.raises(OktoNexusError, match='no longer unsent'):
            from okto_nexus.application.execution_dispatch import DispatchReservation
            release_unsent_dispatch(deps.connection_factory, reservation=DispatchReservation(
                channel.server_id, channel.executor_id, row['operation_id'], row['attempt_token'],
                row['attempt_no'], row['reservation_class'], row['reserved_bytes'],
                row['reservation_owner'], row['reservation_generation']))
    asyncio.run(run())


def test_cancelled_stop_waiter_keeps_database_producer_owned(owner, monkeypatch):
    async def run():
        entered, release = threading.Event(), threading.Event()
        original = pumps.reserve_execution_dispatch
        def delayed(**kwargs):
            reservation = original(**kwargs)
            entered.set()
            assert release.wait(5)
            return reservation
        monkeypatch.setattr(pumps, 'reserve_execution_dispatch', delayed)
        sent, closed = [], asyncio.Event()
        async def send(frame):
            sent.append(frame)
        pump = make_pump(owner, send, asyncio.Lock(), closed)
        pump.start()
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            row = await wait_for_state(owner, 'RESERVED')
            assert row['reservation_owner'] == owner[5].connection_id
            waiter = asyncio.create_task(pump.stop())
            await asyncio.sleep(0)
            waiter.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiter
            assert not pump.task.done() and not release.is_set() and not sent
        finally:
            release.set()
            await asyncio.wait_for(pump.stop(), 3)
        row = await wait_for_state(owner, 'PENDING')
        assert row['reserved_bytes'] == 0 and row['attempt_token'] is None
        assert row['reservation_owner'] is None and not sent
        assert not view(owner)['possible_effect']
    asyncio.run(run())


def test_old_connection_cannot_send_after_owned_reservation_recovery(owner):
    deps, app, access, _, _, channel, _, _ = owner
    factory = deps.connection_factory
    reservation = reserve_execution_dispatch(factory, server_id=channel.server_id,
        executor_id=channel.executor_id, remote_ready=True, channel=channel)
    replacement = ExecutionChannel(channel.server_id, channel.executor_id, 'replacement', channel.connection_generation + 1)
    with factory.unit_of_work() as uow:
        uow.connection.execute('UPDATE execution_executors SET owner_instance_id=?,generation=? WHERE executor_id=?',
            (replacement.connection_id, replacement.connection_generation, channel.executor_id))
    with pytest.raises(OktoNexusError, match='owner changed'):
        begin_execution_send(factory, reservation=reservation, remote_ready=True,
            access=access, fresh_publications=app.state.inventory_fresh_publications, channel=channel)
    with pytest.raises(OktoNexusError, match='no longer the owner'):
        recover_fenced_reservations(factory, channel=channel)
    assert recover_fenced_reservations(factory, channel=replacement) == 1
    assert recover_fenced_reservations(factory, channel=replacement) == 0
    new = reserve_execution_dispatch(factory, server_id=channel.server_id,
        executor_id=channel.executor_id, remote_ready=True, channel=replacement)
    assert new.attempt_token != reservation.attempt_token and new.attempt_no == 2
    with pytest.raises(OktoNexusError, match='reservation changed'):
        begin_execution_send(factory, reservation=reservation, remote_ready=True,
            access=access, fresh_publications=app.state.inventory_fresh_publications, channel=channel)
    with pytest.raises(OktoNexusError):
        release_unsent_dispatch(factory, reservation=reservation)
    with factory.unit_of_work(write=False) as uow:
        row = uow.connection.execute('SELECT reservation_owner,attempt_token,reserved_bytes FROM execution_dispatch_outbox').fetchone()
        assert tuple(row) == (replacement.connection_id, new.attempt_token, new.reserved_bytes)
    release_unsent_dispatch(factory, reservation=new)


@pytest.mark.parametrize('boundary', ['reserved', 'sending', 'ordinary_open'])
def test_reconcile_saved_open_requires_proof_for_every_attempt(owner, boundary):
    deps, app, access, _, _, channel, resolution, _ = owner
    factory = deps.connection_factory
    scope = channel.server_id, channel.executor_id
    session_id = resolution['session_id']

    def reserve():
        return reserve_execution_dispatch(factory, server_id=scope[0], executor_id=scope[1],
                                          remote_ready=True, channel=channel)

    first = reserve()
    if boundary == 'sending':
        begin_execution_send(factory, reservation=first, remote_ready=True, access=access,
            fresh_publications=app.state.inventory_fresh_publications, channel=channel)
    if boundary != 'ordinary_open':
        # Seed lineage before exercising reservation recovery. The dashboard
        # tests separately verify admission with an actual saved source.
        lineage = {'source_session_id': 'source', 'source_session_generation': 1,
                   'source_close_operation_id': 'closed', 'source_release_digest': 'sha256:' + '0' * 64}
        with factory.unit_of_work() as uow:
            uow.connection.execute('UPDATE execution_sessions SET saved_resume_json=? '
                'WHERE server_id=? AND executor_id=? AND session_id=?', (json.dumps(lineage), *scope, session_id))
    if boundary == 'reserved':
        release_unsent_dispatch(factory, reservation=first)
        assert reserve().attempt_no == 2

    replacement = replace(channel, connection_id='replacement', connection_generation=channel.connection_generation + 1)
    with factory.unit_of_work() as uow:
        uow.connection.execute('UPDATE execution_executors SET owner_instance_id=?,generation=? '
            'WHERE server_id=? AND executor_id=?', (replacement.connection_id, replacement.connection_generation, *scope))
    assert recover_fenced_reservations(factory, channel=replacement, saved_openings_only=True) == (boundary == 'reserved')
    with factory.unit_of_work() as uow:
        conn = uow.connection
        assert pending_unstarted_session(conn, *scope, session_id) == (boundary == 'reserved')
        proofs = conn.execute('SELECT attempt_no,fenced_by_generation FROM execution_unsent_dispatch_proofs '
            'WHERE server_id=? AND executor_id=? AND operation_id=? ORDER BY attempt_no',
            (*scope, resolution['operation_id'])).fetchall()
        if boundary == 'reserved':
            assert [tuple(proof) for proof in proofs] == [(1, channel.connection_generation),
                                                        (2, replacement.connection_generation)]
            conn.execute('DELETE FROM execution_unsent_dispatch_proofs '
                'WHERE server_id=? AND executor_id=? AND operation_id=? AND attempt_no=1',
                (*scope, resolution['operation_id']))
            assert not pending_unstarted_session(conn, *scope, session_id)
        else:
            assert not proofs
