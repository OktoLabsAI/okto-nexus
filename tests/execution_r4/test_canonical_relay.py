"""Result relays keep their original actor and durable budgets through Core."""
import asyncio
import json
import time
from pathlib import Path

import pytest
from nexus_connector_core import RuntimeEvent

from test_harness_canonical import qualified_bridge
from test_embedded_dispatch import local_setup, qualified_contract, connect_local
from test_canonical_delivery import connected_local
from test_agent_recovery_isolation import create_agent
from test_vertical_inventory import _Native


@pytest.fixture
def relay_pair(connected_local):
    setup, first, _ = connected_local
    deps, app, client, headers, body, candidate, root = setup
    second_setup = create_agent(setup, 'caller')
    headers['caller'] = second_setup[3]['subject']
    _, second, _ = connect_local(second_setup, agent_id='caller')
    for binding in (first, second):
        # Current canonical resources, no historical native endpoint or opener.
        with deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE agent_endpoints SET consumption='exclusive',response_policy='conversation',public_config=? WHERE endpoint_id=?",
                (json.dumps(dict(relay_results=True)), binding['endpoint_id']))
    peers = []
    class Factory:
        outcome = 'success'
        output = 'Bounded reply'
        before_result = None
        async def open(self, prepared, session_id, context, *, stream_epoch):
            factory = self
            class Peer(_Native):
                async def send(self, verb, payload, operation_id, **kwargs):
                    await super().send(verb, payload, operation_id, **kwargs)
                    if verb == 'send_turn':
                        if factory.before_result:
                            await asyncio.to_thread(factory.before_result)
                        await self.queue.put(RuntimeEvent(context.server_id, context.executor_id, session_id,
                            stream_epoch, 0, 'turn_state', 'fixture.relay-result',
                            dict(delivery_phase='terminal', delivery_outcome=factory.outcome,
                                 output_text=factory.output), operation_id=operation_id))
            peer = Peer()
            peers.append(peer)
            return peer
    factory = Factory()
    app.state.embedded_dispatch_owner.native_factory = factory
    deps.config.max_relay_depth = 2
    deps.runtime_dispatcher.recovery_seconds = .2
    deps.runtime_dispatcher.wake()
    return setup, first, second, peers, factory


def send(setup, monkeypatch, *, target='subject'):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    setup[2].headers['host'] = '127.0.0.1:8000'
    return tool(setup[2], setup[3]['caller']['Authorization'].removeprefix('Bearer '), 'message_create',
        dict(project_root=str(setup[-1]), from_agent_id='caller', subject='Bounded relay',
             body='Start an authorized exchange', target=dict(strategy='direct', agent_id=target)))


def results(setup, count, *, timeout=15):
    deadline = time.monotonic() + timeout
    while True:
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            rows = [dict(r) for r in uow.connection.execute('SELECT * FROM runtime_results ORDER BY captured_at,result_id')]
        if len(rows) == count and rows[-1]['relay_state'] == 'BLOCKED':
            return rows
        if time.monotonic() >= deadline:
            with setup[0].connection_factory.unit_of_work(write=False) as uow:
                diagnostic = {table: [dict(r) for r in uow.connection.execute('SELECT ' + columns + ' FROM ' + table)]
                    for table, columns in (
                        ('delivery_outbox', 'recipient_agent_id,status,reason,source_result_id'),
                        ('runtime_results', 'publication_state,relay_state,relay_reason,publication_reason'),
                        ('execution_operations', 'operation_id,action'),
                        ('execution_dispatch_outbox', 'operation_id,dispatch_state,last_error'))}
            pytest.fail(str(diagnostic))
        time.sleep(.02)


