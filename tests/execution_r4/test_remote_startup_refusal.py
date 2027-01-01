"""A remote preparation failure closes only its pending canonical session."""
import asyncio
from pathlib import Path
import pytest

from starlette.testclient import TestClient
from nexus_connector_core import (
    CoreError, R4_PREVIEW_REVISION, OperationKey, prepare_r4_startup_refusal,
    persist_r4_startup_refusal, project_r4_bound_receipt,
)
from nexus_connector_core.journal import open_journal
from nexus_connector_core.startup_refusal_link import (
    STARTUP_REFUSAL_REVISION, encode_startup_refusal,
)
from okto_nexus.application.execution_dispatch import reserve_execution_dispatch, begin_execution_send
from okto_nexus.application.execution_leases import ExecutionLeaseService
from okto_nexus.application.execution_leases import ExecutionChannel
from okto_nexus.adapters.outbound.sqlite.execution_receipts import append_execution_receipt
from okto_nexus.errors import OktoNexusError
from okto_nexus.application.handoff_runtime_scheduler import HandoffScheduleLease
from okto_nexus.bootstrap.capacity_admission import build_capacity_admission
from okto_nexus.bootstrap.handoff_runtime_attempts import build_handoff_runtime_attempts
from okto_nexus.bootstrap.handoff_runtime_scheduler import build_handoff_runtime_candidates
from okto_nexus.adapters.outbound.sqlite.execution_tickets import issue_execution_ticket
from test_ns09 import setup_authority, negotiate, admit
from test_binding_operator import onboarding
from test_handoff_executor_selection import bind, running_pair, wait_inventory_accepted
from test_one_shot_runtime import query
from test_runtime_policy_defaults import save


