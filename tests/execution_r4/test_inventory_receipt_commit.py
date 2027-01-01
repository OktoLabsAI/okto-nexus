"""A stored inventory and its receipt appear together, before the event loop has the result."""
from dataclasses import replace
from pathlib import Path
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from nexus_connector_core import build_executor_inventory_snapshot
from nexus_connector_core.discovery import fingerprint

from okto_nexus.adapters.inbound.http import runtime_v1
from okto_nexus.adapters.outbound.sqlite.execution_tickets import issue_execution_ticket
from okto_nexus.bootstrap import embedded_inventory
from test_harness_canonical import qualified_bridge
from test_embedded_dispatch import local_setup, qualified_contract, wait_receipt
from test_canonical_delivery import connected_local, enable, send
from test_canonical_result_publication import current_turn
from test_local_realization import publish as prepare_realization
from test_ns09 import setup_authority, admit


def after_next_commit(monkeypatch, owner, action, *, when=lambda publication: True):
    """Run action in the publication thread, after the commit and before the reply."""
    original, results = owner._publish, []

    def publish(*args):
        publication = original(*args)
        if not results and when(publication):
            results.append(None)
            results[0] = action()
        return publication
    monkeypatch.setattr(owner, '_publish', publish)
    return results


def rows(deps, sql):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return [tuple(row) for row in uow.connection.execute(sql)]


def test_an_updated_installation_that_is_shown_as_fresh_can_be_used_at_once(local_setup, monkeypatch):
    _, app, client, headers, body, candidate, _ = local_setup
    owner, adapter = app.state.embedded_inventory_owner, candidate.adapter_id
    binary = Path(candidate.executable).with_name('codex-next.exe')
    binary.write_bytes(b'Updated technical candidate')
    updated = replace(candidate, executable=str(binary), fingerprint=fingerprint(binary))
    monkeypatch.setattr(embedded_inventory, 'discover_local_candidates', lambda **options: SimpleNamespace(
        candidates=(updated,) if adapter in (options.get('adapter_ids') or (adapter,)) else ()))

    def prepare():
        view = client.get(f'/v1/runtime/executors/{owner.key.executor_id}/inventory', headers=headers['operator']).json()
        shown = next(row for row in view['snapshot']['evidence'] if row['adapter_id'] == adapter)
        return view['adapter_freshness'][adapter], prepare_realization(local_setup, changes=dict(
            candidate_ref=shown['candidate_ref'], inventory_revision=view['snapshot']['inventory_revision']))
    results = after_next_commit(monkeypatch, owner, prepare,
        when=lambda publication: publication.inventory_revision != body['inventory_revision'])
    client.portal.call(owner.refresh)
    (freshness, response), = results
    assert freshness == 'FRESH' and response.status_code == 201, (freshness, response.text)


def test_remote_reply_does_not_wait_for_the_update_notices(tmp_path, monkeypatch):
    """The Connector opens work only after this reply. A late reply ends that work as failed."""
    deps, app, _, _, _, candidate, *_, server_id, executor_id = setup_authority(tmp_path, monkeypatch)
    ticket = issue_execution_ticket(deps.connection_factory, server_id=server_id, executor_id=executor_id,
        binding_id=None, agent_id='registrar').ticket
    original, order = runtime_v1.publish_executor_inventory, []

    def publish(*args, **kwargs):
        publication = original(*args, **kwargs)
        kwargs['on_successions']([{'stable_ref': 'synthetic'}])
        return publication
    monkeypatch.setattr(runtime_v1, 'publish_executor_inventory', publish)
    monkeypatch.setattr(runtime_v1, 'send_installation_notices', lambda _, rows: order.append(rows))

    async def recorded(scope, receive, send):
        async def record(message):
            await send(message)
            if message['type'] == 'http.response.body' and not message.get('more_body'):
                order.append('reply')
        await app(scope, receive, record)
    snapshot = build_executor_inventory_snapshot([candidate], server_id=server_id, executor_id=executor_id,
        producer_instance_id='peer', publication_sequence=2)
    with TestClient(recorded, base_url='https://127.0.0.1:8202') as client:
        response = client.put(f'/v1/runtime/executors/{executor_id}/inventory', json=snapshot,
                              headers={'Authorization': 'Bearer ' + ticket})
    assert response.status_code == 200, response.text
    assert order == ['reply', [{'stable_ref': 'synthetic'}]]


