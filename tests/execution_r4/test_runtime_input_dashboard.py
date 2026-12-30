"""Opt-in real browser + production API + native protocol fixture.

OKTO_NEXUS_UI_CAMPAIGN=1, playwright installed, Node frontend dependencies and
an installed Edge browser are required. No provider/model or personal profile.
Each test reads the answer that the page sent on the pipe of the synthetic peer.
"""
import json
import os
from pathlib import Path

import pytest
from dashboard_navigation import open_advanced
from test_canonical_grant_regressions import mcp_helpers
from test_canonical_native_inputs import FORM, QUESTION, approval_peer, replies
from test_embedded_dispatch import connected_local, qualified_contract, wait_receipt
from test_embedded_preparation_dashboard import RUNTIME, local_browser, stored
from test_harness_canonical import qualified_bridge
from test_local_realization import local_setup
from test_runtime_selection_dashboard import assets

pytestmark = pytest.mark.skipif(os.environ.get("OKTO_NEXUS_UI_CAMPAIGN") != "1", reason="Isolated browser campaign not enabled")


def open_request(page, body, control="detail"):
    """Open the native request from its row in the Approvals page."""
    from playwright.sync_api import expect
    open_advanced(page, "Rules", "Approvals")
    page.get_by_test_id(f"{control}-{body['approval_key']['canonical_request_id']}").click()
    panel = page.get_by_role("region", name="Native runtime decision")
    expect(panel.get_by_test_id("native-approval-input")).to_be_visible()
    return panel


def decisions(trace):
    return [json.loads(data) for method, path, data in trace["requests"]
            if method == "POST" and path == RUNTIME + "/approval-decisions"]


def wire_result(setup, turn, log):
    wait_receipt(setup, turn, stages=("SUCCEEDED",))
    answer, = replies(log)
    return answer["result"]


def test_dashboard_submits_explicit_native_answer(connected_local, local_browser):
    page, trace = local_browser
    setup, _, turn, body, _, log = approval_peer(connected_local, method="item/tool/requestUserInput", extra_params=QUESTION)
    panel = open_request(page, body)
    # Without an answer the button sends nothing.
    panel.get_by_role("button", name="Send answer", exact=True).click()
    assert not decisions(trace) and not replies(log)
    assert stored(setup[0], "execution_decisions") == {"execution_decisions": 0}
    panel.get_by_label("Choose fixture color", exact=True).select_option(label="blue")
    panel.get_by_role("button", name="Send answer", exact=True).click()
    assert wire_result(setup, turn, log) == {"answers": {"color": {"answers": ["blue"]}}}
    assert len(decisions(trace)) == 1


def test_dashboard_form_preserves_types_and_never_selects_native_defaults(connected_local, local_browser, tmp_path):
    from playwright.sync_api import expect
    page, _ = local_browser
    params = {**FORM, "requestedSchema": {**FORM["requestedSchema"], "properties": {
        key: {**prop, "default": {"color": "blue", "count": 2, "enabled": True}[key]}
        for key, prop in FORM["requestedSchema"]["properties"].items()}}}
    params["requestedSchema"]["properties"]["note"] = {"type": "string"}
    setup, _, turn, body, _, log = approval_peer(connected_local, method="mcpServer/elicitation/request", extra_params=params)
    panel = open_request(page, body, "approve")
    expect(panel.get_by_label("color *", exact=True)).to_have_value("")
    expect(panel.get_by_label("count *", exact=True)).to_have_value("")
    expect(panel.get_by_label("enabled *", exact=True)).to_have_value("")
    panel.get_by_label("color *", exact=True).select_option(label="green")
    panel.get_by_label("count *", exact=True).fill("3")
    panel.get_by_label("enabled *", exact=True).select_option(label="No")
    panel.get_by_label("Send empty text for note", exact=True).check()
    target = Path(os.environ.get("OKTO_NEXUS_UI_SCREENSHOT_DIR", str(tmp_path)))
    target.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(target / "native-input-form.png"), full_page=True)
    panel.get_by_role("button", name="Send answer", exact=True).click()
    assert wire_result(setup, turn, log) == {"action": "accept", "content": {"color": "green", "count": 3, "enabled": False, "note": ""}}


