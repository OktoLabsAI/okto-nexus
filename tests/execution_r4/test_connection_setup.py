"""Finish is the sole configuration commit boundary."""
import json
from copy import deepcopy
import pytest
import test_local_realization
import test_local_installation_check
from okto_nexus.application.connection_setup import finish_setup, load_setup
from okto_nexus.application.execution_local_realizations import _digest, directory_identity
from okto_nexus.domain.runtime_context import RuntimeRequestContext

local_setup = test_local_realization.local_setup
checking = test_local_installation_check.checking


def request_for(setup):
    deps,app,client,headers,body,candidate,root = setup
    context = RuntimeRequestContext('operator','http_loopback',trusted_local_operator=True)
    request = dict(client_intent_id='finish-one',agent_id='subject',executor_id=app.state.embedded_inventory_owner.key.executor_id,
        candidate_ref=body['candidate_ref'],inventory_revision=body['inventory_revision'],workspace_id=None,binding_id=None,
        baseline=load_setup(deps,context,'subject')['baseline'],configuration=dict(
            format='okto-nexus-connection',version=1,adapter_id=body['adapter_id'],execution_location='local',
            runtime_enabled=True,session_policy='per_sender',workspace_root=str(root),workspace_label='Draft workspace',
            provider_home=None,secret_bindings={},alias='draft-test',harness_settings={},automatic_reply=True,
            tool_access='always_allow',authorization=dict(minutes=60,actions=20)))
    return context,request


def finish(setup, context, request, **kwargs):
    deps,app,*_ = setup
    return finish_setup(deps,context,app.state.embedded_inventory_owner,
        app.state.inventory_fresh_publications,request,settings=app.state.settings_service,**kwargs)


def count(setup, table):
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        return uow.connection.execute('SELECT COUNT(*) FROM '+table).fetchone()[0]


def test_finish_atomic_idempotent(local_setup):
    context,request=request_for(local_setup)
    request['mcp_preset'] = dict(expected_revision=0, servers=[
        dict(name='docs', transport='http', url='https://example.test/mcp')])
    request['configuration']['automatic_reply'] = False  # Legacy JSON cannot disable routing.
    assert count(local_setup,'execution_bindings') == 0
    result=finish(local_setup,context,request,verified={'root':directory_identity(request['configuration']['workspace_root']),'home':None})
    assert result['saved']
    assert count(local_setup,'execution_bindings') == 1
    assert count(local_setup,'connection_setup_commits') == 1
    workspace_id = result['binding']['workspace_id']
    client, headers = local_setup[2:4]
    listed = client.get('/api/v1/workspaces', headers=headers['operator'])
    assert listed.status_code == 200
    assert workspace_id in {item['workspace_id'] for item in listed.json()['data']['workspaces']}
    recipient = client.get('/api/v1/meta-harness/agents/subject/workspaces', headers=headers['operator'])
    assert recipient.status_code == 200
    assert workspace_id in {item['workspace_id'] for item in recipient.json()['data']['items']}
    paths = client.get(f'/v1/workspaces/{workspace_id}/paths',
        params={'executor_id': request['executor_id']}, headers=headers['operator'])
    assert paths.status_code == 200
    assert paths.json()['items'] == [{'path': str(local_setup[6].resolve())}]
    dashboard_paths = client.get(f'/api/v1/runtime-management/workspaces/{workspace_id}/paths',
        params={'executor_id': request['executor_id']}, headers=headers['operator'])
    assert dashboard_paths.status_code == 200
    assert dashboard_paths.json()['items'] == paths.json()['items']
    assert client.get(f'/v1/workspaces/{workspace_id}/paths',
        params={'executor_id': request['executor_id']}, headers=headers['subject']).status_code == 403
    assert finish(local_setup,context,request,verified=None) == result
    assert count(local_setup,'execution_bindings') == 1
    view=load_setup(local_setup[0],context,'subject',result['binding']['binding_id'])
    assert view['folders']['workspace_root'] == request['configuration']['workspace_root']
    assert view['public_config']['nexus_tool_permission'] == 'always_allow'
    assert view['automatic_reply'] is True
    assert view['mcp_preset']['revision'] == 1
    assert view['mcp_preset']['servers'][0]['name'] == 'docs'
    endpoint = result['binding']['endpoint_id']
    client,headers = local_setup[2:4]
    policy = client.get(f'/api/v1/harness/endpoints/{endpoint}/conversation-policy',headers=headers['operator']).json()['data']
    response = client.put(f'/api/v1/harness/endpoints/{endpoint}/conversation-policy',headers=headers['operator'],
        json={'expected_revision':policy['revision'],'enabled':False})
    assert response.status_code == 422
    # Upgrade legacy connections without losing existing execution grants.
    from pathlib import Path
    import okto_nexus
    with local_setup[0].connection_factory.unit_of_work() as uow:
        conn=uow.connection
        before=[tuple(r) for r in conn.execute('SELECT * FROM runtime_execution_grants')]
        revision=conn.execute('SELECT revision FROM agent_endpoints WHERE endpoint_id=?',(endpoint,)).fetchone()[0]
        conn.execute("UPDATE agent_endpoints SET response_policy='explicit' WHERE endpoint_id=?",(endpoint,))
        sql=(Path(okto_nexus.__file__).parent/'migrations/106_runtime_automatic_delivery.sql').read_text()
        conn.execute(sql)
        assert conn.execute('SELECT response_policy,revision FROM agent_endpoints WHERE endpoint_id=?',(endpoint,)).fetchone()[:] == ('conversation',revision)
        assert [tuple(r) for r in conn.execute('SELECT * FROM runtime_execution_grants')] == before