@pytest.mark.parametrize('limit', ['depth', 'executions'])
@pytest.mark.parametrize('local_setup', ['pi_rpc', 'codex_app_server', 'claude_stream'], indirect=True)
def test_relay_stops_at_persistent_budget_without_losing_output(relay_pair, monkeypatch, limit):
    setup, _, _, peers, _ = relay_pair
    deps = setup[0]
    if limit == 'executions':
        deps.config.max_relay_depth = 4
        deps.config.max_executions_per_root = 2
    expected = 2 if limit == 'executions' else 3
    sent = send(setup, monkeypatch)
    assert sent['ok'], sent
    rows = results(setup, expected)
    assert all(r['publication_state'] == 'PUBLISHED' and r['publication_message_id'] for r in rows)
    assert [r['relay_state'] for r in rows] == ['ENQUEUED'] * (expected - 1) + ['BLOCKED']
    from test_agent_recovery_isolation import eventually
    def receipts_ready():
        with deps.connection_factory.unit_of_work(write=False) as uow:
            return uow.connection.execute("SELECT COUNT(*) FROM messages WHERE subject LIKE 'runtime processing receipt:%'").fetchone()[0] == expected
    eventually(receipts_ready)
    with deps.connection_factory.unit_of_work(write=False) as uow:
        operations = list(uow.connection.execute('SELECT * FROM delivery_outbox ORDER BY created_at,operation_id'))
        assert len(operations) == expected
        assert [r['recipient_agent_id'] for r in operations] == ['subject', 'caller', 'subject'][:expected]
        assert {r['actor_agent_id'] for r in operations} == {'caller'}
        assert len({r['root_operation_id'] for r in operations}) == 1
        root = uow.connection.execute('SELECT generated_messages,admitted_executions FROM runtime_causal_roots').fetchone()
        assert root[:] == (expected - 1, expected)
        assert uow.connection.execute('SELECT COUNT(*) FROM harness_sessions').fetchone()[0] == 0
        receipts = uow.connection.execute("SELECT message_id FROM messages WHERE subject LIKE 'runtime processing receipt:%'").fetchall()
        assert len(receipts) == expected
        assert all(not uow.connection.execute('SELECT 1 FROM delivery_outbox WHERE message_id=?', (r[0],)).fetchone()
                   for r in receipts)
        assert not uow.connection.execute('SELECT 1 FROM runtime_handoff_bindings').fetchone()
        assert uow.connection.execute('PRAGMA foreign_key_check').fetchall() == []
    assert sum(len(peer.sent) for peer in peers) == expected


@pytest.mark.parametrize('stage', ['selection', 'admission'])
@pytest.mark.parametrize('expired', [False, True])
def test_a_relay_that_waited_for_its_recipient_records_its_outcome(relay_pair, monkeypatch, expired, stage):
    from okto_nexus.application import execution_domain_delivery
    from okto_nexus.application.runtime_delivery import RuntimeDeliveryPlanner
    from okto_nexus.errors import ErrorCode, OktoNexusError
    from test_agent_recovery_isolation import eventually
    setup, _, _, _, _ = relay_pair
    setup[0].config.max_relay_depth = 1
    recovering, candidates = [True], RuntimeDeliveryPlanner.candidates
    def select(self, uow, *, agent_id, **kwargs):
        if recovering[0] and agent_id == 'caller':
            raise OktoNexusError(ErrorCode.CONFLICT, 'Delivery session requires reconciliation.', {})
        return candidates(self, uow, agent_id=agent_id, **kwargs)
    admission = execution_domain_delivery.admit_domain_delivery
    def admit(uow, *, operation_id, **kwargs):
        if recovering[0] and uow.connection.execute('SELECT ep.agent_id FROM delivery_outbox o JOIN agent_endpoints ep '
                'USING(endpoint_id) WHERE o.operation_id=?', (operation_id,)).fetchone()[0] == 'caller':
            raise OktoNexusError(ErrorCode.CONFLICT, 'The host must publish a fresh inventory.',
                                 {'blockers': ['inventory_not_fresh']})
        return admission(uow, operation_id=operation_id, **kwargs)
    if stage == 'selection':
        monkeypatch.setattr(RuntimeDeliveryPlanner, 'candidates', select)
    else:
        monkeypatch.setattr(execution_domain_delivery, 'admit_domain_delivery', admit)

    def relay():
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            return [tuple(r) for r in uow.connection.execute(
                'SELECT r.relay_state,r.relay_reason,d.state,d.operation_id IS NOT NULL,o.operation_id IS NOT NULL '
                'FROM runtime_relay_decisions d JOIN runtime_results r USING(result_id) '
                "LEFT JOIN delivery_outbox o ON o.source_result_id=d.result_id AND o.operation_id=d.operation_id "
                'ORDER BY d.created_at LIMIT 1')]
    assert send(setup, monkeypatch)['ok']
    eventually(lambda: relay() == [('NO_ENDPOINT', 'No eligible conversation endpoint', 'NO_ENDPOINT', 0, 0)])
    if expired:
        with setup[0].connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE runtime_causal_roots SET deadline='2020-01-01T00:00:00Z'")
    recovering[0] = False
    setup[0].runtime_dispatcher.wake()
    outcome = ('BLOCKED', 'QUOTA_EXCEEDED', 'BLOCKED', 0, 0) if expired else ('ENQUEUED', None, 'ENQUEUED', 1, 1)
    eventually(lambda: relay() == [outcome], 25)


