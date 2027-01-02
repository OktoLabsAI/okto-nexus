"""The form of an agent that gets another harness, in a real browser. It needs what test_phone_dashboard needs."""

from __future__ import annotations

import pytest

pytest.importorskip("cryptography")
from test_agent_console_answers import world  # noqa: F401
from test_harness_history import launches  # noqa: F401
from test_phone_dashboard import opened, pytestmark  # noqa: F401

SIZES = [{"id": "short", "messages": 20, "tokens": 3000, "all": False}, {"id": "medium", "messages": 100, "tokens": 15000, "all": False}]
#: Whether the box has as many lines as its text needs.
COMPLETE = """select => {
  const style = getComputedStyle(select), size = name => parseFloat(style[name]), line = document.body.appendChild(document.createElement('span'));
  Object.assign(line.style, {font: style.font, lineHeight: 'normal', whiteSpace: 'nowrap', position: 'absolute'});
  line.textContent = select.selectedOptions[0].text;
  const {width, height} = line.getBoundingClientRect();
  line.remove();
  const lines = Math.round((select.clientHeight - size('paddingTop') - size('paddingBottom')) / height);
  return width <= (select.clientWidth - size('paddingLeft') - size('paddingRight')) * lines;
}"""


@pytest.fixture
def form(launches, world, opened):  # noqa: F811
    nexus, page, expect, _ = opened
    world.agent(nexus.here, "Reviewer")
    page.route("**/history", lambda route: route.fulfill(json={"ok": True, "data": {"sizes": SIZES}}))
    page.locator('[data-view="Consoles"]').click()
    page.get_by_role("button", name="Edit Reviewer", exact=True).click()
    found = page.get_by_test_id("agent-definition")
    found.get_by_text("Codex", exact=True).click()
    expect(found.get_by_label("How much of the history")).to_have_value("medium")
    return found


@pytest.mark.parametrize("width, text", [(1280, "16px"), (390, "20px"), (360, "24px"), (360, "32px")])
def test_the_chosen_size_is_complete_with_larger_text(form, width, text):
    form.page.set_viewport_size({"width": width, "height": 800})
    form.page.evaluate("size => {document.documentElement.style.fontSize = size}", text)
    assert form.get_by_label("How much of the history").evaluate(COMPLETE)


@pytest.mark.parametrize("width", [1280, 360])
def test_a_failed_save_says_it_beside_the_button(form, opened, width):  # noqa: F811
    _, page, expect, _ = opened
    page.route("**/profile", lambda route: route.fulfill(status=409, json={"ok": False, "error": {"code": "CONFLICT", "message": "It did not work."}}))
    page.set_viewport_size({"width": width, "height": 800})
    save, problem = form.get_by_role("button", name="Save"), form.get_by_role("alert")
    save.click()
    expect(problem).to_have_text("It did not work.")
    for element in (problem, save):
        expect(element).to_be_in_viewport(ratio=1)