def test_prelease_startup_refusal_requires_current_control_channel(tmp_path, monkeypatch):
    deps, app, access, _, _, _, info, revisions, link_ticket, lane_ticket, server_id, executor_id = setup_authority(tmp_path, monkeypatch)
    with TestClient(app, base_url='https://127.0.0.1:8202', raise_server_exceptions=False) as client:
        with client.websocket_connect(f'wss://127.0.0.1:8202/v1/runtime/executors/{executor_id}/link',
                headers={'Authorization': f'Bearer {link_ticket}'}, subprotocols=['nxl.v1']) as ws:
            channel = negotiate(ws, info, revisions, lane_ticket, server_id, executor_id,
                control_capabilities=(STARTUP_REFUSAL_REVISION,))
            assert STARTUP_REFUSAL_REVISION in channel.control_capabilities
            resolved = admit(deps, app)
            reservation = reserve_execution_dispatch(deps.connection_factory, server_id=server_id,
                executor_id=executor_id, remote_ready=True)
            opening = begin_execution_send(deps.connection_factory, reservation=reservation,
                remote_ready=True, fresh_publications=app.state.inventory_fresh_publications, access=access)

            async def fact():
                journal = await open_journal(tmp_path / 'prelease-core.db')
                try:
                    refusal = prepare_r4_startup_refusal(opening.frame)
                    receipt = await persist_r4_startup_refusal(journal, refusal)
                    return refusal, project_r4_bound_receipt(refusal['binding'], receipt,
                        key=OperationKey(server_id, executor_id, resolved['operation_id']), receipt_revision=1)
                finally:
                    await journal.aclose()
            refusal, receipt = asyncio.run(fact())
            ticket = issue_execution_ticket(deps.connection_factory, server_id=server_id,
                executor_id=executor_id, agent_id='subject', binding_id='binding',
                scopes=frozenset({'receipt:publish'})).ticket
            path = f'/v1/runtime/operations/{resolved["operation_id"]}/receipts'
            assert client.post(path, json=receipt,
                headers={'Authorization': f'Bearer {ticket}'}).status_code == 409
            report = dict(contract_revision=STARTUP_REFUSAL_REVISION, type='startup.refuse',
                request_id='startup-refusal-1', server_id=server_id, executor_id=executor_id,
                connection_id=channel.connection_id,
                connection_generation=channel.connection_generation,
                refusal=refusal, receipt=receipt, capacity=None, native_absent=True)
            with deps.connection_factory.unit_of_work() as uow:
                with pytest.raises(OktoNexusError):
                    append_execution_receipt(None, uow=uow,
                        startup_owner=ExecutionChannel(server_id, executor_id,
                            'foreign-owner', channel.connection_generation),
                        startup_report=report, frame=receipt)
            for forged in (
                    dict(report, connection_generation=channel.connection_generation + 1),
                    dict(report, connection_id='foreign-owner',
                        connection_generation=channel.connection_generation + 1)):
                with deps.connection_factory.unit_of_work() as uow:
                    with pytest.raises(OktoNexusError):
                        append_execution_receipt(None, uow=uow, startup_owner=channel,
                            startup_report=forged, frame=receipt)
            for table, column, replacement in (
                    ('execution_sessions', 'stream_epoch', 1),
                    ('execution_sessions', 'owner_generation',
                        report['refusal']['scope']['session_owner_generation'] + 1),
                    ('execution_dispatch_outbox', 'dispatch_phase', 'LEASE_AUTHORIZED'),
                    ('execution_dispatch_outbox', 'dispatch_connection_id', 'foreign-owner')):
                with deps.connection_factory.unit_of_work() as uow:
                    original = uow.connection.execute(f'SELECT {column} FROM {table}').fetchone()[0]
                    uow.connection.execute(f'UPDATE {table} SET {column}=?', (replacement,))
                try:
                    with deps.connection_factory.unit_of_work() as uow:
                        with pytest.raises(OktoNexusError):
                            append_execution_receipt(None, uow=uow, startup_owner=channel,
                                startup_report=report, frame=receipt)
                finally:
                    with deps.connection_factory.unit_of_work() as uow:
                        uow.connection.execute(f'UPDATE {table} SET {column}=?', (original,))
            session_id = report['refusal']['scope']['session_id']
            with deps.connection_factory.unit_of_work() as uow:
                uow.connection.execute('INSERT INTO execution_event_ingress '
                    '(server_id,executor_id,session_id,stream_epoch,sequence,event_hash,'
                    'event_type,payload_json,received_at) VALUES (?,?,?,?,?,?,?,?,?)',
                    (server_id, executor_id, session_id, 'forged-stream', 1,
                        'sha256:' + '0' * 64, 'message', '{}', deps.clock.now_iso()))
            try:
                with deps.connection_factory.unit_of_work() as uow:
                    with pytest.raises(OktoNexusError):
                        append_execution_receipt(None, uow=uow, startup_owner=channel,
                            startup_report=report, frame=receipt)
            finally:
                with deps.connection_factory.unit_of_work() as uow:
                    uow.connection.execute('DELETE FROM execution_event_ingress WHERE session_id=?',
                        (session_id,))
            with deps.connection_factory.unit_of_work(write=False) as uow:
                assert uow.connection.execute('SELECT count(*) FROM execution_receipts').fetchone()[0] == 0
            for _ in range(2):
                ws.send_text(encode_startup_refusal(report).decode())
                ack = ws.receive_json()
                assert ack['type'] == 'startup.refuse.accepted'
                assert ack['request'] == report
            with deps.connection_factory.unit_of_work(write=False) as uow:
                assert tuple(uow.connection.execute('SELECT lifecycle_state,lease_state FROM execution_sessions').fetchone()) == ('CLOSED', 'CLOSED')
                assert uow.connection.execute('SELECT count(*) FROM execution_receipts').fetchone()[0] == 1
                assert uow.connection.execute('SELECT control_state FROM execution_executors').fetchone()[0] == 'CONTROL_READY'