@pytest.mark.parametrize('outcome', ['failed', 'interrupted', None])
def test_unsuccessful_result_cannot_admit_a_relay(relay_pair, monkeypatch, outcome):
    setup, _, _, peers, factory = relay_pair
    factory.outcome = outcome
    assert send(setup, monkeypatch)['ok']
    if outcome is None:
        from test_agent_recovery_isolation import eventually
        def observed():
            with setup[0].connection_factory.unit_of_work(write=False) as uow:
                return any(json.loads(r[0])['native_type'] == 'fixture.relay-result'
                    for r in uow.connection.execute('SELECT payload_json FROM execution_event_ingress'))
        eventually(observed)
        # An unknown outcome is retained as native evidence, never promoted
        # to a successful terminal receipt/result that could authorize relay.
        for _ in range(3):
            setup[0].runtime_dispatcher.scan_once()
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            events = [json.loads(r[0]) for r in uow.connection.execute('SELECT payload_json FROM execution_event_ingress')]
            assert any(e['payload'].get('output_text') == 'Bounded reply' for e in events)
            assert uow.connection.execute('SELECT COUNT(*) FROM runtime_results').fetchone()[0] == 0
            assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
        assert len(peers) == 1 and len(peers[0].sent) == 1
        return
    row, = results(setup, 1)
    assert row['publication_state'] == 'PUBLISHED'
    assert row['delivery_outcome'] == outcome
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
    assert len(peers) == 1 and len(peers[0].sent) == 1


def test_explicit_three_agent_relay_keeps_original_actor_and_budget(relay_pair, monkeypatch):
    setup, first, _, peers, factory = relay_pair
    deps, app, client, *_ = setup
    observer = create_agent(setup, 'observer')
    _, third, _ = connect_local(observer, agent_id='observer')
    app.state.embedded_dispatch_owner.native_factory = factory
    deps.config.max_relay_depth = 1
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET consumption='exclusive',response_policy='conversation',public_config=? WHERE endpoint_id=?",
            (json.dumps(dict(relay_results=True)), third['endpoint_id']))
        uow.connection.execute('UPDATE agent_endpoints SET public_config=? WHERE endpoint_id=?',
            (json.dumps(dict(relay_results=True, notify_target=dict(strategy='direct', agent_id='observer'))), first['endpoint_id']))
    assert send(setup, monkeypatch)['ok']
    rows = results(setup, 2)
    assert [r['relay_state'] for r in rows] == ['ENQUEUED', 'BLOCKED']
    with deps.connection_factory.unit_of_work(write=False) as uow:
        operations = uow.connection.execute('SELECT * FROM delivery_outbox ORDER BY created_at,operation_id').fetchall()
        assert [r['recipient_agent_id'] for r in operations] == ['subject', 'observer']
        assert {r['actor_agent_id'] for r in operations} == {'caller'}
        assert len({r['root_operation_id'] for r in operations}) == 1
        assert uow.connection.execute('SELECT generated_messages,admitted_executions FROM runtime_causal_roots').fetchone()[:] == (1, 2)
    assert sum(len(peer.sent) for peer in peers) == 2


