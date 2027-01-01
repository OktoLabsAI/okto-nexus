"""Work that meets a Connector while an answer is still on its way.

Nexus knows something when it stored it. The Connector knows it one reply later.
"""
import asyncio
import json
from pathlib import Path

import pytest

from okto_nexus.domain.base import iso_plus
from test_binding_operator import onboarding
from test_handoff_executor_selection import bind, running_pair
from test_one_shot_runtime import query
from test_runtime_policy_defaults import save

pytestmark = pytest.mark.parametrize('onboarding', ['connector-configured'], indirect=True)


@pytest.fixture
def remote(onboarding, tmp_path, monkeypatch):
    from okto_nexus_connector.storage.state_store import StateStore
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    deps, client, headers, proposal = onboarding
    binding = bind(client, headers, proposal, 'slow-link')
    setup = deps, client.app, client, headers
    assert save(setup, agent='subject', session_policy='per_sender').status_code == 200
    response = client.post('/api/v1/harness/grants', headers=headers['operator'], json=dict(
        actor_agent_id='subject', endpoint_id=binding['endpoint_id'], actions=['open', 'send', 'close'],
        max_executions=100, expires_at=iso_plus(deps.clock.now_iso(), 600)))
    assert response.status_code == 200, response.text
    client.headers['host'] = '127.0.0.1:8000'
    records = [(binding, StateStore(tmp_path / 'connector-state.json'), tmp_path / 'remote-only' / 'codex.exe',
                tmp_path / 'remote-workspace', 'connector', 'register')]

    def send(body, sender='other'):
        key = headers[sender]['Authorization'].removeprefix('Bearer ')
        return tool(client, key, 'message_create', dict(workspace_id=binding['workspace_id'], from_agent_id=sender,
            target=dict(strategy='direct', agent_id='subject'), subject='Hello', body=body))

    def pair(**slow):
        return running_pair(onboarding, records, tmp_path, slow=slow)

    return setup, pair, send


async def reconnect(setup, command):
    """Return as soon as Nexus accepts the new connection, before the Connector is ready."""
    before = (await command(0, 'status'))['generation']
    await command(0, 'disconnect')
    async with asyncio.timeout(30):
        while not query(setup, "SELECT 1 FROM execution_executors WHERE kind='remote' "
                        "AND control_state='CONTROL_READY' AND generation>?", (before,)):
            await asyncio.sleep(.01)


async def delivered(setup):
    async with asyncio.timeout(40):
        while not query(setup, "SELECT 1 FROM execution_receipts r JOIN execution_operations o "
                        "USING(server_id,executor_id,operation_id) WHERE o.action='turn.submit' AND r.stage='SUBMITTED'"):
            await asyncio.sleep(.05)
    # The first attempt did it: nothing was refused on the way.
    assert not [tuple(row) for row in query(setup, 'SELECT error_code FROM execution_receipts WHERE error_code IS NOT NULL')]
    assert not [tuple(row) for row in query(setup, 'SELECT last_error FROM execution_dispatch_outbox WHERE last_error IS NOT NULL')]


@pytest.mark.parametrize('slow', [
    dict(publish_inventory=1.0), dict(request_r4_binding_ticket=1.0), dict(discover=1.5)], ids=lambda slow: next(iter(slow)))
def test_message_to_a_computer_that_just_came_back_is_delivered(remote, slow):
    setup, pair, send = remote

    async def run():
        async with pair(**slow) as command:
            await reconnect(setup, command)
            made = await asyncio.to_thread(send, 'Work for a returning computer')
            assert made['ok'], made
            await delivered(setup)
    asyncio.run(run())


async def not_observed_yet(setup):
    """The returning Connector told Nexus that it did not look at its harnesses yet."""
    async with asyncio.timeout(30):
        while True:
            rows = query(setup, "SELECT s.canonical_projection FROM execution_inventory_current c "
                "JOIN execution_inventory_snapshots s USING(server_id,executor_id,publication_sequence) "
                "JOIN execution_executors e ON e.executor_id=c.executor_id "
                "AND e.owner_instance_id=s.producer_instance_id WHERE e.kind='remote'")
            if rows and any(item['adapter_id'] == 'codex_app_server' and item['state'] == 'PENDING'
                            for item in json.loads(rows[0][0])['observations']):
                return
            await asyncio.sleep(.01)


