"""A delivery that fails is visible to the operator and can be dismissed (#100, #105)."""
from uuid import uuid4

import pytest
from nexus_connector_core import CoreError

from test_agent_recovery_isolation import eventually
from test_harness_canonical import qualified_bridge  # noqa: F401 - pytest fixture
from test_embedded_dispatch import local_setup, qualified_contract  # noqa: F401 - pytest fixtures
from test_canonical_delivery import connected_local, enable, send  # noqa: F401 - pytest fixture

from okto_nexus.adapters.outbound.sqlite.delivery_failures import _block_code
from okto_nexus.domain.delivery_failures import BLOCKING_CODES, describe_failure


def query(setup, sql, *args):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return [dict(row) for row in uow.connection.execute(sql, args)]


def notices(setup):
    return query(setup, "SELECT m.subject,m.body,d.status,d.recipient_agent_id FROM messages m JOIN message_deliveries d "
                        "USING(message_id) WHERE m.message_id LIKE 'msg_delivery_failed_%'")


def agent_row(setup):
    client, headers = setup[2], setup[3]
    items = client.get('/api/v1/agents', headers=headers['operator']).json()['data']['items']
    return next(item for item in items if item['agent_id'] == 'subject')


@pytest.fixture
def drifted(connected_local, monkeypatch):
    """The approved folder changed, so no session of the agent can open."""
    from okto_nexus.application.execution_local_launch import ApprovedLocalLaunch, _refuse
    setup, binding, _ = connected_local
    enable(setup, binding)
    def refuse(self):
        raise _refuse()
    monkeypatch.setattr(ApprovedLocalLaunch, 'check', refuse)
    assert send(setup, monkeypatch)['ok']
    eventually(lambda: query(setup, "SELECT 1 FROM delivery_outbox WHERE status IN ('REJECTED','FAILED_FINAL')"), seconds=40)
    return setup


def test_a_drifted_agent_reports_the_failure_in_the_thread_the_inbox_and_the_agent_list(drifted):
    setup = drifted
    client, headers = setup[2], setup[3]
    page = client.get('/api/v1/messages?include_body=true', headers=headers['operator']).json()['data']['items']
    failure = next(d['runtime_failure'] for m in page for d in m['deliveries'] if d.get('runtime_failure'))
    assert failure['code'] == 'PROFILE_DRIFT' and failure['state'] in ('REJECTED', 'FAILED_FINAL')
    assert failure['reason'].startswith('subject cannot start') and 'Finish' in failure['repair']
    eventually(lambda: len(notices(setup)) == 1)
    notice = notices(setup)[0]
    assert (notice['recipient_agent_id'], notice['status']) == ('operator', 'unread')
    assert failure['reason'] in notice['body'] and failure['repair'] in notice['body']
    blocked = agent_row(setup)['runtime_blocked']
    assert blocked['code'] == 'PROFILE_DRIFT' and blocked['since']


def test_dismiss_closes_the_failed_delivery_once(drifted):
    setup = drifted
    client, headers = setup[2], setup[3]
    row = query(setup, "SELECT * FROM delivery_outbox WHERE status IN ('REJECTED','FAILED_FINAL')")[0]
    body = dict(action='dismiss', operation_id=row['operation_id'], expected_state=row['status'],
                expected_attempt_id=row['attempt_id'], expected_owner_epoch=row['owner_epoch'],
                idempotency_key=uuid4().hex, reason='Sent again after the repair')
    first = client.post('/api/v1/harness/outbox', json=body, headers=headers['operator'])
    assert first.status_code == 200, first.text
    assert first.json()['data']['action'] == 'dismiss'
    assert first.json()['data']['endpoint_quarantined'] is False
    assert client.post('/api/v1/harness/outbox', json=body, headers=headers['operator']).json() == first.json()
    assert query(setup, 'SELECT status FROM message_deliveries WHERE delivery_id=?', row['delivery_id']) == [{'status': 'read'}]
    page = client.get('/api/v1/messages', headers=headers['operator']).json()['data']['items']
    assert not any(d.get('runtime_failure') for m in page for d in m['deliveries'])
    shown = client.get('/api/v1/harness/outbox?operation_id=' + row['operation_id'], headers=headers['operator']).json()['data']['items'][0]
    assert shown['reconciliation']['action'] == 'dismiss' and shown['state'] == row['status']
    again = client.post('/api/v1/harness/outbox', json=body | {'idempotency_key': uuid4().hex}, headers=headers['operator'])
    assert again.status_code == 409


def test_a_delivery_that_may_still_run_cannot_be_dismissed(connected_local, monkeypatch):
    setup, binding, _ = connected_local
    enable(setup, binding)
    assert send(setup, monkeypatch)['ok']
    eventually(lambda: query(setup, "SELECT 1 FROM delivery_outbox WHERE status='ACCEPTED'"))
    row = query(setup, 'SELECT * FROM delivery_outbox')[0]
    refused = setup[2].post('/api/v1/harness/outbox', headers=setup[3]['operator'], json=dict(action='dismiss',
        operation_id=row['operation_id'], expected_state=row['status'], expected_attempt_id=row['attempt_id'],
        expected_owner_epoch=row['owner_epoch'], idempotency_key=uuid4().hex, reason='test'))
    assert refused.status_code == 409
    assert agent_row(setup)['runtime_blocked'] is None and notices(setup) == []


def test_only_startup_causes_block_an_agent():
    from okto_nexus.bootstrap.embedded_agent_recovery import _diagnostic
    drift = f"Session ses_1: {_diagnostic(CoreError('PROFILE_DRIFT', 'local_configuration'))}"
    assert _block_code(drift) == 'PROFILE_DRIFT' and 'PROFILE_DRIFT' in BLOCKING_CODES
    # A launch that raced with an agent edit passes the next time.
    from okto_nexus.application.execution_local_launch import _changed_during_launch
    raced = _block_code(f"Session ses_1: {_diagnostic(_changed_during_launch())}")
    assert raced == 'LAUNCH_CHANGED' and raced not in BLOCKING_CODES
    assert describe_failure(raced, 'lead')['repair'] == 'Send the message again.'
    assert _block_code('Session ses_1: unreadable') is None
    assert 'EVENT_OPERATION_MISMATCH' not in BLOCKING_CODES
    assert describe_failure(None, 'lead')['reason'] == 'lead did not process this message (UNKNOWN).'
