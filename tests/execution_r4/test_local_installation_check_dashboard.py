"""Real packaged UI and HTTP check; version process substituted at the Core seam."""
import json
import os

import pytest
from dashboard_navigation import open_connection
from test_local_realization import local_setup
from test_embedded_preparation_dashboard import expect_verified, local_browser, local_wizard, next_step, stored
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get('OKTO_NEXUS_UI_CAMPAIGN') != '1',
                               reason='Isolated browser campaign not enabled')


@pytest.mark.parametrize('lost_reply', [False, True])
def test_version_check_waits_for_the_harness_choice_and_runs_once(local_setup, local_wizard, local_browser, lost_reply):
    from playwright.sync_api import expect
    deps, app, client, headers, *_ = local_setup
    owner = app.state.embedded_inventory_owner
    address = f'/runtime/executors/{owner.key.executor_id}'
    snapshot = client.get('/v1' + address + '/inventory', headers=headers['operator']).json()['snapshot']
    page, trace = local_browser
    trace['drop_check'] = lost_reply
    def checks():
        return [json.loads(content) for method, path, content in trace['requests']
                if method == 'POST' and path == '/api/v1/runtime-management' + address + '/installations:check']
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-action-subject')
    # The person chooses the harness and continues before its version process runs.
    forward = panel.get_by_role('button', name='Next →', exact=True)
    expect(panel.get_by_test_id('local-runtime-codex_app_server')).to_be_visible()
    expect(forward).to_be_disabled()
    panel.get_by_test_id('local-runtime-codex_app_server').click()
    expect(forward).to_be_enabled()
    assert not local_wizard.probes and not checks()
    next_step(panel)
    if lost_reply:
        expect(panel.get_by_role('alert')).to_contain_text('Could not verify this installation.')
        expect(forward).to_be_disabled()
        panel.get_by_role('button', name='Retry', exact=True).click()
    expect_verified(panel)
    expect(panel.get_by_role('group', name='Local installation', exact=True)).to_contain_text('0.159.0')
    expect(forward).to_be_enabled()
    # The retry reads the recorded result. It does not run the process again.
    assert len(local_wizard.probes) == 1 and local_wizard.probes[0].trust == 'selected'
    assert checks() == [dict(agent_id='subject', adapter_id='codex_app_server', approved=True,
        candidate_ref=snapshot['evidence'][0]['candidate_ref'], inventory_revision=snapshot['inventory_revision'])]
    assert owner.candidates[0].version == '0.159.0'
    assert stored(deps, 'execution_sessions') == {'execution_sessions': 0}
