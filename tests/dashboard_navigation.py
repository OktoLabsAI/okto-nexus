"""Steps that the browser tests share."""

import re


def open_advanced(page, name, tab=None):
    """Open one page of Advanced by its public name, and one of its tabs."""
    page.locator('[data-view="Advanced"]').click()
    page.get_by_test_id("advanced-view").get_by_role("button", name=re.compile("^" + re.escape(name))).click()
    if tab is not None:
        page.get_by_role("tab", name=tab, exact=True).click()


def open_connections(page):
    """The agents that Nexus starts through a connection."""
    open_advanced(page, "Remote machines and Codex", "Connections")


def open_connection(page, agent):
    """Open the connection setup of one agent, with or without a connection."""
    open_connections(page)
    row = page.get_by_test_id("remote-connections").get_by_role("listitem").filter(has_text=agent)
    choice = page.get_by_label("Give a connected harness a managed connection too")
    row.or_(choice.get_by_role("option", name=agent, exact=True)).first.wait_for(state="attached")
    if row.count():
        row.get_by_role("button", name="Set up", exact=True).click()
    else:
        choice.select_option(label=agent)


def open_activity(page, agent):
    """Open the sessions and the work of one agent that Nexus starts."""
    open_connections(page)
    row = page.get_by_test_id("remote-connections").get_by_role("listitem").filter(has_text=agent)
    row.get_by_role("button", name="Activity", exact=True).click()