def test_workspace_paths_aggregate_across_agents_on_the_same_host(local_setup):
    context, first = request_for(local_setup)
    initial = finish(local_setup, context, first, verified={
        'root': directory_identity(first['configuration']['workspace_root']), 'home': None})
    workspace_id = initial['binding']['workspace_id']
    second_root = local_setup[6].parent / 'another-location'
    second_root.mkdir()
    with local_setup[0].connection_factory.unit_of_work() as uow:
        local_setup[0].repos.agents.upsert(uow, agent_id='second-agent')
        local_setup[1].state.auth.issue_key(uow, agent_id='second-agent')
    second = deepcopy(first)
    second.update(client_intent_id='finish-second', agent_id='second-agent', workspace_id=workspace_id,
                  baseline=load_setup(local_setup[0], context, 'second-agent')['baseline'])
    second['configuration'].update(workspace_root=str(second_root), alias='second-agent-connection')
    finish(local_setup, context, second, verified={
        'root': directory_identity(str(second_root)), 'home': None})

    client, headers = local_setup[2:4]
    response = client.get(f'/v1/workspaces/{workspace_id}/paths',
        params={'executor_id': first['executor_id']}, headers=headers['operator'])
    assert response.status_code == 200
    assert {item['path'] for item in response.json()['items']} == {
        str(local_setup[6].resolve()), str(second_root.resolve())}


@pytest.mark.parametrize('failure',['no_test','invalid_settings','stale_baseline'])
def test_finish_rolls_back_every_configuration_change(local_setup,failure):
    context,request=request_for(local_setup)
    request['broadcast_handoff_auto_claim'] = True
    request['mcp_preset'] = dict(expected_revision=0, servers=[
        dict(name='docs', transport='http', url='https://example.test/mcp')])
    verified={'root':directory_identity(request['configuration']['workspace_root']),'home':None}
    if failure == 'no_test': verified=None
    if failure == 'invalid_settings': request['configuration']['harness_settings']={'effort':'impossible'}
    if failure == 'stale_baseline': request['baseline']['execution_revision'] += 1
    with pytest.raises(Exception): finish(local_setup,context,request,verified=verified)
    for table in ('execution_bindings','execution_local_realizations','connection_setup_commits','agent_execution_policies','agent_runtime_overrides','runtime_mcp_presets'):
        assert count(local_setup,table) == 0