def test_remote_failed_preparation_receipt_closes_pending_session_without_disconnect(tmp_path, monkeypatch):
    deps, app, access, _, grant, _, info, revisions, link_ticket, lane_ticket, server_id, executor_id = setup_authority(tmp_path, monkeypatch)
    with TestClient(app, base_url='https://127.0.0.1:8202', raise_server_exceptions=False) as client:
        with client.websocket_connect(f'wss://127.0.0.1:8202/v1/runtime/executors/{executor_id}/link',
                headers={'Authorization': f'Bearer {link_ticket}'}, subprotocols=['nxl.v1']) as ws:
            channel = negotiate(ws, info, revisions, lane_ticket, server_id, executor_id)
            resolved = admit(deps, app)
            reservation = reserve_execution_dispatch(deps.connection_factory, server_id=server_id,
                executor_id=executor_id, remote_ready=True)
            opening = begin_execution_send(deps.connection_factory, reservation=reservation, remote_ready=True,
                fresh_publications=app.state.inventory_fresh_publications, access=access)
            service = ExecutionLeaseService(factory=deps.connection_factory, access=access,
                fresh_publications=app.state.inventory_fresh_publications)
            request = dict(protocol_major=1, contract_revision=R4_PREVIEW_REVISION, type='lease.renew',
                request_id='startup', grant_id=grant['grant_id'], expected_lease_serial=0,
                scope=resolved['scope'], connection_id=channel.connection_id,
                connection_generation=channel.connection_generation, purpose='initial')
            lease = service.issue(request, channel=channel)
            applied = {k: lease[k] for k in ('protocol_major', 'contract_revision', 'request_id',
                'lease_id', 'lease_serial', 'grant_id', 'scope')}
            applied.update(type='lease.applied', connection_id=channel.connection_id,
                connection_generation=channel.connection_generation, application_stage='INSTALLED')
            service.applied(applied, channel=channel)

            async def fact():
                journal = await open_journal(tmp_path / 'startup-core.db')
                try:
                    refusal = prepare_r4_startup_refusal(opening.frame)
                    receipt = await persist_r4_startup_refusal(journal, refusal)
                    return refusal, project_r4_bound_receipt(refusal['binding'], receipt,
                        key=OperationKey(server_id, executor_id, resolved['operation_id']), receipt_revision=1)
                finally:
                    await journal.aclose()
            refusal, receipt = asyncio.run(fact())
            report = dict(contract_revision=STARTUP_REFUSAL_REVISION, type='startup.refuse',
                request_id='late-startup-refusal', server_id=server_id, executor_id=executor_id,
                connection_id=channel.connection_id,
                connection_generation=channel.connection_generation,
                refusal=refusal, receipt=receipt, capacity=None, native_absent=True)
            with deps.connection_factory.unit_of_work() as uow:
                with pytest.raises(OktoNexusError):
                    append_execution_receipt(None, uow=uow, startup_owner=channel,
                        startup_report=report, frame=receipt)
            ticket = issue_execution_ticket(deps.connection_factory, server_id=server_id,
                executor_id=executor_id, agent_id='subject', binding_id='binding',
                scopes=frozenset({'receipt:publish'})).ticket
            path = f'/v1/runtime/operations/{resolved["operation_id"]}/receipts'
            headers = {'Authorization': f'Bearer {ticket}'}
            for forged in (dict(receipt, possible_effect=True, retry_safe=False),
                           dict(receipt, connection_generation=channel.connection_generation + 1)):
                assert client.post(path, json=forged, headers=headers).status_code == 409
            response = client.post(path, json=receipt, headers=headers)
            assert response.status_code == 200, response.text
            assert client.post(path, json=receipt, headers=headers).json()['reused']
            with deps.connection_factory.unit_of_work(write=False) as uow:
                assert tuple(uow.connection.execute('SELECT lifecycle_state,lease_state FROM execution_sessions').fetchone()) == ('CLOSED', 'CLOSED')
                assert uow.connection.execute('SELECT control_state FROM execution_executors').fetchone()[0] == 'CONTROL_READY'
                assert uow.connection.execute('SELECT count(*) FROM execution_receipts').fetchone()[0] == 1


