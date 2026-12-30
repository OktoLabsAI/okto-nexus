"""Browser actions against the real API/dispatcher and synthetic native peer."""
from dataclasses import replace
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from dashboard_navigation import open_activity
from test_local_realization import local_setup
from test_embedded_preparation_dashboard import RUNTIME, local_browser, open_message, open_message_runtime
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get('OKTO_NEXUS_UI_CAMPAIGN') != '1',
                               reason='Isolated browser campaign not enabled')


@pytest.fixture
def ready_runtime(local_setup, monkeypatch):
    import nexus_connector_core.availability as availability
    from okto_nexus.bootstrap import embedded_inventory
    from okto_nexus.application import execution_local_observations
    from test_embedded_dispatch import connect_local
    setup = list(local_setup)
    owner = setup[1].state.embedded_inventory_owner
    source = replace(setup[5], architecture='x86_64')
    monkeypatch.setattr(embedded_inventory, 'discover_local_candidates',
                        lambda **_: SimpleNamespace(candidates=tuple(c for c in (source,) if not _.get('adapter_ids') or c.adapter_id in _['adapter_ids'])))
    # Native qualification is the explicit synthetic boundary of this UI test.
    # Production selection, consent, grants, admission and dispatch remain real.
    monkeypatch.setattr(availability, 'qualified_build', lambda *args, **kwargs: True)
    setup[2].portal.call(owner.refresh)
    before = setup[2].get(f'/v1/runtime/executors/{owner.key.executor_id}/inventory',
                         headers=setup[3]['operator']).json()['snapshot']
    setup[4].update(inventory_revision=before['inventory_revision'], candidate_ref=before['evidence'][0]['candidate_ref'])
    async def probe(selected):
        return replace(selected, version='0.159.0')
    monkeypatch.setattr(execution_local_observations, 'probe_version', probe)
    checked = setup[2].post(f'/v1/runtime/executors/{owner.key.executor_id}/installations:check',
        headers=setup[3]['operator'], json={key: setup[4][key] for key in
        ('agent_id', 'adapter_id', 'candidate_ref', 'inventory_revision', 'approved')})
    assert checked.status_code == 200, checked.text
    snapshot = setup[2].get(f'/v1/runtime/executors/{owner.key.executor_id}/inventory',
                           headers=setup[3]['operator']).json()['snapshot']
    setup[4].update(inventory_revision=snapshot['inventory_revision'],
                    candidate_ref=snapshot['evidence'][0]['candidate_ref'])
    setup[5] = owner.candidates[0]
    connected = connect_local(tuple(setup))
    binding = connected[1]
    options = setup[2].get('/v1/agents/subject/runtime-options', params={
        'executor_id': binding['executor_id'], 'workspace_id': binding['workspace_id']},
        headers=setup[3]['operator']).json()
    choice = next(row for row in options['options'] if row['candidate_ref'] == setup[4]['candidate_ref'])
    assert choice['can_start'], choice
    return connected


def panel_for(page, setup, binding):
    open_message_runtime(page, setup[2], setup[3], binding['workspace_id'])
    return choose_runtime(page, setup, binding)


def choose_runtime(page, setup, binding):
    from playwright.sync_api import expect
    panel = page.get_by_test_id('runtime-selection')
    host = panel.get_by_label('Execution host', exact=True)
    expect(host).to_be_enabled()
    host.select_option(binding['executor_id'])
    candidate = panel.get_by_test_id('runtime-candidate-' + setup[4]['candidate_ref']).get_by_role('radio')
    expect(candidate).to_be_enabled()
    candidate.check()
    return panel.get_by_role('region', name='Runtime operations', exact=True)


def submit(panel, stage='SUBMITTED'):
    from playwright.sync_api import expect
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    panel.get_by_role('button', name='Submit reviewed action', exact=True).click()
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text(stage)
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_be_enabled()


