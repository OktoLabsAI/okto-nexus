"""The page "Phones" and its two settings in a real browser, with a phone that really connects.

It needs OKTO_NEXUS_UI_CAMPAIGN=1, playwright and the built dashboard. OKTO_NEXUS_UI_BROWSER names a Chromium that you
already have, else it uses Edge.
"""

from __future__ import annotations

import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import pytest

pytest.importorskip("cryptography")
from phone_client import PhoneClient
from phone_world import Nexus
from test_agent_console_answers import world  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("OKTO_NEXUS_UI_CAMPAIGN") != "1", reason="Isolated browser campaign not enabled")
LOCAL_ONLY = "The app works only in your local network. To use it away from home, enter a server address in System settings."


@pytest.fixture
def opened(world):  # noqa: F811
    sync_api = pytest.importorskip("playwright.sync_api")
    with Nexus(world, on=False) as nexus, sync_api.sync_playwright() as driver, ThreadPoolExecutor(1) as phones:
        own = os.environ.get("OKTO_NEXUS_UI_BROWSER")
        browser = driver.chromium.launch(**({"executable_path": own} if own else {"channel": "msedge"}))
        page = browser.new_page()

        def answer(route):
            asked = route.request
            url = urlsplit(asked.url)
            if url.path == "/api/v1/stream":
                return route.fulfill(body=": quiet\n\n", content_type="text/event-stream")
            found = nexus.here.request(asked.method, url.path + ("?" + url.query if url.query else ""), content=asked.post_data,
                                       headers={name: value for name, value in asked.headers.items() if name in ("content-type", "x-nexus-ui")})
            route.fulfill(status=found.status_code, body=found.content, content_type=found.headers.get("content-type", ""))

        page.route("**/*", answer)
        page.goto("http://127.0.0.1/")
        yield nexus, page, sync_api.expect, lambda work: phones.submit(asyncio.run, work)
        browser.close()


def test_a_person_switches_it_on_and_connects_a_phone(opened):
    nexus, page, expect, in_background = opened
    menu = page.locator('[data-view="Phones"]')

    def new_code(button):
        with page.expect_response("**/phones/connect") as made:
            page.get_by_role("button", name=button).click()
        expect(page.get_by_test_id("qr-picture")).to_be_visible()
        return PhoneClient(made.value.json()["data"]["qr"])

    page.locator('[data-view="Advanced"]').click()
    page.get_by_role("button", name="System settings").click()
    address, save = page.get_by_label("Server address"), page.get_by_test_id("save-settings")
    expect(address).to_have_count(0)
    expect(menu).to_have_count(0)
    page.get_by_label("Enable the mobile app").check()
    expect(page.get_by_text("Without a server address, the app works only in your local network.")).to_be_visible()
    address.fill("http://relay1.example.com")
    save.click()
    expect(page.get_by_text("Enter only the name of the server")).to_be_visible()
    expect(address).to_be_focused()
    address.fill("")
    save.click()
    expect(page.get_by_text("Settings saved and applied.")).to_be_visible()
    page.get_by_role("button", name="Open Phones").click()
    expect(page.get_by_test_id("phone-server")).to_have_text(LOCAL_ONLY)

    step = page.get_by_test_id("connect-phone-step")
    phone = new_code("Connect a phone")
    expect(page.get_by_test_id("local-only")).to_have_text(LOCAL_ONLY)
    code = in_background(phone.pair())
    expect(step).to_contain_text("Ana's phone wants to connect")
    expect(page.get_by_test_id("phone-code")).to_have_text(code.result(10).replace("-", ""))
    page.get_by_role("button", name="Refuse").click()
    expect(step).to_have_text("You refused Ana's phone")
    assert in_background(phone.wait()).result(10) == {"state": "refused"}

    phone = new_code("New QR code")
    in_background(phone.pair()).result(10)
    page.keyboard.press("Escape")  # The phone still waits, and the page says so.
    page.get_by_role("button", name="Review").click()
    page.get_by_role("button", name="Allow").click()
    expect(step).to_have_text("Ana's phone can now use this Nexus")
    in_background(phone.wait()).result(10)
    assert in_background(phone.enter()).result(10).status == 200
    page.get_by_role("button", name="Done").click()
    expect(page.get_by_test_id("phone-list")).to_contain_text("Ana's phone Pixel 9")

    page.get_by_role("button", name="Remove Ana's phone").click()
    page.get_by_role("button", name="Remove", exact=True).click()
    expect(page.get_by_text("Connect your first phone")).to_be_visible()
    assert in_background(phone.enter()).result(10).json == {"refused": "removed"}


def test_a_code_that_ended_and_an_app_that_was_switched_off(opened):
    nexus, page, expect, _ = opened
    nexus.set(mobile_app_enabled=True)
    page.reload()
    page.locator('[data-view="Phones"]').click()
    page.get_by_role("button", name="Connect a phone").click()
    expect(page.get_by_test_id("qr-picture")).to_be_visible()
    nexus.set(mobile_app_enabled=False)
    nexus.set(mobile_app_enabled=True)  # The old code is gone.
    expect(page.get_by_test_id("connect-phone-step")).to_have_text("This QR code does not work any more", timeout=10_000)
    page.get_by_role("button", name="New QR code").click()
    expect(page.get_by_test_id("qr-picture")).to_be_visible()
    page.keyboard.press("Escape")
    nexus.set(mobile_app_enabled=False)
    expect(page.get_by_text("The mobile app is off.")).to_be_visible(timeout=15_000)
    expect(page.locator('[data-view="Phones"]')).to_have_count(0)