def test_setup_auto_claim_preserves_omission_and_resets_explicit_null(local_setup):
    from okto_nexus.application import runtime_policy
    context, request = request_for(local_setup)
    request.update(executor_id='', candidate_ref='', inventory_revision='', workspace_id=None, binding_id=None)
    request['configuration']['execution_location'] = 'remote'
    client, headers = local_setup[2:4]
    path = '/v1/connections/setup:finish'
    for index, change in enumerate(({'broadcast_handoff_auto_claim': True}, {},
                                    {'broadcast_handoff_auto_claim': False},
                                    {'broadcast_handoff_auto_claim': None})):
        request.pop('broadcast_handoff_auto_claim', None)
        request.update(change, client_intent_id=f'policy-{index}',
                       baseline=load_setup(local_setup[0], context, 'subject')['baseline'])
        before = runtime_policy.read_policy(local_setup[0], context, 'subject')
        snapshot = load_setup(local_setup[0], context, 'subject')
        assert snapshot['runtime_policy'] == before
        assert snapshot['baseline']['runtime_revision'] == before['revision']
        assert snapshot['baseline']['defaults_revision'] == before['defaults']['revision']
        response = client.post(path, headers=headers['operator'], json=request)
        assert response.status_code == 200, response.text
        after = runtime_policy.read_policy(local_setup[0], context, 'subject')
        assert after['broadcast_handoff_auto_claim'] is change.get(
            'broadcast_handoff_auto_claim', before['broadcast_handoff_auto_claim'])
        assert client.post(path, headers=headers['operator'], json=request).json() == response.json()
        assert runtime_policy.read_policy(local_setup[0], context, 'subject') == after
    assert count(local_setup, 'execution_bindings') == 0
    assert count(local_setup, 'runtime_execution_grants') == 0
    # An opted-in agent still needs its own execution grant and a capable host.


def test_setup_auto_claim_rejects_non_boolean_and_stale_revision(local_setup, monkeypatch):
    from okto_nexus.application import runtime_policy
    context, request = request_for(local_setup)
    request['configuration']['execution_location'] = 'remote'
    client, headers = local_setup[2:4]
    monkeypatch.setattr(client._transport, 'raise_server_exceptions', True)
    before = runtime_policy.read_policy(local_setup[0], context, 'subject')
    path = '/v1/connections/setup:finish'
    for invalid in ('true', 1, {}, []):
        response = client.post(path, headers=headers['operator'], json=request | {
            'broadcast_handoff_auto_claim': invalid})
        assert response.status_code == 400, response.text
        assert response.json()['error']['code'] == 'VALIDATION_ERROR'
    request['baseline']['runtime_revision'] += 1
    response = client.post(path, headers=headers['operator'], json=request | {
        'broadcast_handoff_auto_claim': True})
    assert response.status_code == 409, response.text
    assert runtime_policy.read_policy(local_setup[0], context, 'subject') == before
    assert count(local_setup, 'connection_setup_commits') == 0


def test_setup_transport_requires_operator(local_setup):
    _,_,client,headers,*_=local_setup
    assert client.get('/v1/connections/setup/subject',headers=headers['subject']).status_code == 403
    assert client.get('/v1/connections/setup/subject',headers=headers['operator']).status_code == 200


@pytest.mark.parametrize('global_enabled,override,expected', [
    (False, None, False), (True, None, True), (True, False, False), (False, True, True),
])
def test_finish_authorizes_work_only_with_effective_handoff_opt_in(local_setup, global_enabled, override, expected):
    from test_runtime_policy_defaults import save
    assert save(local_setup, broadcast_handoff_auto_claim=global_enabled).status_code == 200
    context, request = request_for(local_setup)
    request['broadcast_handoff_auto_claim'] = override
    result = finish(local_setup, context, request, verified={
        'root': directory_identity(request['configuration']['workspace_root']), 'home': None})
    with local_setup[0].connection_factory.unit_of_work(write=False) as uow:
        grants = uow.connection.execute('SELECT actions,max_executions,no_expiry FROM runtime_execution_grants '
            'WHERE endpoint_id=?', (result['binding']['endpoint_id'],)).fetchall()
        assert len(grants) == 1
        assert ('execute_work' in json.loads(grants[0]['actions'])) is expected
        assert grants[0]['max_executions'] == 20 and not grants[0]['no_expiry']


