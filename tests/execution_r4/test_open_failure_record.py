"""A session that ends before it is ready leaves its reason behind (#87)."""
from dataclasses import replace

from nexus_connector_core import LocalRuntimeCore, ShutdownPolicy

from test_agent_recovery_isolation import eventually
from test_embedded_dispatch import admit, connected_local, local_setup, qualified_contract, wait_receipt  # noqa: F401


def query(setup, sql, *args):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return [dict(row) for row in uow.connection.execute(sql, args)]


def test_a_process_that_exits_while_opening_names_the_session_the_agent_and_the_cause(connected_local, monkeypatch):
    setup, binding, _ = connected_local
    original, failed = LocalRuntimeCore.open, []

    async def exits_early(runtime, operation, context):
        # The native process started and then went away before it was ready.
        receipt = await original(runtime, operation, context)
        if failed:
            return receipt
        failed.append(operation.operation_id)
        await runtime.shutdown(ShutdownPolicy(5, 5))
        return replace(receipt, stage='FAILED', error_code='NATIVE_PROCESS_EXITED', retry_safe=False)

    monkeypatch.setattr(LocalRuntimeCore, 'open', exits_early)
    lost = admit(setup, binding, 'lost-open', 'runtime.start', new_session=True)
    wait_receipt(setup, lost, stages=('FAILED',))
    session = lost['session_id']
    eventually(lambda: query(setup, "SELECT 1 FROM runtime_recovery_events WHERE code='RECOVERY_SESSION_OPEN_FAILED'"), seconds=40)
    event = query(setup, "SELECT agent_id,message FROM runtime_recovery_events WHERE code='RECOVERY_SESSION_OPEN_FAILED'")[0]
    assert event == {'agent_id': 'subject',
                     'message': f'Session {session} of agent subject ended before it was ready (NATIVE_PROCESS_EXITED).'}
    items = setup[2].get('/api/v1/agents/subject/runtime-sessions', headers=setup[3]['operator']).json()['data']['items']
    view = next(item for item in items if item['scope']['session_id'] == session)
    assert view['open_error'] == 'NATIVE_PROCESS_EXITED' and view['containment_reason'] is None
    healthy = admit(setup, binding, 'next-open', 'runtime.start', new_session=True)
    wait_receipt(setup, healthy)
    items = setup[2].get('/api/v1/agents/subject/runtime-sessions', headers=setup[3]['operator']).json()['data']['items']
    assert next(i for i in items if i['scope']['session_id'] == healthy['session_id'])['open_error'] is None
