"""Steps that the browser tests share."""

import re


def open_advanced(page, name):
    """Open one page of Advanced by its public name."""
    page.locator('[data-view="Advanced"]').click()
    page.get_by_test_id("advanced-view").get_by_role("button", name=re.compile("^" + re.escape(name))).click()