@pytest.mark.parametrize('change_policy', [False, True])
@pytest.mark.parametrize('released_lease', ['NONE', 'CLOSED'])
def test_finish_offers_scoped_session_choice_and_retries_after_release(local_setup, monkeypatch, change_policy, released_lease):
    from test_binding_replacement import seed_claim
    context, request = request_for(local_setup)
    verified = {'root': directory_identity(request['configuration']['workspace_root']), 'home': None}
    binding = finish(local_setup, context, request, verified=verified)['binding']
    deps, app, client, headers, *_ = local_setup
    request.update(client_intent_id='update-with-open-session', binding_id=binding['binding_id'],
                   workspace_id=binding['workspace_id'],
                   baseline=load_setup(deps, context, 'subject', binding['binding_id'])['baseline'])
    request['mcp_preset'] = dict(expected_revision=0, servers=[
        dict(name='docs', transport='http', url='https://example.test/mcp')])
    if change_policy:
        request['configuration']['session_policy'] = 'shared'
    monkeypatch.setattr(app.state.connection_tests, 'verified', lambda *args: verified)
    seed_claim(deps, binding, 'FAILED')  # Failed with a live lease still owns resources.
    before = load_setup(deps, context, 'subject', binding['binding_id'])
    path = '/api/v1/runtime-management/connections/setup:finish'
    response = client.post(path, headers=headers['operator'], json=request)
    assert response.status_code == 409, response.text
    assert response.json()['error']['details'] == dict(reason='ACTIVE_SESSIONS', agent_id='subject',
                                                       binding_ids=[binding['binding_id']])
    assert load_setup(deps, context, 'subject', binding['binding_id']) == before
    assert count(local_setup, 'connection_setup_commits') == 1
    assert client.post(path, headers=headers['subject'], json=request).status_code == 403
    with deps.connection_factory.unit_of_work() as uow:
        # Simulate canonical durable release, never infer it from failure alone.
        uow.connection.execute("UPDATE execution_sessions SET lease_state=? WHERE session_id='claim'", (released_lease,))
    saved = client.post(path, headers=headers['operator'], json=request)
    assert saved.status_code == 200, saved.text
    assert saved.json()['saved']
    assert client.post(path, headers=headers['operator'], json=request).json() == saved.json()
    assert load_setup(deps, context, 'subject', binding['binding_id'])['mcp_preset']['servers'][0]['name'] == 'docs'


@pytest.mark.parametrize('existing_local', [False, True])
def test_remote_policy_can_finish_before_connector_registration(local_setup, existing_local):
    context, request = request_for(local_setup)
    if existing_local:
        finish(local_setup, context, request, verified={
            'root': directory_identity(request['configuration']['workspace_root']), 'home': None})
    before = count(local_setup, 'execution_bindings')
    request.update(client_intent_id='switch-to-remote', executor_id='', candidate_ref='', inventory_revision='',
                   workspace_id=None, binding_id=None,
                   baseline=load_setup(local_setup[0], context, 'subject')['baseline'])
    request['configuration']['execution_location'] = 'remote'
    request['configuration']['authorization'] = dict(minutes=0, actions=0,
        no_expiry=True, unlimited_actions=True)
    response = local_setup[2].post('/v1/connections/setup:finish', headers=local_setup[3]['operator'], json=request)
    assert response.status_code == 200, response.text
    assert response.json() == {'saved': True, 'agent_id': 'subject'}
    assert count(local_setup, 'execution_bindings') == before
    policy = local_setup[2].get('/api/v1/agents/subject/execution-policy', headers=local_setup[3]['operator'])
    assert policy.json()['data']['execution_location'] == 'remote'
    retry = local_setup[2].post('/v1/connections/setup:finish', headers=local_setup[3]['operator'], json=request)
    assert retry.status_code == 200 and retry.json() == response.json()


@pytest.mark.parametrize('enabled',[True,False])
def test_finish_preserves_inherited_runtime_policy(local_setup,enabled):
    context,request=request_for(local_setup)
    with local_setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute('UPDATE runtime_policy_defaults SET runtime_enabled=?',(enabled,))
    request['configuration']['runtime_enabled']=None
    verified={'root':directory_identity(request['configuration']['workspace_root']),'home':None} if enabled else None
    assert finish(local_setup,context,request,verified=verified)['saved']
    assert count(local_setup,'execution_bindings') == int(enabled)
    with local_setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute('SELECT runtime_enabled FROM agent_runtime_overrides WHERE agent_id=?',('subject',)).fetchone()[0] is None


