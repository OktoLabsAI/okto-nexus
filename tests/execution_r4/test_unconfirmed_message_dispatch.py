"""The person sends a message again that an agent with a connection pulled and did not confirm."""
import json
import time

import pytest

from test_harness_canonical import qualified_bridge
from test_embedded_dispatch import local_setup, qualified_contract, wait_receipt
from test_canonical_delivery import connected_local, enable, send
from test_canonical_relay import relay_pair
from test_canonical_relay import send as caller_sends

from okto_nexus.application import runtime_recovery
from okto_nexus.errors import ErrorCode, OktoNexusError

LONG_AGO = '2026-01-01T00:00:00.000000Z'


@pytest.fixture
def payloads(monkeypatch):
    from test_vertical_inventory import _Native
    found, original = [], _Native.send

    async def capture(peer, verb, payload, operation_id, **kwargs):
        found.append(str(payload))
        return await original(peer, verb, payload, operation_id, **kwargs)
    monkeypatch.setattr(_Native, 'send', capture)
    return found


def rows(setup, sql):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return [tuple(row) for row in uow.connection.execute(sql)]


def change(setup, *statements):
    with setup[0].connection_factory.unit_of_work() as uow:
        for statement in statements:
            uow.connection.execute(statement)


PARK = "UPDATE message_deliveries SET status='parked',attempts=5,consumer_kind='pull'"


def in_the_inbox(setup, binding, monkeypatch):
    """The connection was off when the message came, so the agent pulls it."""
    enable(setup, binding)
    change(setup, 'UPDATE agent_endpoints SET enabled=0')
    assert send(setup, monkeypatch)['ok']
    change(setup, 'UPDATE agent_endpoints SET enabled=1')
    assert rows(setup, 'SELECT status,consumer_kind FROM message_deliveries') == [('unread', None)]


def notices(setup, kind='delivery_parked'):
    answer = setup[2].get('/api/v1/attention', params={'kind': kind}, headers=setup[3]['operator'])
    assert answer.status_code == 200, answer.text
    return answer.json()['data']['items']


def send_again(setup):
    notice, = notices(setup)
    return setup[2].post(f"/api/v1/attention/{notice['attention_id']}/delivery", headers=setup[3]['operator'],
                         json={'action': 'send_again', 'source_revision': notice['source_revision']})


def submitted(setup):
    """The one turn that the connection of the agent got."""
    until = time.monotonic() + 20
    while not (found := rows(setup, "SELECT operation_id FROM execution_operations WHERE action='turn.submit'")):
        assert time.monotonic() < until, rows(setup, 'SELECT status,reason FROM runtime_pending_deliveries')
        time.sleep(.05)
    [(operation,)] = found
    wait_receipt(setup, dict(operation_id=operation))


@pytest.mark.parametrize('chain', ['used up', 'too long', 'none', 'reply without one'])
def test_the_connection_gets_it_once(connected_local, monkeypatch, payloads, chain):
    setup, binding, native = connected_local
    in_the_inbox(setup, binding, monkeypatch)
    # Five leases take longer than a chain may last, and an old queue entry can have failed.
    change(setup, PARK, *{
        'used up': ["UPDATE runtime_causal_roots SET deadline='%s',admitted_executions=max_executions" % LONG_AGO],
        'too long': ['UPDATE runtime_message_causality SET hop_count=99'],
        'none': ['DELETE FROM runtime_message_causality'],
        'reply without one': ['DELETE FROM runtime_message_causality',
            "INSERT INTO messages(message_id,workspace_id,from_agent_id,body,created_at) SELECT 'older',workspace_id,'subject','x',created_at FROM messages",
            "UPDATE messages SET parent_message_id='older' WHERE message_id<>'older'"],
    }[chain], "INSERT INTO runtime_pending_deliveries(delivery_id,context_json,authorization_revision,created_at,status,reason) "
        "SELECT delivery_id,'{}','old',created_at,'attention','PERMISSION_DENIED' FROM message_deliveries")
    before = rows(setup, 'SELECT * FROM messages')
    answer = send_again(setup)
    assert answer.status_code == 200, answer.text
    submitted(setup)
    assert native.opens == 1 and len(native.native.sent) == 1 and 'Please review this message.' in str(payloads)
    assert rows(setup, 'SELECT d.consumer_kind,o.actor_agent_id FROM message_deliveries d JOIN delivery_outbox o USING(delivery_id)') \
        == [('push', 'operator')]
    assert rows(setup, 'SELECT * FROM messages') == before
    assert notices(setup) == [] and notices(setup, 'runtime_recovery_attention') == []