def test_browser_retains_uncertain_effect_without_replacement_or_replay(ready_runtime, request, monkeypatch):
    from playwright.sync_api import expect
    from nexus_connector_core import CoreError
    setup, binding, native = ready_runtime
    page, trace = request.getfixturevalue('local_browser')
    panel = panel_for(page, setup, binding)
    submit(panel)
    panel.get_by_role('button', name='Prepare another action', exact=True).click()
    send = native.native.send
    async def lose_confirmation(*args, **kwargs):
        await send(*args, **kwargs)
        raise CoreError('OUTCOME_UNKNOWN', 'submit', possible_effect=True)
    monkeypatch.setattr(native.native, 'send', lose_confirmation)
    panel.get_by_label('Runtime message', exact=True).fill('One uncertain effect')
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    panel.get_by_role('button', name='Submit reviewed action', exact=True).click()
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('RECONCILING')
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('may have taken effect')
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_have_count(0)
    expect(panel.get_by_role('button', name='Retry the same submission', exact=True)).to_have_count(0)
    stored = page.evaluate('JSON.stringify(sessionStorage)')
    writes = len([r for r in trace['requests'] if r[0] == 'POST'])
    for _ in range(2):
        page.reload()
        panel = panel_for(page, setup, binding)
        panel.get_by_role('button', name='Check action result', exact=True).click()
        expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('RECONCILING')
        expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_have_count(0)
    assert page.evaluate('JSON.stringify(sessionStorage)') == stored
    assert len([r for r in trace['requests'] if r[0] == 'POST']) == writes
    assert native.opens == 1 and len(native.native.sent) == 1
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        assert uow.connection.execute("SELECT COUNT(*) FROM execution_operations WHERE action='turn.submit'").fetchone()[0] == 1


def test_browser_browses_closed_sessions_without_runtime_mutations(ready_runtime, request, tmp_path):
    from playwright.sync_api import expect
    from test_embedded_dispatch import admit, wait_receipt
    from test_canonical_event_views import publish
    setup, binding, native = ready_runtime
    ids = []
    for index in range(2):
        opened = admit(setup, binding, f'browse-open-{index}', 'runtime.start', new_session=True)
        wait_receipt(setup, opened)
        ids.append(opened['session_id'])
        publish(setup, native, opened['session_id'], count=index + 1)
        wait_receipt(setup, admit(setup, binding, f'browse-close-{index}', 'runtime.close', session_id=opened['session_id']), stages=('SUCCEEDED',))
    page, trace = request.getfixturevalue('local_browser')
    panel_for(page, setup, binding)
    browser = page.get_by_role('region', name='Previous runtime sessions', exact=True)
    baseline = len([r for r in trace['requests'] if r[0] == 'POST'])
    browser.get_by_role('button', name='Refresh session list', exact=True).click()
    expect(browser.get_by_role('row')).to_have_count(3)
    for index, session_id in enumerate(ids):
        browser.get_by_role('button', name=f'View history {session_id}', exact=True).click()
        # The deltas of each session form one continuous assistant response.
        expect(browser.locator('[data-action-id]')).to_have_count(1)
        expect(browser.locator('[data-action-id]')).to_contain_text('01'[:index + 1])
        expect(browser).to_contain_text(f'Showing 1–{index + 1} of {index + 1}')
        expect(browser).to_contain_text('Process: UNKNOWN')
    assert len([r for r in trace['requests'] if r[0] == 'POST']) == baseline
    assert native.opens == 2
    screenshot_root = Path(os.environ.get('OKTO_NEXUS_UI_SCREENSHOT_DIR', str(tmp_path)))
    screenshot_root.mkdir(parents=True, exist_ok=True)
    browser.screenshot(path=str(screenshot_root / 'closed-session-browser.png'))


def test_browser_session_history_refresh_gap_reload_and_scope(ready_runtime, request, tmp_path):
    from playwright.sync_api import expect
    from test_canonical_event_views import publish
    from test_embedded_dispatch import admit, wait_receipt
    setup, binding, native = ready_runtime
    opened = admit(setup, binding, 'history-browser-open', 'runtime.start', new_session=True)
    wait_receipt(setup, opened)
    session_id = opened['session_id']
    published = publish(setup, native, session_id, count=103)
    page, trace = request.getfixturevalue('local_browser')
    def open_history():
        open_activity(page, 'subject')
        page.get_by_role('button', name=f'Inspect session {session_id}', exact=True).click()
        page.get_by_role('button', name='History', exact=True).click()
        return page.get_by_role('region', name='Runtime session history', exact=True)
    history = open_history()
    expect(history.get_by_role('button', name='Refresh history')).to_be_enabled()
    history.get_by_role('button', name='Refresh history').click()
    # Canonical deltas form one continuous assistant response.
    expect(history.locator('[data-action-id]')).to_have_count(1)
    expect(history.locator('[data-action-id]').first).to_contain_text('0123456789')
    expect(history).to_contain_text('Showing 1–103 of 103')
    expect(history.get_by_role('button', name='Next events', exact=True)).to_have_count(0)
    with setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE execution_event_watermarks SET gap_state='pending' WHERE session_id=?", (session_id,))
    try:
        history.get_by_role('button', name='Refresh history').click()
        expect(history.get_by_role('alert')).to_contain_text('History is incomplete')
        screenshot_root = Path(os.environ.get('OKTO_NEXUS_UI_SCREENSHOT_DIR', str(tmp_path)))
        screenshot_root.mkdir(parents=True, exist_ok=True)
        history.screenshot(path=str(screenshot_root / 'session-history-gap.png'))
    finally:
        # Restore the artificial gap even when a UI assertion fails. Shutdown
        # correctly requires complete history before confirming release.
        with setup[0].connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE execution_event_watermarks SET gap_state='none' WHERE session_id=?", (session_id,))
    writes = len([r for r in trace['requests'] if r[0] == 'POST'])
    page.reload()
    history = open_history()
    expect(history.locator('[data-action-id]')).to_have_count(1)
    assert len([r for r in trace['requests'] if r[0] == 'POST']) == writes
    assert native.opens == 1
    # Reject a successful HTTP response whose event scope belongs elsewhere.
    altered = {**published, 'events': published['events'][:100], 'count': 100,
               'next_after_sequence': 100, 'has_more': True,
               'scope': {**published['scope'], 'executor_id': 'foreign'}}
    page.route('**/api/v1/runtime-management/runtime/sessions/*/events?*', lambda route: route.fulfill(json=altered))
    history.get_by_role('button', name='Refresh history').click()
    expect(history.get_by_role('alert').filter(has_text='could not be refreshed')).to_contain_text('does not match')
    assert len([r for r in trace['requests'] if r[0] == 'POST']) == writes