def test_different_bindings_of_same_agent_keep_independent_relay_roots(relay_pair, monkeypatch):
    from test_canonical_identity_lifecycle import second_binding
    setup, first, _, _, _ = relay_pair
    deps = setup[0]
    deps.config.max_relay_depth = 1
    initial = send(setup, monkeypatch)
    assert initial['ok'], initial
    results(setup, 2)
    second = second_binding(setup, monkeypatch)
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET priority=20,consumption='exclusive',response_policy='conversation',public_config=? WHERE endpoint_id=?",
            (json.dumps(dict(relay_results=True)), second['endpoint_id']))
    from test_embedded_dispatch import admit, wait_receipt
    opened = admit(setup, second, 'second-relay-binding', 'runtime.start', new_session=True)
    wait_receipt(setup, opened)
    following = send(setup, monkeypatch)
    assert following['ok'], following
    results(setup, 4)
    with deps.connection_factory.unit_of_work(write=False) as uow:
        parents = [uow.connection.execute('SELECT * FROM delivery_outbox WHERE message_id=?',
            (r['data']['message_id'],)).fetchone() for r in (initial, following)]
        assert {p['endpoint_id'] for p in parents} == {first['endpoint_id'], second['endpoint_id']}
        assert len({p['root_operation_id'] for p in parents}) == 2
        sessions = []
        for parent in parents:
            sessions.append(uow.connection.execute("SELECT p.session_id FROM execution_operations p JOIN execution_domain_deliveries m USING(server_id,executor_id,operation_id) WHERE m.domain_operation_id=? AND p.action='turn.submit'",
                (parent['operation_id'],)).fetchone()[0])
            child = uow.connection.execute('SELECT c.* FROM delivery_outbox c JOIN runtime_results r ON r.result_id=c.source_result_id WHERE r.operation_id=?',
                (parent['operation_id'],)).fetchone()
            assert child['recipient_agent_id'] == 'caller'
            assert child['root_operation_id'] == parent['root_operation_id']
            assert uow.connection.execute('SELECT generated_messages,admitted_executions FROM runtime_causal_roots WHERE root_operation_id=?',
                (parent['root_operation_id'],)).fetchone()[:] == (1, 2)
        assert len(set(sessions)) == 2


def test_self_relay_is_blocked_without_another_native_turn(relay_pair, monkeypatch):
    from test_canonical_result_publication import wait_result
    setup, _, _, peers, _ = relay_pair
    assert send(setup, monkeypatch, target='caller')['ok']
    # The canonical message boundary rejects generated self-addressed output
    # before relay admission, retaining the private captured native result.
    row = wait_result(setup, 'BLOCKED')
    assert row['publication_reason'] == 'PERMISSION_DENIED'
    assert row['relay_state'] == 'NOT_REQUESTED' and row['output_text'] == 'Bounded reply'
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
    assert sum(len(peer.sent) for peer in peers) == 1