@pytest.mark.parametrize('onboarding', ['connector-configured'], indirect=True)
@pytest.mark.parametrize('failure,cut', [('prepare', None), ('candidate', None),
                                          ('candidate', 'bind'),
                                          ('candidate', 'record_startup'),
                                          ('candidate', 'lost_ack'),
                                          ('candidate', 'forged_capacity')])
def test_remote_failed_preparation_releases_capacity_and_keeps_next_work_available(onboarding, tmp_path, monkeypatch, failure, cut):
    from okto_nexus_connector.storage.state_store import StateStore
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    deps, client, headers, proposal = onboarding
    binding = bind(client, headers, proposal, 'startup-refusal')
    setup = deps, client.app, client, headers
    assert save(setup, agent='subject', broadcast_handoff_auto_claim=True).status_code == 200
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET response_policy='none',consumption='exclusive'")
    from okto_nexus.domain.base import iso_plus
    for actions in (['execute_work'], ['open', 'send', 'close']):
        response = client.post('/api/v1/harness/grants', headers=headers['operator'], json=dict(
            actor_agent_id='subject', endpoint_id=binding['endpoint_id'], actions=actions,
            max_executions=10, expires_at=iso_plus(deps.clock.now_iso(), 600)))
        assert response.status_code == 200, response.text
    client.headers['host'] = '127.0.0.1:8000'
    records = [(binding, StateStore(tmp_path/'connector-state.json'),
        tmp_path/'remote-only'/'codex.exe', tmp_path/'remote-workspace', 'connector', 'register')]

    async def run():
        async with running_pair(onboarding, records, tmp_path) as command:
            initial = await command(0, 'status')
            await command(0, 'fail_next_' + failure)
            if cut:
                await command(0, 'lose_next_startup_ack' if cut == 'lost_ack'
                    else 'forge_next_capacity' if cut == 'forged_capacity'
                    else 'cut_publication_' + cut)
            attempts = build_handoff_runtime_attempts(deps)
            for ordinal in (0, 1):
                # A cut makes a new connection, which must observe the harness again.
                await wait_inventory_accepted(deps, binding)
                made = tool(client, headers['other']['Authorization'].removeprefix('Bearer '),
                    'handoff_create', dict(workspace_id=binding['workspace_id'], from_agent_id='other',
                        visibility='eligible', target={'strategy': 'broadcast'},
                        payload='Startup failure' if ordinal == 0 else 'Healthy follow-up'))
                assert made['ok'], made
                hid = made['data']['handoff_id']
                async with asyncio.timeout(15):
                    while True:
                        page = build_handoff_runtime_candidates(deps).prepare_page(
                            HandoffScheduleLease(hid, binding['workspace_id'], 0,
                                'startup-refusal', 0, 0, ''), limit=4)
                        if page.attempt_ids:
                            break
                        assert page.reason == 'STALE_OBSERVATION', page
                        await asyncio.sleep(.05)
                assert len(page.attempt_ids) == 1
                async with asyncio.timeout(30):
                    while True:
                        try:
                            held = await attempts.reserve(page.attempt_ids[0])
                            break
                        except CoreError as error:
                            if error.code != 'STALE_OBSERVATION':
                                raise
                            await asyncio.sleep(.05)
                assert held.state == 'RESERVED'
                claimed = attempts.claim(page.attempt_ids[0])
                consumed = await build_capacity_admission(deps).consume(claimed.operation_id)
                if ordinal == 0 and cut == 'forged_capacity':
                    async with asyncio.timeout(45):
                        while True:
                            state = await command(0, 'status')
                            if state['startup_forgery_entered']:
                                break
                            await asyncio.sleep(.05)
                    assert state['ready'] and state['startup_forgery_rejections'] == 6
                    assert not query(setup, 'SELECT operation_id FROM execution_receipts WHERE '
                        'operation_id IN (SELECT open_operation_id FROM execution_sessions WHERE session_id=?)',
                        (held.request.scope.session_id,))
                    assert query(setup, 'SELECT lifecycle_state FROM execution_sessions '
                        'WHERE session_id=?', (held.request.scope.session_id,))[0][0] == 'OPEN_PENDING'
                    await command(0, 'release_startup_forgery')
                async with asyncio.timeout(35):
                    while True:
                        state = await command(0, 'status')
                        receipt = query(setup, 'SELECT stage,error_code,possible_effect FROM execution_receipts '
                            'WHERE operation_id=?', (consumed.consumption.turn_operation_id,))
                        opening = query(setup, 'SELECT operation_id,stage,error_code,possible_effect FROM '
                            'execution_receipts WHERE operation_id IN (SELECT open_operation_id FROM '
                            'execution_sessions WHERE session_id=?)', (held.request.scope.session_id,))
                        if (opening and state['ready'] and (ordinal == 0 or receipt)
                                and (ordinal != 0 or not cut or cut == 'forged_capacity'
                                     or state['generation'] > initial['generation'])):
                            break
                        await asyncio.sleep(.05)
                if ordinal == 0:
                    assert state['preparation_failures' if failure == 'prepare' else 'candidate_failures'] == 1 and state['ready']
                    if cut:
                        if cut == 'forged_capacity':
                            assert state['startup_forgery_rejections'] == 6
                        else:
                            assert state['startup_ack_losses' if cut == 'lost_ack' else 'publication_cuts'] == 1
                            assert state['generation'] > initial['generation']
                    assert state['opens'] == state['sends'] == 0
                    assert opening[0][1:] == ('FAILED', 'PREPARATION_FAILED', 0)
                    assert query(setup, 'SELECT status FROM delivery_outbox WHERE operation_id=?',
                        (claimed.operation_id,))[0][0] == 'FAILED_FINAL'
                    assert query(setup, 'SELECT lifecycle_state FROM execution_sessions '
                        'WHERE session_id=?', (held.request.scope.session_id,))[0][0] == 'CLOSED'
                    released = await deps.runtime_availability.get_capacity_reservation(held.request)
                    assert released.state == 'RELEASED'
                else:
                    assert state['opens'] == state['sends'] == 1
                    assert opening[0][1] == 'SUBMITTED'
                    assert receipt[0][0] == 'SUBMITTED'
                    assert state['ready']
    asyncio.run(run())