def test_remote_finish_updates_approved_binding_atomically(local_setup):
    context,request=request_for(local_setup)
    created=finish(local_setup,context,request,verified={'root':directory_identity(request['configuration']['workspace_root']),'home':None})
    with local_setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE execution_executors SET kind='remote',connector_id='connector-test',registered_by_agent_id='subject'")
    request.update(client_intent_id='remote-finish',binding_id=created['binding']['binding_id'])
    with local_setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute('DELETE FROM execution_local_realizations')
        uow.connection.execute('DELETE FROM runtime_execution_grants')
    remote_view=load_setup(local_setup[0],context,'subject',request['binding_id'])
    assert remote_view['connections'][0]['execution_location']=='remote'
    assert 'folders' not in remote_view
    request['baseline']=remote_view['baseline']
    request['configuration'].update(execution_location='remote',tool_access='ask')
    request['mcp_preset'] = dict(expected_revision=0, servers=[
        dict(name='remote-docs', transport='http', url='https://example.test/mcp')])
    response = local_setup[2].post('/v1/connections/setup:finish',
        headers=local_setup[3]['operator'], json=request)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['saved']
    assert count(local_setup,'execution_bindings')==1
    view=load_setup(local_setup[0],context,'subject',request['binding_id'])
    assert view['public_config']['nexus_tool_permission']=='ask'
    assert count(local_setup,'runtime_execution_grants')==1
    assert view['authorization']=={'minutes':60,'actions':20}
    assert view['mcp_preset']['servers'][0]['name'] == 'remote-docs'


def test_setup_refuses_concurrent_preset_change_before_any_commit(local_setup):
    from okto_nexus.application.runtime_mcp_presets import save
    from okto_nexus.application.connection_setup import setup_mcp_preset
    context, request = request_for(local_setup)
    created = finish(local_setup, context, request, verified={
        'root': directory_identity(request['configuration']['workspace_root']), 'home': None})
    request.update(client_intent_id='stale-preset', binding_id=created['binding']['binding_id'])
    view = load_setup(local_setup[0], context, 'subject', request['binding_id'])
    request['baseline'] = view['baseline']
    request['mcp_preset'] = dict(expected_revision=view['mcp_preset']['revision'], servers=[])
    with local_setup[0].connection_factory.unit_of_work() as uow:
        save(uow.connection, endpoint_id=created['binding']['endpoint_id'], expected_revision=0,
             servers=[dict(name='other-edit', transport='http', url='https://example.test/mcp')])
    with local_setup[0].connection_factory.unit_of_work(write=False) as uow:
        with pytest.raises(Exception, match='MCP preset changed'):
            setup_mcp_preset(uow, request)
    with pytest.raises(Exception, match='MCP preset changed'):
        finish(local_setup, context, request, verified=None)
    after = load_setup(local_setup[0], context, 'subject', request['binding_id'])
    assert after['baseline'] == view['baseline']
    assert after['mcp_preset']['servers'][0]['name'] == 'other-edit'
    assert count(local_setup, 'connection_setup_commits') == 1


def test_remote_finish_rejects_embedded_binding_without_partial_writes(local_setup):
    context,request=request_for(local_setup)
    created=finish(local_setup,context,request,verified={'root':directory_identity(request['configuration']['workspace_root']),'home':None})
    request.update(client_intent_id='remote-wrong',binding_id=created['binding']['binding_id'])
    request['baseline']=load_setup(local_setup[0],context,'subject',request['binding_id'])['baseline']
    request['configuration'].update(execution_location='remote')
    with pytest.raises(Exception,match='approved remote'):finish(local_setup,context,request,verified=None)
    assert load_setup(local_setup[0],context,'subject',request['binding_id'])['baseline']==request['baseline']