def test_repeated_publication_does_not_charge_or_dispatch_again(relay_pair, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from okto_nexus.adapters.inbound.mcp.tools.messages import build_service
    setup, _, _, peers, _ = relay_pair
    setup[0].config.max_relay_depth = 1
    # A saturated Windows CI runner can exhaust the SQLite writer gate before
    # BEGIN IMMEDIATE. That typed error proves this send was not admitted; retry
    # only that exact pre-transaction refusal, never an uncertain result.
    deadline = time.monotonic() + 20
    while True:
        try:
            sent = send(setup, monkeypatch)
            break
        except AssertionError as exc:
            try:
                error = json.loads(str(exc)).get('error')
            except (TypeError, ValueError):
                raise exc
            if (error != dict(code='DB_ERROR',
                    message='SQLite writer admission timed out. Retry the transaction.')
                    or time.monotonic() >= deadline):
                raise
            time.sleep(.05)
    assert sent['ok'], sent
    rows = results(setup, 2, timeout=60)
    messages = build_service(setup[0])
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        bound = messages._runtime_results.row(uow, rows[0]['result_id'])
    with ThreadPoolExecutor(max_workers=8) as pool:
        replies = list(pool.map(lambda _: messages.create_message(
            **messages._runtime_results.arguments(bound), _runtime_result_id=bound['result_id']), range(8)))
    assert {r['message_id'] for r in replies} == {bound['publication_message_id']}
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 2
        assert uow.connection.execute('SELECT generated_messages,admitted_executions FROM runtime_causal_roots').fetchone()[:] == (1, 2)
    assert sum(len(peer.sent) for peer in peers) == 2


def test_source_revocation_after_publication_prevents_child_native_dispatch(relay_pair, monkeypatch):
    from okto_nexus.application.runtime_results import RuntimeResultService
    setup, first, _, peers, _ = relay_pair
    finish = RuntimeResultService.finish
    def revoke(uow, **kwargs):
        finish(uow, **kwargs)
        uow.connection.execute('UPDATE agent_endpoints SET enabled=0,revision=revision+1 WHERE endpoint_id=?', (first['endpoint_id'],))
    monkeypatch.setattr(RuntimeResultService, 'finish', staticmethod(revoke))
    assert send(setup, monkeypatch)['ok']
    deadline = time.monotonic() + 15
    while True:
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            child = uow.connection.execute('SELECT * FROM delivery_outbox WHERE source_result_id IS NOT NULL').fetchone()
            if child and child['status'] == 'REJECTED':
                assert uow.connection.execute('SELECT COUNT(*) FROM runtime_results').fetchone()[0] == 1
                break
        assert time.monotonic() < deadline, dict(child) if child else None
        time.sleep(.02)
    assert sum(len(peer.sent) for peer in peers) == 1


def test_interleaved_roots_share_sessions_without_sharing_budgets(relay_pair, monkeypatch):
    setup, _, _, peers, _ = relay_pair
    setup[0].config.max_relay_depth = 1
    entries = [send(setup, monkeypatch), send(setup, monkeypatch)]
    assert all(e['ok'] for e in entries), entries
    rows = results(setup, 4)
    assert sum(r['relay_state'] == 'BLOCKED' for r in rows) == 2
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        roots = uow.connection.execute('SELECT generated_messages,admitted_executions FROM runtime_causal_roots').fetchall()
        assert [tuple(r) for r in roots] == [(1, 2), (1, 2)]
        assert uow.connection.execute("SELECT COUNT(DISTINCT session_id) FROM execution_operations WHERE action='turn.submit'").fetchone()[0] == 2
        for entry in entries:
            parent = uow.connection.execute('SELECT * FROM delivery_outbox WHERE message_id=?', (entry['data']['message_id'],)).fetchone()
            child = uow.connection.execute('SELECT c.*, r.publication_message_id FROM delivery_outbox c JOIN runtime_results r ON r.result_id=c.source_result_id WHERE r.operation_id=?', (parent['operation_id'],)).fetchone()
            assert child['root_operation_id'] == parent['root_operation_id']
            assert child['message_id'] == child['publication_message_id']
            assert uow.connection.execute('SELECT parent_message_id FROM messages WHERE message_id=?', (child['message_id'],)).fetchone()[0] == entry['data']['message_id']
    assert sum(len(peer.sent) for peer in peers) == 4


@pytest.mark.parametrize('decision', ['approve', 'reject'])
def test_relay_waits_for_canonical_human_approval(relay_pair, monkeypatch, decision):
    from test_governance import _attach, _rule
    from test_canonical_result_publication import wait_result
    setup, _, _, peers, _ = relay_pair
    deps, _, client, headers, *_ = setup
    deps.config.feature_hitl = True
    deps.config.max_relay_depth = 1
    _attach(deps, 'subject', governance=[_rule('message_create', 'require_approval')])
    assert send(setup, monkeypatch)['ok']
    pending = wait_result(setup, 'PENDING_APPROVAL')
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
    response = client.post(f"/api/v1/approvals/{pending['publication_approval_id']}/decision",
        headers=headers['operator'], json={'decision': decision})
    assert response.status_code == 200, response.text
    if decision == 'approve':
        assert results(setup, 2)[0]['relay_state'] == 'ENQUEUED'
        assert sum(len(peer.sent) for peer in peers) == 2
    else:
        wait_result(setup, 'BLOCKED')
        with deps.connection_factory.unit_of_work(write=False) as uow:
            assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
        assert sum(len(peer.sent) for peer in peers) == 1


def settled(setup, state, *, timeout=15):
    """Wait for one result row whose relay decision is final and return it."""
    from test_agent_recovery_isolation import eventually
    box = []
    def done():
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            rows = [dict(r) for r in uow.connection.execute('SELECT * FROM runtime_results')]
        box[:] = rows
        return len(rows) == 1 and rows[0]['relay_state'] == state
    eventually(done, seconds=timeout)
    return box[0]


def test_new_r4_endpoint_stores_relay_results(connected_local):
    setup, binding, _ = connected_local
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        config = json.loads(uow.connection.execute('SELECT public_config FROM agent_endpoints WHERE endpoint_id=?',
            (binding['endpoint_id'],)).fetchone()[0])
    assert config.get('relay_results') is True and config.get('alias')


def test_operator_flips_relay_on_existing_endpoint_and_keeps_identity(connected_local):
    setup, binding, _ = connected_local
    deps, _, client, headers, *_ = setup
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute('UPDATE agent_endpoints SET public_config=json_remove(public_config,\'$.relay_results\') WHERE endpoint_id=?',
            (binding['endpoint_id'],))
        before = dict(uow.connection.execute('SELECT revision,public_config FROM agent_endpoints WHERE endpoint_id=?',
            (binding['endpoint_id'],)).fetchone())
    assert 'relay_results' not in json.loads(before['public_config'])
    changed = client.patch('/api/v1/harness/endpoints/' + binding['endpoint_id'], headers=headers['operator'],
        json=dict(expected_revision=before['revision'], public_config=dict(relay_results=True)))
    assert changed.status_code == 200, changed.text
    with deps.connection_factory.unit_of_work(write=False) as uow:
        after = json.loads(uow.connection.execute('SELECT public_config FROM agent_endpoints WHERE endpoint_id=?',
            (binding['endpoint_id'],)).fetchone()[0])
    assert after['relay_results'] is True and after['alias'] == json.loads(before['public_config'])['alias']


def test_relay_flip_reports_revoked_grants_and_reissue_keeps_open_working(connected_local):
    """#94: an edit retires consent and says so; reissue_grants re-arms in the same call."""
    from test_embedded_dispatch import admit, wait_receipt
    setup, binding, native = connected_local
    deps, _, client, headers, *_ = setup
    path = '/api/v1/harness/endpoints/' + binding['endpoint_id']
    def grants():
        with deps.connection_factory.unit_of_work(write=False) as uow:
            return [dict(r) for r in uow.connection.execute('SELECT * FROM runtime_execution_grants '
                'WHERE endpoint_id=? AND revoked_at IS NULL ORDER BY grant_id', (binding['endpoint_id'],))]
    def revision():
        with deps.connection_factory.unit_of_work(write=False) as uow:
            return uow.connection.execute('SELECT revision FROM agent_endpoints WHERE endpoint_id=?',
                (binding['endpoint_id'],)).fetchone()[0]
    before = grants()
    assert before
    reissued = client.patch(path, headers=headers['operator'],
        json=dict(expected_revision=revision(), public_config=dict(relay_results=False), reissue_grants=True))
    assert reissued.status_code == 200, reissued.text
    data = reissued.json()['data']
    assert data['public_config']['relay_results'] is False
    assert data['grants_revoked'] == data['grants_reissued'] == len(before)
    after = grants()
    keep = ('actor_agent_id', 'credential_binding', 'represented_agent_id', 'workspace_id', 'actions',
            'expires_at', 'no_expiry', 'max_executions', 'unlimited_actions', 'used_executions', 'profile_revision')
    assert [{k: g[k] for k in keep} for g in after] == [{k: g[k] for k in keep} for g in before]
    assert not {g['grant_id'] for g in after} & {g['grant_id'] for g in before}
    opened = admit(setup, binding, 'relay-reissue-open', 'runtime.start', new_session=True)
    wait_receipt(setup, opened)
    assert native.opens == 1
    plain = client.patch(path, headers=headers['operator'],
        json=dict(expected_revision=revision(), public_config=dict(relay_results=True)))
    assert plain.status_code == 200, plain.text
    assert plain.json()['data']['grants_revoked'] == len(before) and plain.json()['data']['grants_reissued'] == 0
    assert grants() == []


def test_reply_with_relay_on_enqueues_one_operation_for_the_sender(relay_pair, monkeypatch):
    setup, _, _, peers, _ = relay_pair
    setup[0].config.max_relay_depth = 1
    assert send(setup, monkeypatch)['ok']
    rows = results(setup, 2)
    assert rows[0]['relay_state'] == 'ENQUEUED'
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        ops = [r[0] for r in uow.connection.execute('SELECT recipient_agent_id FROM delivery_outbox ORDER BY created_at')]
    assert ops == ['subject', 'caller']


def publication_status(setup, row):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return [tuple(r) for r in uow.connection.execute(
            'SELECT recipient_agent_id,status,read_at IS NOT NULL FROM message_deliveries WHERE message_id=?',
            (row['publication_message_id'],))]


@pytest.mark.parametrize('output', ['NO_REPLY nothing to add', 'Work is done.\n\nNO_REPLY\n'])
def test_no_reply_marker_skips_relay_and_keeps_the_message(relay_pair, monkeypatch, output):
    setup, _, _, peers, factory = relay_pair
    factory.output = output
    assert send(setup, monkeypatch)['ok']
    row = settled(setup, 'SKIPPED_NO_REPLY')
    assert row['publication_state'] == 'PUBLISHED' and row['publication_message_id']
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
        assert uow.connection.execute('SELECT body FROM messages WHERE message_id=?',
            (row['publication_message_id'],)).fetchone()[0].strip() == output.strip()
    assert row['relay_reason']
    # The answer stays in the history of the sender, but it asks for no attention (#99).
    assert publication_status(setup, row) == [('caller', 'read', 1)]


@pytest.mark.parametrize('output,status', [('NO_REPLY', 'read'), ('The answer', 'unread')])
def test_without_a_relay_only_a_real_answer_is_unread(relay_pair, monkeypatch, output, status):
    setup, *_, factory = relay_pair
    factory.output = output
    with setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET public_config=?", (json.dumps(dict(relay_results=False)),))
    assert send(setup, monkeypatch)['ok']
    from test_agent_recovery_isolation import eventually
    def published():
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            row = uow.connection.execute("SELECT publication_message_id FROM runtime_results "
                                         "WHERE publication_state='PUBLISHED'").fetchone()
        return bool(row) and publication_status(setup, row)[0][1] == status
    eventually(published)


def test_turn_that_answers_a_lifecycle_notice_is_not_relayed(relay_pair, monkeypatch):
    """The notice names a sender, but the server wrote it. The plain answer is stored only (#92)."""
    setup, _, _, peers, factory = relay_pair
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    setup[2].headers['host'] = '127.0.0.1:8000'
    notice = json.dumps({'kind': 'handoff.claimant_silent', 'handoff_id': 'hof_notice'})
    out = tool(setup[2], setup[3]['caller']['Authorization'].removeprefix('Bearer '), 'message_create',
        dict(project_root=str(setup[-1]), from_agent_id='caller', subject='handoff hof_notice claimant silent',
             body=notice, target=dict(strategy='direct', agent_id='subject')))
    assert out['ok'], out
    row = settled(setup, 'SKIPPED_SYSTEM_NOTICE')
    assert row['relay_reason'] == 'The turn answered a system notice.'
    assert row['publication_state'] == 'PUBLISHED'
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        # Only the notice delivery exists. No new turn goes to the named sender.
        assert [r[0] for r in uow.connection.execute('SELECT recipient_agent_id FROM delivery_outbox')] == ['subject']
        assert uow.connection.execute('SELECT COUNT(*) FROM runtime_relay_decisions').fetchone()[0] == 0
    assert publication_status(setup, row) == [('caller', 'read', 1)]


def test_verifier_reply_is_relayed_despite_automatic_completion_notice(relay_pair, monkeypatch):
    from test_agent_recovery_isolation import eventually
    from test_canonical_handoff_regressions import call
    setup, _, _, _, factory = relay_pair
    setup[0].config.feature_verification = True
    setup[0].config.max_relay_depth = 1
    setup[3]['worker'] = create_agent(setup, 'worker')[3]['subject']
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    setup[2].headers['host'] = '127.0.0.1:8000'
    created = call(relay_pair, 'handoff_create', from_agent_id='caller', visibility='public',
        target={'strategy': 'direct', 'agent_id': 'worker'}, acceptance_criteria=['works'],
        verify_by={'kind': 'agent', 'agent_id': 'subject'})
    assert created['ok'], created
    hid = created['data']['handoff_id']
    assert call(relay_pair, 'handoff_claim', actor='worker', agent_id='worker', handoff_id=hid)['ok']
    assert call(relay_pair, 'handoff_complete', actor='worker', agent_id='worker', handoff_id=hid, result='done')['ok']

    def verify():
        factory.before_result = None
        out = call(relay_pair, 'handoff_verify', actor='subject', agent_id='subject', handoff_id=hid, verdict='pass')
        assert out['ok'] and out['data']['notified'], out
    factory.before_result = verify
    assert send(setup, monkeypatch)['ok']

    # The notice and the verdict can reach the caller in either order.
    def decisions():
        with setup[0].connection_factory.unit_of_work(write=False) as uow:
            return sorted(tuple(r) for r in uow.connection.execute(
                'SELECT o.recipient_agent_id, r.relay_state, o.source_result_id IS NOT NULL '
                'FROM runtime_results r JOIN delivery_outbox o USING(operation_id)'))
    eventually(lambda: decisions() == [
        ('caller', 'BLOCKED', True), ('caller', 'SKIPPED_SYSTEM_NOTICE', False), ('subject', 'ENQUEUED', False)], 25)


@pytest.mark.parametrize('body', ['answer', '{"answer": "ok"}', 'See message.read_receipt'])
def test_explicit_message_create_to_sender_skips_relay(relay_pair, monkeypatch, body):
    setup, _, _, peers, factory = relay_pair
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    def reply_directly():
        out = tool(setup[2], setup[3]['subject']['Authorization'].removeprefix('Bearer '), 'message_create',
            dict(project_root=str(setup[-1]), from_agent_id='subject', subject='Direct answer', body=body,
                 no_reply=True, target=dict(strategy='direct', agent_id='caller')))
        assert out['ok'], out
    factory.before_result = reply_directly
    assert send(setup, monkeypatch)['ok']
    row = settled(setup, 'SKIPPED_EXPLICIT_REPLY')
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT COUNT(*) FROM delivery_outbox').fetchone()[0] == 1
    assert row['publication_state'] == 'PUBLISHED'


def test_blocked_chain_is_visible_in_the_api(relay_pair, monkeypatch):
    setup, _, _, peers, _ = relay_pair
    assert send(setup, monkeypatch)['ok']
    results(setup, 3)
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        ids = [r[0] for r in uow.connection.execute(
            "SELECT publication_message_id FROM runtime_results WHERE relay_state='BLOCKED'")]
    response = setup[2].get('/api/v1/messages', headers=setup[3]['operator'], params=dict(page_size=100))
    assert response.status_code == 200, response.text
    body = json.dumps(response.json())
    assert '"relay_state":"BLOCKED"' in body.replace(' ', '')
    assert all(i in body for i in ids)