def test_a_computer_that_is_away_gets_it_later(connected_local, monkeypatch, payloads):
    from okto_nexus.application.runtime_delivery import RuntimeDeliveryPlanner
    setup, binding, native = connected_local
    in_the_inbox(setup, binding, monkeypatch)
    change(setup, PARK, "INSERT INTO runtime_pending_deliveries(delivery_id,context_json,authorization_revision,created_at,status) "
           "SELECT delivery_id,'{}','old',created_at,'resolved' FROM message_deliveries")
    with monkeypatch.context() as away:
        def offline(*_, **__):
            raise OktoNexusError(ErrorCode.CONFLICT, 'The computer is offline.', {'blockers': ['executor_offline']})
        away.setattr(RuntimeDeliveryPlanner, 'candidates', offline)
        assert send_again(setup).status_code == 200
        assert rows(setup, 'SELECT status FROM runtime_pending_deliveries') == [('waiting',)] and not payloads
    submitted(setup)
    assert len(native.native.sent) == 1


def test_without_a_connection_its_limit_does_not_count(connected_local, monkeypatch, payloads):
    """A connection takes so many new messages in a minute. An agent that pulls its messages has no such limit."""
    setup, binding, _ = connected_local
    in_the_inbox(setup, binding, monkeypatch)
    change(setup, PARK, 'UPDATE agent_endpoints SET enabled=0', 'DELETE FROM runtime_message_causality', 'DELETE FROM runtime_causal_roots')
    answer = send_again(setup)
    assert answer.status_code == 200, answer.text
    assert rows(setup, 'SELECT * FROM runtime_causal_roots') == [] and not payloads
    assert rows(setup, 'SELECT status FROM message_deliveries') == [('unread',)]


@pytest.mark.parametrize('code, status, words', [('CONFLICT', 422, 'Advanced > Managed connections'),
    ('PERMISSION_DENIED', 422, 'does not accept the message now'), ('QUOTA_EXCEEDED', 429, 'Try again in a minute')])
def test_a_refusal_keeps_the_notice(connected_local, monkeypatch, payloads, code, status, words):
    """A 404 or 409 would say that it is settled, and a 403 that the person may not see it."""
    setup, binding, _ = connected_local
    from okto_nexus.application.runtime_delivery import RuntimeDeliveryPlanner
    in_the_inbox(setup, binding, monkeypatch)
    change(setup, PARK)

    def refuse(*_, **__):
        raise OktoNexusError(ErrorCode(code), 'AMBIGUOUS_BINDING', {})
    monkeypatch.setattr(RuntimeDeliveryPlanner, 'enqueue', refuse)
    before = rows(setup, 'SELECT * FROM message_deliveries'), rows(setup, 'SELECT max(event_id) FROM events')
    answer = send_again(setup)
    error = answer.json()['error']
    assert answer.status_code == status and words in error['message'] and 'AMBIGUOUS_BINDING' not in error['message']
    assert error['details'] == {'reason': 'DELIVERY_REFUSED', 'cause': 'AMBIGUOUS_BINDING'}
    assert (rows(setup, 'SELECT * FROM message_deliveries'), rows(setup, 'SELECT max(event_id) FROM events')) == before
    assert len(notices(setup)) == 1 and not payloads


def waits_in_the_inbox(setup, turns):
    """Only the inbox and the event tell the agent of it, as when it was new."""
    time.sleep(.5)
    assert rows(setup, "SELECT status,attempts,consumer_kind FROM message_deliveries WHERE status<>'read'") == [('unread', 0, None)]
    assert len(rows(setup, "SELECT 1 FROM execution_operations WHERE action='turn.submit'")) == turns
    assert rows(setup, 'SELECT 1 FROM runtime_pending_deliveries') == [] and notices(setup) == []