@pytest.mark.parametrize('lost_reply', ['none', 'resolve', 'admit'])
def test_browser_runtime_cycle_and_lost_reply_recovery(ready_runtime, request, tmp_path, lost_reply):
    from playwright.sync_api import expect
    setup, binding, native = ready_runtime
    page, trace = request.getfixturevalue('local_browser')
    panel = panel_for(page, setup, binding)
    page_errors = []
    page.on('pageerror', lambda error: page_errors.append(str(error)))
    panel.get_by_label('Session selection', exact=True).select_option('new')
    assert native.opens == 0
    trace['drop_resolution'] = lost_reply == 'resolve'
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    if lost_reply == 'resolve':
        expect(panel.get_by_role('alert')).to_be_visible()
        page.reload()
        panel = panel_for(page, setup, binding)
    expect(panel.get_by_role('button', name='Submit reviewed action', exact=True)).to_be_enabled()
    assert native.opens == 0  # Resolution and recovery have no native effect.
    trace['drop_operation'] = lost_reply == 'admit'
    panel.get_by_role('button', name='Submit reviewed action', exact=True).click()
    if lost_reply == 'admit':
        expect(panel.get_by_role('alert')).to_be_visible()
        page.reload()
        panel = panel_for(page, setup, binding)
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('SUBMITTED')
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_be_enabled()
    session_id = panel.get_by_test_id('runtime-operation-session').inner_text()
    assert native.opens == 1
    target = Path(os.environ.get('OKTO_NEXUS_UI_SCREENSHOT_DIR', str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    panel.screenshot(path=str(target / f'runtime-open-{lost_reply}.png'))
    panel.get_by_role('button', name='Prepare another action', exact=True).click()
    # Explicit reuse must not start a second native runtime.
    panel.get_by_label('Runtime action', exact=True).select_option('runtime.start')
    panel.get_by_label('Session selection', exact=True).select_option('existing')
    panel.get_by_label('Runtime session ID', exact=True).fill(session_id)
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    panel.get_by_role('button', name='Check action result', exact=True).click()
    expect(panel.get_by_role('button', name='Submit reviewed action', exact=True)).to_be_enabled()
    expect(panel.get_by_test_id('runtime-operation-status')).to_have_count(0)
    panel.get_by_role('button', name='Submit reviewed action', exact=True).click()
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('SUBMITTED')
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_be_enabled()
    assert native.opens == 1
    actions = [('turn.submit', 'Hello from browser'), ('turn.steer', 'Continue carefully'),
               ('turn.interrupt', None), ('runtime.close', None)]
    for action, message in actions:
        panel.get_by_role('button', name='Prepare another action', exact=True).click()
        panel.get_by_label('Runtime action', exact=True).select_option(action)
        expect(panel.get_by_label('Runtime session ID', exact=True)).to_have_value(session_id)
        if message:
            panel.get_by_label('Runtime message', exact=True).fill(message)
        if action == 'turn.steer':
            panel.get_by_label('Native turn ID', exact=True).fill('turn-from-native')
        if action == 'turn.interrupt':
            panel.get_by_label('Turn target', exact=True).select_option('current_run')
        submit(panel, 'SUCCEEDED' if action == 'runtime.close' else 'SUBMITTED')
    assert native.native.stopped and native.opens == 1
    with setup[0].connection_factory.unit_of_work(write=False) as uow:
        rows = uow.connection.execute('SELECT actor_agent_id,subject_agent_id FROM execution_operations').fetchall()
        assert len(rows) == 5 and all(tuple(row) == ('operator', 'subject') for row in rows)
        assert uow.connection.execute('SELECT MAX(attempt_no) FROM execution_dispatch_outbox').fetchone()[0] == 1
    posts = [(path, json.loads(body)) for method, path, body in trace['requests']
             if method == 'POST' and path in (RUNTIME + '/intents:resolve', RUNTIME + '/operations')]
    assert len([row for row in posts if row[0].endswith(':resolve')]) == 6
    assert len([row for row in posts if row[0].endswith('/operations')]) == 6
    assert not page_errors


def test_browser_refuses_changed_authority_after_review(ready_runtime, request):
    from playwright.sync_api import expect
    setup, binding, native = ready_runtime
    page, trace = request.getfixturevalue('local_browser')
    panel = panel_for(page, setup, binding)
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    expect(panel.get_by_role('button', name='Submit reviewed action', exact=True)).to_be_enabled()
    with setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agents SET permissions='{}' WHERE agent_id='operator'")
    panel.get_by_role('button', name='Submit reviewed action', exact=True).click()
    expect(panel.get_by_role('alert')).to_be_visible()
    expect(panel.get_by_role('button', name='Retry the same submission', exact=True)).to_be_visible()
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_have_count(0)
    assert native.opens == 0
    assert len([row for row in trace['requests'] if row[:2] == ('POST', RUNTIME + '/operations')]) == 1


def test_browser_storage_failure_prevents_resolution(ready_runtime, request):
    from playwright.sync_api import expect
    setup, binding, native = ready_runtime
    page, trace = request.getfixturevalue('local_browser')
    panel = panel_for(page, setup, binding)
    page.evaluate("""() => {
      const original = Storage.prototype.setItem;
      Storage.prototype.setItem = function(key, value) {
        if (key.startsWith('okto-nexus:r4-runtime:')) throw new Error('Fixture storage unavailable');
        return original.call(this, key, value);
      };
    }""")
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    expect(panel.get_by_role('alert')).to_contain_text('storage unavailable')
    assert not [row for row in trace['requests'] if row[:2] == ('POST', RUNTIME + '/intents:resolve')]
    assert native.opens == 0


def test_browser_initial_message_and_double_click_use_one_request(ready_runtime, request):
    from playwright.sync_api import expect
    setup, binding, native = ready_runtime
    page, trace = request.getfixturevalue('local_browser')
    panel = panel_for(page, setup, binding)
    panel.get_by_label('Runtime message', exact=True).fill('Initial message from browser')
    panel.get_by_role('button', name='Review runtime action', exact=True).click()
    button = panel.get_by_role('button', name='Submit reviewed action', exact=True)
    expect(button).to_be_enabled()
    button.evaluate('(button) => { button.click(); button.click(); }')
    expect(panel.get_by_test_id('runtime-operation-status')).to_contain_text('Initial turn: SUBMITTED')
    expect(panel.get_by_role('button', name='Prepare another action', exact=True)).to_be_enabled()
    assert native.opens == 1 and [name for name, _ in native.native.sent] == ['send_turn']
    assert len([row for row in trace['requests'] if row[:2] == ('POST', RUNTIME + '/operations')]) == 1


def test_browser_reuses_the_session_that_a_delivered_message_opened(ready_runtime, request):
    """Automatic delivery opens the session as the recipient. The operator can then act on it."""
    from test_embedded_dispatch import wait_receipt
    setup, binding, native = ready_runtime
    deps, _, client, headers, *_ = setup
    sent = client.post('/api/v1/steering/messages', headers=headers['operator'], json=dict(
        workspace=binding['workspace_id'], to_agent_id='subject', subject='Delivered work', body='Start with this.'))
    assert sent.status_code == 200, sent.text
    with deps.connection_factory.unit_of_work(write=False) as uow:
        opened = dict(uow.connection.execute("SELECT operation_id,session_id FROM execution_operations WHERE action='runtime.open'").fetchone())
    wait_receipt(setup, opened)
    assert native.opens == 1
    page, _ = request.getfixturevalue('local_browser')
    open_message(page, 'Delivered work')
    panel = choose_runtime(page, setup, binding)
    submit(panel)
    assert panel.get_by_test_id('runtime-operation-session').inner_text() == opened['session_id']
    assert native.opens == 1
