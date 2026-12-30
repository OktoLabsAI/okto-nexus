"""Opt-in browser diagnostics over production APIs, isolated protocol peers only."""
import os
from pathlib import Path

import pytest
from dashboard_navigation import open_advanced
from test_canonical_delivery import connected_local, enable, send
from test_canonical_grant_regressions import mcp_helpers
from test_canonical_handoff_recovery import uncertain_work
from test_canonical_handoff_regressions import runtime
from test_canonical_recovery_regressions import uncertain
from test_embedded_dispatch import admit, qualified_contract, wait_receipt
from test_embedded_preparation_dashboard import local_browser, stored
from test_harness_canonical import qualified_bridge
from test_local_realization import local_setup
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get("OKTO_NEXUS_UI_CAMPAIGN") != "1", reason="Isolated browser campaign not enabled")


@pytest.fixture
def dashboard(local_browser):
    return local_browser[0]


def open_view(page):
    open_advanced(page, "Remote machines and Codex", "Diagnostics")


def picture(page, tmp_path, name):
    target = Path(os.environ.get("OKTO_NEXUS_UI_SCREENSHOT_DIR", str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    page.set_viewport_size({"width": 1440, "height": 1800})
    page.get_by_test_id("runtimes-view").evaluate("element => { element.parentElement.scrollTop = 0; }")
    page.screenshot(path=str(target / name), full_page=True)


def test_session_card_shows_recorded_state_without_claiming_readiness(connected_local, dashboard, tmp_path):
    from playwright.sync_api import expect
    setup, binding, _ = connected_local
    opened = admit(setup, binding, "diagnostics-open", "runtime.start", new_session=True)
    wait_receipt(setup, opened)
    open_view(dashboard)
    connection = dashboard.get_by_test_id("runtime-agent-subject")
    expect(connection).to_contain_text(binding["endpoint_id"])
    expect(connection).to_contain_text("codex_app_server")
    expect(connection).to_contain_text("Declared support is not a binary compatibility probe")
    card = dashboard.get_by_test_id("runtime-session-" + opened["session_id"])
    expect(card).to_contain_text("READY")
    expect(card).to_contain_text("current readiness is not established")
    # The Server records no features for a session, so the card names none.
    expect(card).not_to_contain_text("Unavailable")
    picture(dashboard, tmp_path, "session-card.png")
    wait_receipt(setup, admit(setup, binding, "diagnostics-close", "runtime.close", session_id=opened["session_id"]), stages=("SUCCEEDED",))
    dashboard.get_by_role("button", name="Refresh runtimes", exact=True).click()
    expect(card).to_contain_text("CLOSED")


def test_unknown_operation_shows_cause_without_success_or_retry(connected_local, dashboard, monkeypatch, tmp_path):
    from playwright.sync_api import expect
    _, _, row, _ = uncertain(connected_local, monkeypatch)
    open_view(dashboard)
    card = dashboard.get_by_test_id("runtime-operation-" + row["operation_id"])
    expect(card).to_contain_text("Conversation delivery")
    expect(card).to_contain_text("OUTCOME_UNKNOWN")
    expect(card).to_contain_text("Do not resend automatically")
    card.get_by_text("Attempt and recovery details", exact=True).click()
    expect(card).to_contain_text(row["attempt_id"])
    expect(card).to_contain_text("Managed handoff claims cannot be released as conversation")
    assert card.get_by_role("button").count() == 0  # no retry/approval masquerading as success
    picture(dashboard, tmp_path, "runtime-diagnostics.png")


def test_ambiguous_connections_are_listed_without_choosing_an_executor(connected_local, dashboard, monkeypatch):
    from playwright.sync_api import expect
    from test_canonical_identity_lifecycle import second_binding
    setup, binding, native = connected_local
    second = second_binding(setup, monkeypatch)
    for item in (binding, second):
        enable(setup, item)
    refused = send(setup, monkeypatch)
    assert not refused["ok"] and "AMBIGUOUS_BINDING" in refused["error"]["message"], refused
    open_view(dashboard)
    card = dashboard.get_by_test_id("runtime-agent-subject")
    for item, adapter in ((binding, "codex_app_server"), (second, "pi_rpc")):
        expect(card).to_contain_text(item["endpoint_id"] + " · " + adapter)
    expect(card.get_by_text("No runtime session recorded.", exact=True)).to_have_count(2)
    expect(dashboard.get_by_text("No operations on this page.", exact=True)).to_be_visible()
    assert native.opens == 0 and stored(setup[0], "execution_operations") == {"execution_operations": 0}


def test_authority_change_clears_previously_visible_operator_metadata(connected_local, dashboard, monkeypatch):
    from playwright.sync_api import expect
    setup, _, row, _ = uncertain(connected_local, monkeypatch)
    open_view(dashboard)
    expect(dashboard.get_by_test_id("runtime-operation-" + row["operation_id"])).to_be_visible()
    # The Server no longer accepts this computer as its operator.
    setup[1].state.local_open = False
    dashboard.get_by_role("button", name="Refresh runtimes", exact=True).click()
    expect(dashboard.get_by_role("heading", name="Operator sign-in", exact=True)).to_be_visible()
    expect(dashboard.get_by_test_id("runtime-operation-" + row["operation_id"])).to_have_count(0)
    assert row["operation_id"] not in dashboard.content()


def test_disabled_admission_still_shows_operator_recovery_records(connected_local, dashboard, monkeypatch):
    from playwright.sync_api import expect
    setup, _, row, _ = uncertain(connected_local, monkeypatch)
    setup[0].config.feature_harness_integrations = False
    open_view(dashboard)
    expect(dashboard.get_by_test_id("runtime-operation-" + row["operation_id"])).to_contain_text("OUTCOME_UNKNOWN")
    expect(dashboard.get_by_text("Connection discovery unavailable", exact=False)).to_be_visible()


def test_native_approval_navigation_uses_existing_canonical_view(connected_local, dashboard):
    from playwright.sync_api import expect
    from test_canonical_native_approvals import approval_peer
    setup, _, turn, body, _, _ = approval_peer(connected_local, operator_turn=True)
    open_view(dashboard)
    dashboard.get_by_role("button", name="Review native approvals", exact=True).click()
    expect(dashboard.get_by_test_id("detail-" + body["approval_key"]["canonical_request_id"])).to_be_visible()
    # The peer waits for this answer, so the test ends its turn.
    decided = setup[2].post("/v1/runtime/approval-decisions", headers=setup[3]["operator"], json=dict(body, decision="deny"))
    assert decided.status_code == 202, decided.text
    wait_receipt(setup, turn, stages=("SUCCEEDED",))


def test_managed_work_diagnostic_does_not_label_work_as_conversation(runtime, dashboard):
    from playwright.sync_api import expect
    hid, epoch, row = uncertain_work(runtime)
    open_view(dashboard)
    card = dashboard.get_by_test_id("runtime-operation-" + row["operation_id"])
    expect(card).to_contain_text("Managed handoff execution")
    card.get_by_text("Attempt and recovery details", exact=True).click()
    expect(card).to_contain_text(hid)
    expect(card).to_contain_text(f"Claim epoch{epoch}")
    expect(card).to_contain_text("Use recover_handoff")