def test_remote_publication_admits_work_before_its_reply(tmp_path, monkeypatch):
    deps, app, _, _, _, candidate, *_, server_id, executor_id = setup_authority(tmp_path, monkeypatch)
    ticket = issue_execution_ticket(deps.connection_factory, server_id=server_id, executor_id=executor_id,
        binding_id=None, agent_id='registrar').ticket
    original, admitted = runtime_v1.publish_executor_inventory, []

    def publish(*args, **kwargs):
        publication = original(*args, **kwargs)
        admitted.append(admit(deps, app))
        return publication
    monkeypatch.setattr(runtime_v1, 'publish_executor_inventory', publish)
    snapshot = build_executor_inventory_snapshot([candidate], server_id=server_id, executor_id=executor_id,
        producer_instance_id='peer', publication_sequence=2)
    with TestClient(app, base_url='https://127.0.0.1:8202') as client:
        with deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE execution_executors SET control_state='CONTROL_READY' "
                                   'WHERE executor_id=?', (executor_id,))
        response = client.put(f'/v1/runtime/executors/{executor_id}/inventory', json=snapshot,
                              headers={'Authorization': 'Bearer ' + ticket})
    assert response.status_code == 200, response.text
    assert response.json()['fresh_for_ms'] > 0 and len(admitted) == 1


def test_message_is_accepted_while_the_inventory_is_published(connected_local, monkeypatch):
    setup, binding, native = connected_local
    _, app, client, *_ = setup
    enable(setup, binding)
    owner = app.state.embedded_inventory_owner
    sent = after_next_commit(monkeypatch, owner, lambda: send(setup, monkeypatch))
    client.portal.call(owner.refresh)
    assert sent[0]['ok'], sent
    wait_receipt(setup, current_turn(setup))
    assert native.opens == 1


@pytest.mark.parametrize('purpose', ['initial', 'renew'])
def test_lease_is_granted_while_the_inventory_is_published(connected_local, monkeypatch, purpose):
    setup, binding, native = connected_local
    deps, app, client, *_ = setup
    enable(setup, binding)
    owner, dispatch = app.state.embedded_inventory_owner, app.state.embedded_dispatch_owner
    if purpose == 'renew':
        assert send(setup, monkeypatch)['ok']
        wait_receipt(setup, current_turn(setup))
    committed, issued, outcomes = threading.Event(), threading.Event(), []

    def hold():
        committed.set()
        return issued.wait(10)
    after_next_commit(monkeypatch, owner, hold)
    issue = dispatch.leases.issue

    def issue_after_commit(request, **kwargs):
        if request['purpose'] != purpose or outcomes:
            return issue(request, **kwargs)
        client.portal.start_task_soon(owner.refresh)
        assert committed.wait(10)
        outcomes.append('refused')
        try:
            frame = issue(request, **kwargs)
            outcomes[0] = 'granted'
            return frame
        finally:
            issued.set()
    monkeypatch.setattr(dispatch.leases, 'issue', issue_after_commit)
    if purpose == 'initial':
        assert send(setup, monkeypatch)['ok']
    else:
        def renew():
            for session in dispatch.sessions.values():
                session['renew_at'] = 0
            dispatch._lease_wake.set()
        client.portal.call(renew)
    assert issued.wait(20)
    assert outcomes == ['granted']
    wait_receipt(setup, current_turn(setup))
    assert rows(deps, 'SELECT status FROM delivery_outbox') == [('ACCEPTED',)]
    assert rows(deps, 'SELECT lifecycle_state,lease_state FROM execution_sessions') == [('READY', 'ACTIVE')]