@pytest.mark.parametrize('what', ['final message', 'notice of Nexus'])
def test_a_message_that_starts_no_turn_starts_none_later(connected_local, monkeypatch, what):
    setup, binding, _ = connected_local
    if what == 'final message':
        enable(setup, binding)
        assert send(setup, monkeypatch, no_reply=True)['ok']
    else:
        in_the_inbox(setup, binding, monkeypatch)
        change(setup, 'DELETE FROM runtime_message_causality', 'PRAGMA defer_foreign_keys=ON',
               "UPDATE messages SET message_id='msg_chain_limit_1'", "UPDATE message_deliveries SET message_id='msg_chain_limit_1'")
    for _ in range(2):  # The event of the second time says it too.
        change(setup, PARK)
        assert send_again(setup).status_code == 200
        waits_in_the_inbox(setup, turns=0)
    payload = json.loads(rows(setup, "SELECT payload FROM events WHERE type='message.created' ORDER BY event_id DESC LIMIT 1")[0][0])
    assert payload['sent_again'] is True and payload.get('no_reply') is (True if what == 'final message' else None)


def test_the_result_of_a_turn_starts_none_later(relay_pair, monkeypatch):
    setup, first, *_ = relay_pair
    change(setup, "UPDATE agent_endpoints SET public_config='{}'")  # It goes to the inbox of the agent that asked.
    assert caller_sends(setup, monkeypatch)['ok']
    until = time.monotonic() + 20
    while not rows(setup, 'SELECT 1 FROM runtime_results WHERE publication_message_id IS NOT NULL'):
        assert time.monotonic() < until
        time.sleep(.05)
    change(setup, PARK + " WHERE message_id=(SELECT publication_message_id FROM runtime_results)")
    assert send_again(setup).status_code == 200
    time.sleep(.5)
    assert len(rows(setup, "SELECT 1 FROM execution_operations WHERE action='turn.submit'")) == 1
    assert rows(setup, "SELECT status,consumer_kind FROM message_deliveries WHERE recipient_agent_id='caller' "
                "AND message_id=(SELECT publication_message_id FROM runtime_results)") == [('unread', None)]


def test_a_message_that_came_back_from_a_connection_stays_in_the_inbox(connected_local, monkeypatch, payloads):
    setup, binding, native = connected_local
    enable(setup, binding)
    assert send(setup, monkeypatch)['ok']
    submitted(setup)
    change(setup, PARK + ',consumer_operation_id=NULL')  # Released to the inbox, and pulled there.
    assert send_again(setup).status_code == 200
    assert rows(setup, 'SELECT status,attempts,consumer_kind FROM message_deliveries') == [('unread', 0, None)]
    assert len(native.native.sent) == 1 and len(rows(setup, 'SELECT 1 FROM delivery_outbox')) == 1


@pytest.mark.parametrize('open_handoff', [True, False])
def test_a_handoff_notice_goes_through_its_own_queue(connected_local, monkeypatch, payloads, open_handoff):
    drain = runtime_recovery.drain_pending
    monkeypatch.setattr(runtime_recovery, 'drain_pending', lambda deps: None)
    setup, binding, native = connected_local
    deps, _, client, headers, *_, root = setup
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1]))
    from test_pr34_remediation import tool
    enable(setup, binding)
    client.headers['host'] = '127.0.0.1:8000'
    created = tool(client, headers['operator']['Authorization'].removeprefix('Bearer '), 'handoff_create',
        dict(project_root=str(root), from_agent_id='operator', target=dict(strategy='direct', agent_id='subject'),
             visibility='eligible', payload='Work after claim'))
    assert created['ok'], created
    # The agent pulled the notice by itself, so the queue let it go.
    change(setup, PARK, "UPDATE runtime_pending_deliveries SET status='resolved',attempts=3,reason='Already claimed or processed'")
    if not open_handoff:
        change(setup, "UPDATE handoffs SET status='CANCELLED'")
    assert send_again(setup).status_code == 200
    drain(deps)
    assert notices(setup) == [] and notices(setup, 'runtime_recovery_attention') == []
    if open_handoff:
        submitted(setup)
        assert len(native.native.sent) == 1 and created['data']['handoff_id'] in str(payloads)
        assert json.loads(rows(setup, 'SELECT envelope FROM delivery_outbox')[0][0])['recipient_agent_id'] == 'subject'
    else:
        assert rows(setup, 'SELECT status,consumer_kind FROM message_deliveries') == [('unread', None)] and not payloads