@pytest.mark.parametrize("local_setup", ["claude_stream"], indirect=True)
def test_dashboard_claude_question_keeps_original_input_and_explicit_answer(connected_local, local_browser):
    from test_canonical_claude_approvals import close_peer, native_peer
    from test_canonical_claude_approvals import replies as claude_replies
    page, _ = local_browser
    question = {"question": "Choose fixture color", "header": "Color", "multiSelect": True,
                "options": [{"label": "blue", "description": "Fixture blue"}, {"label": "green", "description": "Fixture green"}]}
    setup, binding, turn, body, log, _ = native_peer(connected_local, tool_name="AskUserQuestion",
        inputs={"questions": [question]}, operator_turn=True)
    panel = open_request(page, body)
    panel.get_by_label("Choose fixture color", exact=True).select_option(label=["blue", "green"])
    panel.get_by_role("button", name="Send answer", exact=True).click()
    wait_receipt(setup, turn, stages=("SUCCEEDED",))
    answer, = claude_replies(log)
    assert answer["response"]["response"] == {"behavior": "allow", "updatedInput": {
        "questions": [question], "answers": {"Choose fixture color": ["blue", "green"]}}}
    close_peer(setup, binding, turn, "claude-question-close")


def test_dashboard_rejects_question_without_fabricating_answer(connected_local, local_browser):
    page, trace = local_browser
    setup, _, turn, body, _, log = approval_peer(connected_local, method="item/tool/requestUserInput", extra_params=QUESTION)
    panel = open_request(page, body)
    panel.get_by_role("button", name="Deny runtime request", exact=True).click()
    assert wire_result(setup, turn, log) == {"answers": {}}
    decision, = decisions(trace)
    assert decision["decision"] == "deny" and "response" not in decision


def test_dashboard_native_permission_remains_explicit_and_separate_from_input(connected_local, local_browser):
    page, trace = local_browser
    setup, _, turn, body, _, log = approval_peer(connected_local)
    panel = open_request(page, body, "approve")
    # The button of the row only opens the request.
    assert not decisions(trace) and not replies(log)
    panel.get_by_role("button", name="Approve request", exact=True).click()
    assert wire_result(setup, turn, log) == {"decision": "accept"}
    decision, = decisions(trace)
    assert decision["decision"] == "approve" and "response" not in decision


def test_dashboard_expired_request_shows_its_state_without_answer_control(connected_local, local_browser):
    from playwright.sync_api import expect
    page, trace = local_browser
    setup, _, _, body, _, log = approval_peer(connected_local, method="item/tool/requestUserInput", extra_params=QUESTION)
    past = "2000-01-01T00:00:00+00:00"
    with setup[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE execution_native_requests SET expires_at=?", (past,))
        changed = uow.connection.execute("UPDATE approvals SET request_payload=json_set(request_payload,'$.kwargs.expires_at',?) "
            "WHERE approval_id=? AND json_extract(request_payload,'$.kwargs.expires_at') IS NOT NULL",
            (past, body["approval_key"]["canonical_request_id"])).rowcount
    assert changed == 1
    panel = open_request(page, body)
    expect(panel.get_by_test_id("native-approval-input")).to_contain_text("expired")
    expect(panel.get_by_text("This native request expired. No new answer can be submitted.", exact=True)).to_be_visible()
    expect(panel.get_by_role("button", name="Send answer", exact=True)).to_have_count(0)
    expect(panel.get_by_role("button", name="Deny runtime request", exact=True)).to_be_disabled()
    assert not decisions(trace) and not replies(log)
