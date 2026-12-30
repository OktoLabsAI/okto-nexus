"""Installed-browser connection of a prepared workspace, its recovery and its reuse."""
import os

import pytest
from dashboard_navigation import open_connection
from test_local_realization import local_setup, publish
from test_embedded_preparation_dashboard import (expect_verified, fill_workspace, finish_requests, local_browser,
    local_wizard, reach_test, select_local, stored)
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get('OKTO_NEXUS_UI_CAMPAIGN') != '1',
                               reason='Isolated browser campaign not enabled')


@pytest.fixture
def prepared(local_setup, request):
    """One workspace that the operator prepared earlier, without a connection."""
    response = publish(local_setup)
    assert response.status_code == 201, response.text
    request.getfixturevalue('local_wizard')
    return local_setup, response.json()['workspace_id']


def verified_connection(page, setup, workspace):
    """Walk to a successful test of the prepared workspace. Finish is the next step."""
    from playwright.sync_api import expect
    panel = select_local(page, setup)
    panel.get_by_label('Runtime workspace', exact=True).select_option(workspace)
    expect_verified(panel)
    fill_workspace(panel, setup[-1], name=None)
    expect(panel.get_by_label('Workspace name', exact=True)).to_have_value('Local project')
    finish = reach_test(panel, alias='Workbench')
    panel.get_by_role('button', name='Test connection', exact=True).click()
    expect(finish).to_be_enabled()
    return panel, finish


@pytest.mark.parametrize('lost_response', [False, True])
def test_finish_connects_once_and_second_visit_reuses_binding(prepared, local_browser, tmp_path, lost_response):
    from playwright.sync_api import expect
    setup, workspace = prepared
    page, trace = local_browser
    panel, finish = verified_connection(page, setup, workspace)
    assert stored(setup[0], 'execution_bindings') == {'execution_bindings': 0}
    trace['drop_finish'] = lost_response
    finish.click()
    if lost_response:
        # The person leaves without knowing the result. The Server has it.
        expect(panel.get_by_role('alert')).to_be_visible()
        page.reload()
    expect(panel).to_have_count(0)
    open_connection(page, 'subject')
    panel = page.get_by_test_id('agent-action-subject')
    done = panel.get_by_role('button', name='Done', exact=True)
    expect(done).to_be_enabled()
    expect(panel.get_by_label('Existing connection', exact=True)).not_to_have_value('')
    for _ in range(3):
        panel.get_by_role('button', name='Next →', exact=True).click()
    expect(panel.get_by_label('Connection name', exact=True)).to_have_value('Workbench')
    page.screenshot(path=str(tmp_path / 'binding-reused.png'), full_page=True)
    done.click()
    expect(panel).to_have_count(0)
    request, = finish_requests(trace)
    assert request['workspace_id'] == workspace and request['configuration']['alias'] == 'Workbench'
    assert stored(setup[0], 'execution_bindings', 'connection_setup_commits', 'runtime_execution_grants',
        'execution_operations', 'execution_sessions') == {'execution_bindings': 1, 'connection_setup_commits': 1,
        'runtime_execution_grants': 1, 'execution_operations': 0, 'execution_sessions': 0}


def test_stale_inventory_after_the_test_refuses_finish(prepared, local_browser):
    from playwright.sync_api import expect
    setup, workspace = prepared
    page, trace = local_browser
    panel, finish = verified_connection(page, setup, workspace)
    setup[1].state.inventory_fresh_publications.clear()
    finish.click()
    expect(panel.get_by_role('alert')).to_be_visible()
    assert len(finish_requests(trace)) == 1
    assert set(stored(setup[0], 'execution_bindings', 'connection_setup_commits', 'runtime_execution_grants').values()) == {0}
