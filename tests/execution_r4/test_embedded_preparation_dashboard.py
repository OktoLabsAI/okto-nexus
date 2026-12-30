"""Packaged local connection UI, real API/SQLite, synthetic passive candidate."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from dashboard_navigation import open_advanced, open_connection
from test_local_realization import local_setup
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get('OKTO_NEXUS_UI_CAMPAIGN') != '1',
                               reason='Isolated browser campaign not enabled')
# The dashboard reads and writes the runtime below this address.
RUNTIME = '/api/v1/runtime-management/runtime'


@pytest.fixture
def local_browser(local_setup, assets, request):
    from playwright.sync_api import sync_playwright
    deps, app, client, *_ = local_setup
    # The dashboard sends no key: the loopback peer has the operator access.
    keyless = getattr(request, 'param', False)
    if keyless:
        app.state.local_open = True
        with deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE agents SET api_key_hash=NULL WHERE agent_id='operator'")
    trace = {'requests': [], 'drop_finish': False}
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel='msedge', headless=True)
        context = browser.new_context(viewport={'width': 1440, 'height': 1200})

        def route_request(route):
            request = route.request
            url = urlsplit(request.url)
            if url.netloc != 'nexus.test':
                route.abort()
                return
            if url.path == '/api/v1/stream':
                route.fulfill(status=200, body=': isolated preparation test\n\n', content_type='text/event-stream')
                return
            if url.path.startswith(('/api/', '/v1/')):
                trace['requests'].append((request.method, url.path, request.post_data))
                response = client.request(request.method, url.path + ('?' + url.query if url.query else ''),
                    headers={name: value for name, value in request.headers.items() if name.lower() in ('authorization', 'x-api-key', 'content-type')},
                    content=request.post_data)
                if url.path.endswith('/connections/setup:finish') and trace['drop_finish']:
                    assert response.status_code == 200, response.text
                    trace['drop_finish'] = False
                    route.abort('failed')
                    return
                if url.path.endswith('/installations:check') and trace.get('drop_check'):
                    assert response.status_code == 200, response.text
                    trace['drop_check'] = False
                    route.abort('failed')
                    return
                if url.path == RUNTIME + '/operations' and request.method == 'POST' and trace.get('drop_operation'):
                    assert response.status_code in (200, 202), response.text
                    trace['drop_operation'] = False
                    route.abort('failed')
                    return
                if url.path == RUNTIME + '/intents:resolve' and trace.get('drop_resolution'):
                    assert response.status_code == 200, response.text
                    trace['drop_resolution'] = False
                    route.abort('failed')
                    return
                route.fulfill(status=response.status_code, body=response.content,
                              content_type=response.headers.get('content-type', 'application/json'))
                return
            target = (assets / ('index.html' if url.path == '/' else url.path.lstrip('/'))).resolve()
            if target.is_relative_to(assets.resolve()) and target.is_file():
                route.fulfill(path=str(target))
            else:
                route.fulfill(status=404)

        context.route('**/*', route_request)
        page = context.new_page()
        page.set_default_timeout(15000)
        try:
            page.goto('http://nexus.test/')
            yield page, trace
        finally:
            context.close()
            browser.close()


@pytest.fixture
def local_wizard(local_setup, monkeypatch):
    """An installation that Nexus has not checked yet.

    The version process and the model test are the synthetic boundary. The
    dashboard, the operator access, the check, Test and Finish stay real."""
    import nexus_connector_core.availability as availability
    from okto_nexus.application import execution_local_observations
    from okto_nexus.application.connection_test import ConnectionTests
    from okto_nexus.bootstrap import embedded_inventory
    _, app, client, _, _, candidate, _ = local_setup
    source = replace(candidate, architecture='x86_64', trust='untrusted')
    monkeypatch.setattr(availability, 'qualified_build', lambda *a, **k: True)
    monkeypatch.setattr(embedded_inventory, 'discover_local_candidates', lambda **k: SimpleNamespace(
        candidates=tuple(c for c in (source,) if not k.get('adapter_ids') or c.adapter_id in k['adapter_ids'])))
    client.portal.call(app.state.embedded_inventory_owner.refresh)
    calls = SimpleNamespace(probes=[], tests=[])
    async def probe(selected):
        calls.probes.append(selected)
        return replace(selected, version='0.159.0')
    async def native_test(self, entry, request, candidate):
        calls.tests.append(request)
        entry.update(status='succeeded', stage='Connection verified')
    monkeypatch.setattr(execution_local_observations, 'probe_version', probe)
    monkeypatch.setattr(ConnectionTests, 'run', native_test)
    return calls


def next_step(panel):
    panel.get_by_role('button', name='Next →', exact=True).click()


def expect_verified(panel):
    from playwright.sync_api import expect
    expect(panel.get_by_role('radio')).to_be_checked()
    expect(panel.get_by_text('Installation verified', exact=True)).to_be_visible()


def select_local(page, setup):
    """Open the connection of the agent and choose its harness and installation."""
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-action-subject')
    panel.get_by_test_id('local-runtime-' + setup[4]['adapter_id']).click()
    next_step(panel)
    expect_verified(panel)
    return panel


def fill_workspace(panel, root, *, name='Browser project', login=''):
    from playwright.sync_api import expect
    next_step(panel)
    expect(panel.get_by_label('Workspace folder', exact=True)).to_be_visible()
    panel.get_by_label('Workspace folder', exact=True).fill(str(root))
    if name is not None:
        panel.get_by_label('Workspace name', exact=True).fill(name)
    panel.get_by_label('Login directory', exact=True).fill(login)


def reach_test(panel, *, alias='Local workbench', minutes=None, actions=None):
    """From the folders to the last step. Nothing is saved or started here."""
    from playwright.sync_api import expect
    next_step(panel)
    panel.get_by_label('Connection name', exact=True).fill(alias)
    next_step(panel)
    expect(panel.get_by_label('Nexus tool access', exact=True)).to_be_visible()
    next_step(panel)
    if minutes is not None:
        panel.get_by_label('Authorization duration', exact=True).fill(str(minutes))
    if actions is not None:
        panel.get_by_label('Action limit', exact=True).fill(str(actions))
    next_step(panel)
    expect(panel.get_by_role('button', name='Test connection', exact=True)).to_be_enabled()
    finish = panel.get_by_role('button', name='Finish', exact=True)
    expect(finish).to_be_disabled()
    return finish


def finish_requests(trace):
    return [json.loads(body) for _, path, body in trace['requests'] if path.endswith('/connections/setup:finish')]


def stored(deps, *tables):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return {table: uow.connection.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] for table in tables}


def open_message_runtime(page, client, headers, workspace_id):
    """Open the runtime actions of one message.

    The message needs no reply, so it reaches the inbox and starts no runtime.
    Each runtime action of the test then comes from the page."""
    from test_pr34_remediation import tool
    subject = 'Runtime context ' + workspace_id
    existing = client.get('/api/v1/messages', headers=headers['operator']).json()['data']['items']
    if not any(item['subject'] == subject for item in existing):
        host = client.headers.get('host')
        client.headers['host'] = '127.0.0.1:8000'  # /mcp accepts only the address that it serves.
        try:
            sent = tool(client, headers['operator']['Authorization'].removeprefix('Bearer '), 'message_create', dict(
                from_agent_id='operator', workspace_id=workspace_id, target=dict(strategy='direct', agent_id='subject'),
                subject=subject, body='Review this work in its message workspace.', no_reply=True))
        finally:
            del client.headers['host']
            if host is not None:
                client.headers['host'] = host
        assert sent['ok'], sent
    open_message(page, subject)


def open_message(page, subject):
    from playwright.sync_api import expect
    open_advanced(page, 'History', 'Messages')
    page.get_by_test_id('message-row').filter(has_text=subject).first.click()
    recipient = page.get_by_label('Execution recipient', exact=True)
    expect(recipient).to_be_visible()
    recipient.select_option('subject')
    expect(page.get_by_test_id('runtime-selection').get_by_label('Runtime workspace', exact=True)).to_have_count(0)


@pytest.mark.parametrize('lost_reply', [False, True])
def test_local_connection_is_saved_without_start_and_retries_same_request(local_setup, local_wizard, local_browser, tmp_path, lost_reply):
    from playwright.sync_api import expect
    deps, app, client, _, _, _, root = local_setup
    page, trace = local_browser
    configuration = ('execution_local_realizations', 'execution_bindings', 'runtime_execution_grants', 'connection_setup_commits')
    panel = select_local(page, local_setup)
    fill_workspace(panel, root, login=str(root.parent))
    # A new inventory must not discard a partially reviewed draft.
    panel.get_by_role('button', name='← Back', exact=True).click()
    refresh = panel.get_by_test_id('inventory-refresh')
    refresh.get_by_role('button', name='Refresh', exact=True).click()
    client.portal.call(app.state.embedded_inventory_owner.refresh)
    expect(refresh.get_by_text('The host published a new inventory.', exact=False)).to_be_visible()
    expect_verified(panel)
    next_step(panel)
    expect(panel.get_by_label('Workspace folder', exact=True)).to_have_value(str(root))
    expect(panel.get_by_label('Workspace name', exact=True)).to_have_value('Browser project')
    expect(panel.get_by_label('Login directory', exact=True)).to_have_value(str(root.parent))
    finish = reach_test(panel, minutes=30, actions=10)
    target = Path(os.environ.get('OKTO_NEXUS_UI_SCREENSHOT_DIR', str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=str(target / f'local-connection-test-{lost_reply}.png'))
    panel.get_by_role('button', name='Test connection', exact=True).click()
    expect(finish).to_be_enabled()
    assert set(stored(deps, *configuration).values()) == {0} and not finish_requests(trace)
    trace['drop_finish'] = lost_reply
    before = datetime.now(timezone.utc)
    finish.click()
    if lost_reply:
        expect(panel.get_by_role('alert')).to_be_visible()
        expect(finish).to_be_enabled()
        finish.click()
    expect(panel).to_have_count(0)
    requests = finish_requests(trace)
    assert len(requests) == (2 if lost_reply else 1)
    assert all(body == requests[0] for body in requests)
    # Finish saves exactly what the person tested.
    assert len(local_wizard.tests) == 1 and local_wizard.tests[0]['client_intent_id'] == requests[0]['client_intent_id']
    assert set(stored(deps, *configuration).values()) == {1}
    with deps.connection_factory.unit_of_work(write=False) as uow:
        record = json.loads(uow.connection.execute('SELECT local_record_json FROM execution_local_realizations').fetchone()[0])
        assert record['root']['path'] == str(root.resolve())
        assert record['provider_home']['path'] == str(root.parent.resolve())
        grant = uow.connection.execute('SELECT * FROM runtime_execution_grants').fetchone()
        assert grant['actor_agent_id'] == 'subject' and grant['max_executions'] == 10
        assert set(json.loads(grant['actions'])) == {'open', 'send', 'steer', 'interrupt', 'close'}
        expires = datetime.fromisoformat(grant['expires_at'].replace('Z', '+00:00'))
        assert timedelta(minutes=29) < expires - before < timedelta(minutes=31)
    assert set(stored(deps, 'execution_operations', 'execution_sessions').values()) == {0}


@pytest.mark.parametrize('display_name', ['Existing project', 'Existing: project / display name'])
def test_existing_workspace_keeps_identity_and_display_name(local_setup, local_wizard, local_browser, display_name):
    from playwright.sync_api import expect
    deps, *_, root = local_setup
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute('INSERT INTO workspaces(workspace_id,display_name,created_at) VALUES (?,?,?)',
                               ('existing-project', display_name, deps.clock.now_iso()))
    before = stored(deps, 'workspaces')
    page, trace = local_browser
    panel = select_local(page, local_setup)
    panel.get_by_label('Runtime workspace', exact=True).select_option('existing-project')
    expect_verified(panel)
    fill_workspace(panel, root, name=None)
    expect(panel.get_by_label('Workspace name', exact=True)).to_have_value(display_name)
    finish = reach_test(panel)
    panel.get_by_role('button', name='Test connection', exact=True).click()
    finish.click()
    expect(panel).to_have_count(0)
    request, = finish_requests(trace)
    assert request['workspace_id'] == 'existing-project'
    assert stored(deps, 'workspaces') == before
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute("SELECT display_name FROM workspaces WHERE workspace_id='existing-project'").fetchone()[0] == display_name
        assert uow.connection.execute('SELECT workspace_id FROM agent_endpoints').fetchone()[0] == 'existing-project'


@pytest.mark.parametrize('failure', ['directory', 'authority'])
def test_local_connection_refusal_has_no_persistent_effect(local_setup, local_wizard, local_browser, failure):
    from playwright.sync_api import expect
    deps, *_, root = local_setup
    page, trace = local_browser
    panel = select_local(page, local_setup)
    folder = root / 'missing-directory' if failure == 'directory' else root
    fill_workspace(panel, folder)
    finish = reach_test(panel)
    test = panel.get_by_role('button', name='Test connection', exact=True)
    if failure == 'authority':
        test.click()
        expect(finish).to_be_enabled()
        with deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE agents SET is_active=0 WHERE agent_id='subject'")
        finish.click()
    else:
        test.click()
    expect(panel.get_by_role('alert')).to_be_visible()
    assert len(finish_requests(trace)) == (1 if failure == 'authority' else 0)
    if failure == 'directory':
        # The refusal happens before the harness starts. The person corrects the folder.
        assert not local_wizard.tests
        expect(finish).to_be_disabled()
        for _ in range(4):
            panel.get_by_role('button', name='← Back', exact=True).click()
        expect(panel.get_by_label('Workspace folder', exact=True)).to_be_enabled()
        expect(panel.get_by_label('Workspace folder', exact=True)).to_have_value(str(folder))
    assert set(stored(deps, 'execution_local_realizations', 'execution_realizations', 'execution_bindings',
        'runtime_execution_grants', 'execution_operations', 'execution_sessions').values()) == {0}