def test_finish_refuses_unchecked_or_stale_installation_revision(checking):
    """A binding made before installations:check goes stale when the check publishes a new revision."""
    import time
    from dataclasses import asdict
    from types import SimpleNamespace
    from okto_nexus.application.execution_inventory_revalidation import accepts_binding
    from okto_nexus.errors import OktoNexusError
    deps, app, client, headers, body, route, source, _ = checking
    owner = app.state.embedded_inventory_owner
    setup = (deps, app, client, headers, body, source, deps.config.home_dir.parent)
    context, request = request_for(setup)
    manager = app.state.connection_tests
    old_revision = body['inventory_revision']

    def verified(request):
        entry = dict(status='succeeded', task=SimpleNamespace(done=lambda: True), digest=_digest(request), agent='subject',
            created=time.monotonic(), candidate=asdict(owner.published_batch.candidates[0]))
        manager.tests[(context.actor_agent_id, request['client_intent_id'])] = entry
        return manager.verified(context, request, owner)

    # The installation is listed but its version was never checked.
    with pytest.raises(OktoNexusError, match='installations:check') as error:
        verified(request)
    assert owner.publication.inventory_revision in error.value.message
    assert count(setup, 'execution_bindings') == 0
    # The check publishes a new revision. The old revision is refused and the message names the current one.
    assert client.post(route, json=body, headers=headers['operator']).status_code == 200
    current = owner.publication.inventory_revision
    assert current != old_revision
    with pytest.raises(OktoNexusError, match='stale') as error:
        verified(request)
    assert current in error.value.message
    # With the current revision, Finish binds and the binding stays valid.
    request['inventory_revision'] = current
    finish(setup, context, request, verified={
        'root': directory_identity(request['configuration']['workspace_root']), 'home': None})
    assert verified(request)
    with deps.connection_factory.unit_of_work(write=False) as uow:
        binding = uow.connection.execute('SELECT * FROM execution_bindings').fetchone()
        assert accepts_binding(uow.connection, binding, owner.publication.inventory_revision,
                               owner.key.server_id, owner.key.executor_id)


def test_a_replaced_folder_asks_for_a_repair_and_an_unedited_finish_repairs_it(local_setup):
    # #106: the wizard skipped Finish when no field changed, so nothing
    # recorded the folder again and the agent stayed blocked.
    deps, *_, root = local_setup
    context, request = request_for(local_setup)
    verified = lambda: {'root': directory_identity(str(root)), 'home': None}
    binding = finish(local_setup, context, request, verified=verified())['binding']['binding_id']
    assert 'repair' not in load_setup(deps, context, 'subject', binding)
    root.rename(root.with_name(root.name + '-old'))
    root.mkdir()
    drifted = load_setup(deps, context, 'subject', binding)
    assert drifted['repair']['code'] == 'PROFILE_DRIFT' and 'Finish' in drifted['repair']['repair']
    again = dict(request, client_intent_id='finish-repair', binding_id=binding, baseline=drifted['baseline'],
                 workspace_id=next(c['workspace_id'] for c in drifted['connections'] if c['binding_id'] == binding))
    assert finish(local_setup, context, again, verified=verified())['saved']
    assert 'repair' not in load_setup(deps, context, 'subject', binding)


def test_a_blocked_agent_asks_for_a_repair_until_the_connection_is_approved_again(local_setup):
    from okto_nexus.adapters.outbound.sqlite.delivery_failures import blocked_agents
    deps, *_, root = local_setup
    context, request = request_for(local_setup)
    binding = finish(local_setup, context, request, verified={'root': directory_identity(str(root)), 'home': None})['binding']['binding_id']
    def block(code, at):
        with deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute('INSERT INTO runtime_recovery_events(executor_id,created_at,code,message,agent_id) VALUES(?,?,?,?,?)',
                (request['executor_id'], at, 'RECOVERY_SESSION_BLOCKED', f'Session gone: CoreError: {code} at local_configuration', 'subject'))
            return blocked_agents(uow.connection)
    assert block('EVENT_OPERATION_MISMATCH', '2999-01-01T00:00:00Z') == {}
    assert block('PROFILE_DRIFT', '2999-01-01T00:00:00Z')['subject']['code'] == 'PROFILE_DRIFT'
    assert load_setup(deps, context, 'subject', binding)['repair']['code'] == 'PROFILE_DRIFT'
