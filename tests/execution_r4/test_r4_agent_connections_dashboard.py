"""Agents owns all local configuration; message workspaces are contextual."""
import json
import os
from pathlib import Path
import pytest
from dashboard_navigation import open_advanced, open_connection
from test_local_realization import local_setup
from test_embedded_preparation_dashboard import (expect_verified, fill_workspace, finish_requests, local_browser,
    local_wizard, next_step, reach_test, select_local, stored)
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get('OKTO_NEXUS_UI_CAMPAIGN') != '1',
                               reason='Isolated browser campaign not enabled')


def test_remote_command_uses_http_address_and_explains_required_key(local_setup, local_browser):
    from playwright.sync_api import expect
    page, _ = local_browser
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-connections-subject')
    panel.get_by_label('Execution access', exact=True).select_option('remote')
    remote = panel.get_by_role('region', name='Remote Connector setup')
    address = remote.get_by_label('Remote Nexus address')
    for server in ('http://192.168.0.146:8202', 'https://nexus.lan:8202'):
        address.fill(server)
        expect(remote.get_by_test_id('connector-command')).to_have_text(
            f"okto-nexus-connector connect --server='{server}' --agent='subject'")
        expect(remote.get_by_role('button', name='Copy Connector command')).to_be_enabled()
    expect(remote).to_contain_text('The key is required; the agent name alone does not authorize a connection.')
    for invalid in ('', 'http://127.0.0.1:8202', 'ftp://nexus.lan:8202', 'http://user:secret@nexus.lan:8202'):
        address.fill(invalid)
        expect(remote.get_by_test_id('connector-command')).to_have_count(0)
        expect(remote.get_by_role('button', name='Copy Connector command')).to_be_disabled()


def execution_policy(deps):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        row = uow.connection.execute("SELECT * FROM agent_execution_policies WHERE agent_id='subject'").fetchone()
    return row and dict(row)


def open_access(page):
    """The place where the person changes the key or deletes an agent."""
    open_advanced(page, 'Rules', 'Permissions')
    page.get_by_role('button', name='Change the access of subject', exact=True).click()
    return page.get_by_test_id('agent-access')