@pytest.mark.parametrize('onboarding', ['connector-configured'], indirect=True)
def test_uncertain_native_open_retains_capacity_and_never_claims_prelease_refusal(onboarding, tmp_path, monkeypatch):
    from okto_nexus_connector.storage.state_store import StateStore
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    from okto_nexus.domain.base import iso_plus
    deps, client, headers, proposal = onboarding
    binding = bind(client, headers, proposal, 'uncertain-native-open')
    setup = deps, client.app, client, headers
    assert save(setup, agent='subject', broadcast_handoff_auto_claim=True).status_code == 200
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET response_policy='none',consumption='exclusive'")
    for actions in (['execute_work'], ['open', 'send', 'close']):
        response = client.post('/api/v1/harness/grants', headers=headers['operator'], json=dict(
            actor_agent_id='subject', endpoint_id=binding['endpoint_id'], actions=actions,
            max_executions=10, expires_at=iso_plus(deps.clock.now_iso(), 600)))
        assert response.status_code == 200, response.text
    client.headers['host'] = '127.0.0.1:8000'
    records = [(binding, StateStore(tmp_path/'connector-state.json'),
        tmp_path/'remote-only'/'codex.exe', tmp_path/'remote-workspace', 'connector', 'register')]

    async def run():
        async with running_pair(onboarding, records, tmp_path) as command:
            try:
                await command(0, 'lose_next_open')
                made = tool(client, headers['other']['Authorization'].removeprefix('Bearer '),
                    'handoff_create', dict(workspace_id=binding['workspace_id'], from_agent_id='other',
                        visibility='eligible', target={'strategy': 'broadcast'},
                        payload='Unknown native opening result'))
                assert made['ok'], made
                hid = made['data']['handoff_id']
                async with asyncio.timeout(30):
                    while True:
                        page = build_handoff_runtime_candidates(deps).prepare_page(
                            HandoffScheduleLease(hid, binding['workspace_id'], 0,
                                'uncertain-native-open', 0, 0, ''), limit=4)
                        if page.attempt_ids:
                            break
                        assert page.reason == 'STALE_OBSERVATION', page
                        await asyncio.sleep(.05)
                assert len(page.attempt_ids) == 1
                attempts = build_handoff_runtime_attempts(deps)
                async with asyncio.timeout(30):
                    while True:
                        try:
                            held = await attempts.reserve(page.attempt_ids[0])
                            break
                        except CoreError as error:
                            if error.code != 'STALE_OBSERVATION':
                                raise
                            await asyncio.sleep(.05)
                claimed = attempts.claim(page.attempt_ids[0])
                await build_capacity_admission(deps).consume(claimed.operation_id)
                async with asyncio.timeout(90):
                    while True:
                        state = await command(0, 'status')
                        opening = query(setup, 'SELECT stage,possible_effect,retry_safe,error_code '
                            'FROM execution_receipts WHERE operation_id IN '
                            '(SELECT open_operation_id FROM execution_sessions WHERE session_id=?)',
                            (held.request.scope.session_id,))
                        if opening:
                            break
                        await asyncio.sleep(.1)
                assert state['open_ack_losses'] == state['opens'] == 1, state
                assert state['ready'], state
                assert state['sends'] == 0
                assert [tuple(row) for row in opening] == [('OUTCOME_UNKNOWN', 1, 0, 'OUTCOME_UNKNOWN')]
                capacity = await deps.runtime_availability.get_capacity_reservation(held.request)
                assert capacity.state == 'CONSUMED', capacity
                assert not query(setup, 'SELECT operation_id FROM execution_receipts '
                    "WHERE error_code='PREPARATION_FAILED'")
                assert not query(setup, "SELECT operation_id FROM delivery_outbox WHERE "
                    "operation_id=? AND status='FAILED_FINAL'", (claimed.operation_id,))
            finally:
                await command(0, 'kill')
    asyncio.run(run())