def test_message_waits_while_the_returning_computer_looks_for_its_harness(remote):
    setup, pair, send = remote

    async def run():
        async with pair(discover=2.0) as command:
            await reconnect(setup, command)
            await not_observed_yet(setup)
            made = await asyncio.to_thread(send, 'Work for a computer that looks for its harness')
            assert made['ok'], made
            assert [tuple(row) for row in query(setup, 'SELECT status FROM runtime_pending_deliveries')] == [('waiting',)]
            assert not query(setup, 'SELECT 1 FROM delivery_outbox')
            await delivered(setup)
    asyncio.run(run())


def test_computer_that_returns_without_the_harness_gets_no_work(remote):
    setup, pair, send = remote

    async def run():
        async with pair(discover=2.0) as command:
            await command(0, 'remove_harness')
            await reconnect(setup, command)
            await not_observed_yet(setup)
            made = await asyncio.to_thread(send, 'Work for a harness that is gone')
            assert made['ok'], made
            async with asyncio.timeout(30):
                while [tuple(row) for row in query(setup, 'SELECT status FROM runtime_pending_deliveries')] == [('waiting',)]:
                    await asyncio.sleep(.05)
            assert [row[0] for row in query(setup, 'SELECT status FROM runtime_pending_deliveries')] == ['attention']
            refused = await asyncio.to_thread(send, 'More work for a harness that is gone')
            assert not refused['ok'] and 'inventory_not_fresh' not in refused['error']['details']['blockers'], refused
            assert not query(setup, 'SELECT 1 FROM delivery_outbox') and not query(setup, 'SELECT 1 FROM execution_operations')
            assert (await command(0, 'status'))['opens'] == 0
    asyncio.run(run())


@pytest.mark.parametrize('slow', [{}, dict(publish_operation_receipt=1.0)], ids=['prompt', 'slow'])
def test_place_of_a_closed_session_takes_the_next_message(remote, slow):
    """This computer has one place, and the connection stays the same."""
    setup, pair, send = remote
    _, _, client, headers = setup

    async def run():
        async with pair(**slow) as command:
            before = await command(0, 'status')
            assert (await asyncio.to_thread(send, 'First'))['ok']
            await delivered(setup)
            session = dict(query(setup, 'SELECT session_id,binding_id,workspace_binding_id FROM execution_sessions')[0])
            resolved = client.post('/v1/runtime/intents:resolve', headers=headers['subject'], json=dict(
                client_intent_id='close-first', intent='runtime.close', **session)).json()
            assert resolved['can_submit'], resolved
            response = client.post('/v1/runtime/operations', headers=headers['subject'], json={
                key: resolved[key] for key in ('client_intent_id', 'operation_id', 'resolution_revision', 'intent_hash')})
            assert response.status_code == 202, response.text
            async with asyncio.timeout(30):
                while not query(setup, "SELECT 1 FROM execution_receipts WHERE operation_id=? AND stage='SUCCEEDED'",
                                (resolved['operation_id'],)):
                    await asyncio.sleep(.01)
            made = await asyncio.to_thread(send, 'Second', 'operator')
            assert made['ok'], made
            async with asyncio.timeout(30):
                while len(query(setup, "SELECT 1 FROM execution_receipts r JOIN execution_operations o USING"
                        "(server_id,executor_id,operation_id) WHERE o.action='turn.submit' AND r.stage='SUBMITTED'")) < 2:
                    state = await command(0, 'status')
                    assert state['generation'] == before['generation'], state
                    await asyncio.sleep(.05)
            state = await command(0, 'status')
            assert state['opens'] == state['sends'] == 2 and state['ready']
    asyncio.run(run())