def test_agent_connections_save_remote_policy_and_local_configuration(local_setup, local_wizard, local_browser, tmp_path):
    from playwright.sync_api import expect
    deps, *_, root = local_setup
    page, trace = local_browser
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-action-subject')
    expect(panel.get_by_text('Legacy', exact=False)).to_have_count(0)
    panel.get_by_label('Execution access', exact=True).select_option('remote')
    remote = panel.get_by_role('region', name='Remote Connector setup')
    expect(remote).to_be_visible()
    remote.get_by_label('Remote Nexus address').fill('https://nexus.lan:8202')
    expect(remote.get_by_test_id('connector-command')).to_contain_text("okto-nexus-connector connect --server='https://nexus.lan:8202' --agent='subject'")
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {configurable:true,value:{writeText:async text=>{window.copiedCommand=text}}})")
    remote.get_by_role('button', name='Copy Connector command').click()
    expect(remote.get_by_role('button', name='Command copied')).to_be_visible()
    assert page.evaluate('window.copiedCommand') == remote.get_by_test_id('connector-command').inner_text()
    # The remote computer has its own installation, so this side has one step.
    expect(panel.get_by_role('button', name='Next →', exact=True)).to_have_count(0)
    assert execution_policy(deps) is None
    panel.get_by_role('button', name='Finish', exact=True).click()
    expect(panel).to_have_count(0)
    assert execution_policy(deps)['execution_location'] == 'remote'
    assert stored(deps, 'execution_bindings') == {'execution_bindings': 0}
    open_connection(page, 'subject')
    access = panel.get_by_label('Execution access', exact=True)
    expect(access).to_have_value('remote')
    expect(access.get_by_role('option')).to_have_text(['Local', 'Remote'])
    access.select_option('local')
    expect(remote).to_have_count(0)
    expect(panel.get_by_role('group', name='Local runtime', exact=True)).to_be_visible()
    target = Path(os.environ.get('OKTO_NEXUS_UI_SCREENSHOT_DIR', str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=str(target / 'agent-connections-local-and-remote.png'))
    page.evaluate("document.documentElement.classList.add('dark')")
    panel.screenshot(path=str(target / 'agent-connections-local-and-remote-dark.png'))
    # This host has no Pi, so the person cannot continue with it.
    panel.get_by_test_id('local-runtime-pi_rpc').click()
    next_step(panel)
    expect(panel.get_by_text('Choose a verified installation to continue.', exact=True)).to_be_visible()
    expect(panel.get_by_role('radio')).to_have_count(0)
    expect(panel.get_by_role('button', name='Next →', exact=True)).to_be_disabled()
    panel.get_by_role('button', name='← Back', exact=True).click()
    panel.get_by_test_id('local-runtime-codex_app_server').click()
    next_step(panel)
    expect_verified(panel)
    fill_workspace(panel, root)
    finish = reach_test(panel)
    panel.get_by_role('button', name='Test connection', exact=True).click()
    finish.click()
    expect(panel).to_have_count(0)
    policy = execution_policy(deps)
    assert policy['execution_location'] == 'local' and policy['local_adapter_id'] == 'codex_app_server'
    assert 'workspace_id' not in policy
    assert stored(deps, 'execution_bindings', 'agent_connection_keys') == {'execution_bindings': 1, 'agent_connection_keys': 0}
    assert not any('/connection-keys' in path for _, path, _ in trace['requests'])


def test_access_shows_the_mcp_address_with_a_new_key(local_setup, local_browser):
    from playwright.sync_api import expect
    _, _, client, headers, *_ = local_setup
    old = headers['subject']
    page, _ = local_browser
    assert client.get('/v1/connections/me', headers=old).status_code == 200
    access = open_access(page)
    access.get_by_role('button', name='New key', exact=True).click()
    page.get_by_test_id('confirm-dialog').get_by_role('button', name='Confirm', exact=True).click()
    panel = page.get_by_test_id('agent-key')
    panel.get_by_role('tab', name='Another client', exact=True).click()
    server = json.loads(panel.get_by_test_id('mcp-command').inner_text())['mcpServers']['okto-nexus']
    assert server['url'] == 'http://nexus.test/mcp'
    expect(panel).to_contain_text('It has the private key of this harness and is shown only now.')
    key = server['headers']['x-api-key']
    me = client.get('/v1/connections/me', headers={'Authorization': 'Bearer ' + key})
    assert me.status_code == 200 and me.json()['agent_id'] == 'subject'
    assert client.get('/v1/connections/me', headers=old).status_code == 401


@pytest.mark.parametrize('local_browser', [True], indirect=True)
def test_keyless_dashboard_can_select_and_save_local_configuration(local_setup, local_wizard, local_browser):
    from playwright.sync_api import expect
    deps, *_, root = local_setup
    page, trace = local_browser
    panel = select_local(page, local_setup)
    fill_workspace(panel, root)
    finish = reach_test(panel, alias='Keyless local dashboard')
    panel.get_by_role('button', name='Test connection', exact=True).click()
    finish.click()
    expect(panel).to_have_count(0)
    assert len(finish_requests(trace)) == 1
    assert not page.get_by_role('alert').count()
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute("SELECT api_key_hash FROM agents WHERE agent_id='operator'").fetchone()[0] is None
    assert stored(deps, 'execution_bindings', 'execution_sessions') == {'execution_bindings': 1, 'execution_sessions': 0}


def test_delete_configured_agent_from_dashboard(local_setup, local_browser):
    from playwright.sync_api import expect
    deps, _, client, headers, *_ = local_setup
    page, _ = local_browser
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-action-subject')
    panel.get_by_label('Execution access', exact=True).select_option('remote')
    panel.get_by_role('button', name='Finish', exact=True).click()
    expect(panel).to_have_count(0)
    assert execution_policy(deps)
    access = open_access(page)
    access.get_by_role('button', name='Delete', exact=True).click()
    dialog = page.get_by_test_id('confirm-dialog')
    expect(dialog).to_contain_text('Delete subject?')
    assert client.get('/api/v1/agents/subject', headers=headers['operator']).status_code == 200
    dialog.get_by_role('button', name='Confirm', exact=True).click()
    expect(dialog).to_have_count(0)
    expect(access).to_have_count(0)
    expect(page.get_by_role('button', name='Change the access of subject', exact=True)).to_have_count(0)
    assert client.get('/api/v1/agents/subject', headers=headers['operator']).status_code == 404
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert not uow.connection.execute('PRAGMA foreign_key_check').fetchall()


def test_delete_connected_agent_retires_it_and_a_refusal_stays_in_the_dialog(local_setup, local_browser):
    from playwright.sync_api import expect
    from test_embedded_dispatch import connect_local
    connect_local(local_setup)
    deps, _, client, headers, *_ = local_setup
    page, _ = local_browser
    failures = []
    page.on('pageerror', lambda error: failures.append(str(error)))
    access = open_access(page)
    access.get_by_role('button', name='Delete', exact=True).click()
    dialog = page.get_by_test_id('confirm-dialog')
    confirm = dialog.get_by_role('button', name='Confirm', exact=True)
    page.route('**/api/v1/agents/subject', lambda route: route.fulfill(status=409, json=dict(
        ok=False, error=dict(code='CONFLICT', message='Another operator changes this agent.'))) if route.request.method == 'DELETE' else route.fallback())
    confirm.click()
    expect(dialog.get_by_role('alert')).to_contain_text('Another operator changes this agent.')
    expect(confirm).to_be_enabled()
    assert not failures
    assert client.get('/api/v1/agents/subject', headers=headers['operator']).status_code == 200
    page.unroute('**/api/v1/agents/subject')
    # The execution records refer to the agent. They stay, and the agent cannot run again.
    confirm.click()
    expect(dialog).to_have_count(0)
    expect(page.get_by_role('button', name='Change the access of subject', exact=True)).to_have_count(0)
    with deps.connection_factory.unit_of_work(write=False) as uow:
        agent = uow.connection.execute("SELECT is_active,api_key_hash,deleted_at FROM agents WHERE agent_id='subject'").fetchone()
        assert agent['is_active'] == 0 and agent['api_key_hash'] is None and agent['deleted_at']
        assert uow.connection.execute("SELECT enabled FROM agent_endpoints WHERE agent_id='subject'").fetchone()[0] == 0
        assert uow.connection.execute('SELECT COUNT(*) FROM execution_bindings').fetchone()[0] == 1
        assert not uow.connection.execute('PRAGMA foreign_key_check').fetchall()
    assert not failures