@pytest.mark.parametrize('onboarding', ['connector-configured'], indirect=True)
def test_process_death_after_startup_binding_commit_replays_without_manual_repair(onboarding, tmp_path, monkeypatch):
    from okto_nexus_connector.storage.state_store import StateStore
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    from okto_nexus.domain.base import iso_plus
    deps, client, headers, proposal = onboarding
    binding = bind(client, headers, proposal, 'startup-process-crash')
    setup = deps, client.app, client, headers
    assert save(setup, agent='subject', broadcast_handoff_auto_claim=True).status_code == 200
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET response_policy='none',consumption='exclusive'")
    for actions in (['execute_work'], ['open', 'send', 'close']):
        response = client.post('/api/v1/harness/grants', headers=headers['operator'], json=dict(
            actor_agent_id='subject', endpoint_id=binding['endpoint_id'], actions=actions,
            max_executions=10, expires_at=iso_plus(deps.clock.now_iso(), 600)))
        assert response.status_code == 200, response.text
    client.headers['host'] = '127.0.0.1:8000'
    records = [(binding, StateStore(tmp_path/'connector-state.json'),
        tmp_path/'remote-only'/'codex.exe', tmp_path/'remote-workspace', 'connector', 'register')]

    async def dispatch(payload):
        # A new Connector process must observe the harness again.
        await wait_inventory_accepted(deps, binding)
        made = tool(client, headers['other']['Authorization'].removeprefix('Bearer '),
            'handoff_create', dict(workspace_id=binding['workspace_id'], from_agent_id='other',
                visibility='eligible', target={'strategy': 'broadcast'}, payload=payload))
        assert made['ok'], made
        hid = made['data']['handoff_id']
        async with asyncio.timeout(30):
            while True:
                page = build_handoff_runtime_candidates(deps).prepare_page(
                    HandoffScheduleLease(hid, binding['workspace_id'], 0,
                        'startup-process-crash', 0, 0, ''), limit=4)
                if page.attempt_ids:
                    break
                assert page.reason == 'STALE_OBSERVATION', page
                await asyncio.sleep(.05)
        assert len(page.attempt_ids) == 1
        attempts = build_handoff_runtime_attempts(deps)
        async with asyncio.timeout(30):
            while True:
                try:
                    held = await attempts.reserve(page.attempt_ids[0])
                    break
                except CoreError as error:
                    if error.code != 'STALE_OBSERVATION':
                        raise
                    await asyncio.sleep(.05)
        claimed = attempts.claim(page.attempt_ids[0])
        consumed = await build_capacity_admission(deps).consume(claimed.operation_id)
        return held, claimed, consumed

    async def run():
        async with running_pair(onboarding, records, tmp_path) as command:
            before = await command(0, 'status')
            await command(0, 'hold_bind_commit')
            await command(0, 'fail_next_candidate')
            held, claimed, _ = await dispatch('Crash after durable binding')
            async with asyncio.timeout(35):
                while True:
                    state = await command(0, 'status')
                    if state['bind_commit_entered']:
                        break
                    await asyncio.sleep(.05)
            assert state['candidate_failures'] == 1
            assert state['opens'] == state['sends'] == 0
            assert not query(setup, 'SELECT operation_id FROM execution_receipts WHERE '
                'operation_id IN (SELECT open_operation_id FROM execution_sessions WHERE session_id=?)',
                (held.request.scope.session_id,))
            restarted = await command(0, 'restart')
            assert restarted['previous_pid'] == before['pid']
            assert restarted['pid'] != before['pid']
            async with asyncio.timeout(90):
                while True:
                    state = await command(0, 'status')
                    opening = query(setup, 'SELECT stage,error_code,possible_effect FROM execution_receipts '
                        'WHERE operation_id IN (SELECT open_operation_id FROM execution_sessions WHERE session_id=?)',
                        (held.request.scope.session_id,))
                    if state['ready'] and opening:
                        break
                    await asyncio.sleep(.1)
            assert state['generation'] > before['generation']
            assert [tuple(row) for row in opening] == [('FAILED', 'PREPARATION_FAILED', 0)]
            assert [tuple(row) for row in query(setup, 'SELECT lifecycle_state FROM execution_sessions WHERE session_id=?',
                (held.request.scope.session_id,))] == [('CLOSED',)]
            assert [tuple(row) for row in query(setup, 'SELECT status FROM delivery_outbox WHERE operation_id=?',
                (claimed.operation_id,))] == [('FAILED_FINAL',)]
            released = await deps.runtime_availability.get_capacity_reservation(held.request)
            assert released.state == 'RELEASED'
            follow, _, consumed = await dispatch('Healthy after process restart')
            async with asyncio.timeout(90):
                while True:
                    state = await command(0, 'status')
                    receipt = query(setup, 'SELECT stage FROM execution_receipts WHERE operation_id=?',
                        (consumed.consumption.turn_operation_id,))
                    if state['ready'] and receipt:
                        break
                    await asyncio.sleep(.1)
            assert state['opens'] == state['sends'] == 1
            assert [tuple(row) for row in receipt] == [('SUBMITTED',)]
            assert [tuple(row) for row in query(setup, 'SELECT stage FROM execution_receipts WHERE operation_id IN '
                '(SELECT open_operation_id FROM execution_sessions WHERE session_id=?)',
                (follow.request.scope.session_id,))] == [('SUBMITTED',)]
    asyncio.run(run())
