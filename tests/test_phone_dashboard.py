"""The page "Phones" and its setting in a real browser, with a phone that really connects.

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
from phone_sign_in_server import SmallSignIn
from phone_world import Nexus, served
from test_agent_console_answers import world  # noqa: F401

pytestmark = pytest.mark.skipif(os.environ.get("OKTO_NEXUS_UI_CAMPAIGN") != "1", reason="Isolated browser campaign not enabled")
LOCAL_ONLY = "The app works only in your local network."


def launch(driver):
    own = os.environ.get("OKTO_NEXUS_UI_BROWSER")
    return driver.chromium.launch(**({"executable_path": own} if own else {"channel": "msedge"}))


@pytest.fixture
def opened(world):  # noqa: F811
    sync_api = pytest.importorskip("playwright.sync_api")
    with Nexus(world, on=False) as nexus, sync_api.sync_playwright() as driver, ThreadPoolExecutor(1) as phones:
        browser = launch(driver)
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
    save = page.get_by_test_id("save-settings")
    expect(page.get_by_test_id("mobile-settings")).to_contain_text("The app works in your local network.")
    expect(page.get_by_test_id("mobile-settings")).not_to_contain_text("sign in")
    expect(menu).to_have_count(0)
    page.get_by_label("Enable the mobile app").check()
    save.click()
    expect(page.get_by_text("Settings saved and applied.")).to_be_visible()
    page.get_by_role("button", name="Open Phones").click()
    expect(page.get_by_test_id("phone-sign-in")).to_have_text(LOCAL_ONLY)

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


def test_a_person_signs_in_and_out(world, tmp_path):  # noqa: F811
    """Over a real port, because the browser leaves the page and comes back."""
    sync_api = pytest.importorskip("playwright.sync_api")
    expect, config = sync_api.expect, world.deps.config
    with SmallSignIn(tmp_path / "sign-in") as service, sync_api.sync_playwright() as driver:
        config.mobile_sign_in_address, config.mobile_server_ca = service.address, str(service.authority)
        config.mobile_host, config.mobile_app_enabled = "127.0.0.1", True
        with served(world.deps) as address:
            browser = launch(driver)
            page = browser.new_page(ignore_https_errors=True)
            page.goto(address)
            page.locator('[data-view="Advanced"]').click()
            page.get_by_role("button", name="System settings").click()
            expect(page.get_by_text("To use it away from home too, sign in on the page Phones.")).to_be_visible()
            page.get_by_role("button", name="Open Phones").click()
            box = page.get_by_test_id("phone-sign-in")
            expect(box).to_contain_text(LOCAL_ONLY)
            for host in ("127.0.0.1", "localhost"):
                page.goto(address.replace("127.0.0.1", host) + "/#phones")
                box.get_by_role("button", name="Sign in").click()
                page.get_by_role("link", name="Continue as Ana").wait_for()
                page.go_back()
                box.get_by_role("button", name="Sign in").click()
                page.get_by_role("link", name="Continue as Ana").click()
                expect(box).to_contain_text("Signed in as ana@example.com. Connect a phone, and the app also works away from home.")
                assert page.url == address.replace("127.0.0.1", host) + "/"  # No code, and a reload does not come back to this page.
                box.get_by_role("button", name="Sign out").click()
                expect(box).to_contain_text("Using the app away from home is still in beta, for invited people. " + LOCAL_ONLY)
            # An answer of the service that is an attack.
            page.route("**/phones/sign-in", lambda route: route.fulfill(json={"data": {"address": "javascript:document.title='run'"}}))
            box.get_by_role("button", name="Sign in").click()
            expect(box.get_by_role("button", name="Sign in")).to_have_attribute("aria-disabled", "false")
            assert page.title() != "run" and page.url.endswith("/")
            browser.close()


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
