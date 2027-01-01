"""``dashboard_local_only``: other computers cannot open the dashboard. Agents still can work."""
import socket

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from starlette.websockets import WebSocketDisconnect  # noqa: E402

from okto_nexus.adapters.inbound.http.app import build_app  # noqa: E402
from okto_nexus.adapters.inbound.http.operator_auth import COOKIE  # noqa: E402
from okto_nexus.bootstrap.dependencies import bootstrap  # noqa: E402

HERE, THERE = ("127.0.0.1", 50000), ("192.168.0.9", 50001)
NEXUS = "http://192.168.0.5:8202"
ACCOUNT = {"username": "ana", "password": "a-long-password-1"}
UI = {"x-nexus-ui": "1"}
SETTING = "/api/v1/settings"


@pytest.fixture
def app(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
    return build_app(deps, bind_host="0.0.0.0", bind_port=8202)


@pytest.fixture
def here(app):
    with TestClient(app, client=HERE, base_url="http://127.0.0.1:8202") as client:
        assert client.post("/api/v1/operator-auth/account", json=ACCOUNT, headers=UI).status_code == 200
        yield client


def other(app, address=THERE, base=NEXUS):
    return TestClient(app, client=address, base_url=base)


def allow(here, others):
    response = here.patch(SETTING, json={"dashboard_local_only": not others}, headers=UI)
    assert response.status_code == 200, response.text


def test_it_is_on_from_the_start_and_the_person_here_loses_nothing(app, here):
    assert app.state.deps.config.dashboard_local_only is True
    for path in ("/", "/api/v1/agents", SETTING, "/api/v1/consoles", "/api/v1/operator-auth/status"):
        assert here.get(path).status_code == 200, path
    assert here.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI).status_code == 200
    assert here.get("/api/v1/agents").status_code == 200


def test_another_computer_gets_no_page_and_no_sign_in(app, here):
    there = other(app)
    page = there.get("/")
    assert page.status_code == 403 and "http://127.0.0.1:8202" in page.text and "/assets/" not in page.text
    for path in ("/assets/index.js", "/logos/nexus-wordmark-dark.svg", "/api/v1/operator-auth/status"):
        assert there.get(path).status_code == 403, path
    refused = there.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "DASHBOARD_LOCAL_ONLY"
    assert COOKIE not in there.cookies
    assert there.get("/api/v1/agents").status_code == 401


@pytest.mark.parametrize("bind, address", [
    ("0.0.0.0", "http://127.0.0.1:8202"), ("::", "http://[::1]:8202"), ("192.168.0.5", "http://192.168.0.5:8202"),
])
def test_the_page_shows_an_address_that_nexus_listens_on(app, here, bind, address):
    app.state.bind_host = bind
    page = other(app).get("/")
    assert page.status_code == 403 and f"<code>{address}</code>" in page.text


def test_a_proxy_here_does_not_open_it_for_its_visitors(app, here):
    for headers in ({"Host": "nexus.example.com"}, {"X-Forwarded-For": "192.0.2.9"}, {"CF-Ray": "1"}):
        visitor = other(app, HERE, "http://127.0.0.1:8202")
        assert visitor.get("/", headers=headers).status_code == 403, headers
        assert visitor.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI | headers).status_code == 403


def test_the_setting_opens_and_closes_it_without_a_restart(app, here):
    allow(here, others=True)
    there = other(app)
    page = there.get("/")
    assert page.status_code == 200 and page.headers["cache-control"] == "no-cache"
    assert there.get("/api/v1/agents").status_code == 401
    assert there.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI).status_code == 200
    assert there.get("/api/v1/agents").status_code == 200
    allow(here, others=False)
    # The session of the open window stops at once. It is not deleted, so it works again later.
    refused = there.get("/api/v1/agents")
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "DASHBOARD_LOCAL_ONLY"
    assert there.patch(SETTING, json={"dashboard_local_only": False}, headers=UI).status_code == 403
    with pytest.raises(WebSocketDisconnect) as closed:
        with there.websocket_connect(NEXUS.replace("http", "ws") + "/api/v1/consoles/a/stream",
                                     headers={"Origin": NEXUS, "Cookie": f"{COOKIE}={there.cookies[COOKIE]}"}):
            pass
    assert closed.value.code == 4403
    allow(here, others=True)
    assert there.get("/api/v1/agents").status_code == 200


def test_it_also_closes_terminals_that_https_would_allow(app, here):
    """Only this option can refuse here: remote terminals are on, over HTTPS, with a sign-in."""
    app.state.deps.config.console_remote_enabled = True
    allow(here, others=True)
    base = NEXUS.replace("http", "https")
    there = other(app, base=base)
    assert there.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI | {"Origin": base}).status_code == 200
    headers = {"Origin": base, "Cookie": f"{COOKIE}={there.cookies[COOKIE]}"}

    def close_code():
        with pytest.raises(WebSocketDisconnect) as closed:
            with there.websocket_connect(base.replace("https", "wss") + "/api/v1/consoles/a/stream", headers=headers) as ws:
                ws.receive_text()
        return closed.value.code

    assert close_code() != 4403  # It has no agent with this name.
    allow(here, others=False)
    assert close_code() == 4403


def test_the_key_of_the_operator_cannot_open_it_from_another_computer(app, here):
    answer = here.post("/api/v1/agents/operator/regenerate-key", headers=UI)
    assert answer.status_code == 200, answer.text
    key, there = {"x-api-key": answer.json()["data"]["api_key"]}, other(app)
    refused = there.patch(SETTING, json={"dashboard_local_only": False}, headers=key)
    assert refused.status_code == 403 and refused.json()["error"]["code"] == "DASHBOARD_LOCAL_ONLY"
    assert there.get("/").status_code == 403
    assert there.patch(SETTING, json={"console_message_choice": True}, headers=key).status_code == 200
    assert here.patch(SETTING, json={"dashboard_local_only": False}, headers=key).status_code == 200
    assert there.get("/").status_code == 200


def test_the_network_address_works_on_the_same_computer(app, here, monkeypatch):
    """The person sits here and uses the address of the network. The sign-in stays."""
    monkeypatch.setattr(socket, "gethostname", lambda: "Desk.local")
    for base in (NEXUS, "http://desk.local:8202"):
        same = TestClient(_served_at(app, "192.168.0.5"), client=("192.168.0.5", 50002), base_url=base)
        assert same.get("/").status_code == 200, base
        assert same.get("/api/v1/agents").status_code == 401
        assert same.post("/api/v1/operator-auth/login", json=ACCOUNT, headers=UI).status_code == 200
        assert same.get("/api/v1/agents").status_code == 200
    proxied = TestClient(_served_at(app, "192.168.0.5"), client=("192.168.0.5", 50002), base_url=NEXUS)
    assert proxied.get("/", headers={"Via": "1.1 proxy"}).status_code == 403


def _served_at(app, address):
    async def served(scope, receive, send):
        await app(scope | {"server": (address, 8202)} if "server" in scope else scope, receive, send)
    return served


def test_an_agent_on_another_computer_keeps_working(app, here):
    key = here.post("/api/v1/agents", json={"agent_id": "far", "display_name": "Far"}, headers=UI).json()["data"]["api_key"]
    there = other(app)
    assert there.get("/api/v1/agents", headers={"x-api-key": key}).status_code == 200
    assert there.get("/healthz").status_code == 200
    call = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}
    # MCP accepts only the names of its own computer.
    answer = other(app, base="http://127.0.0.1:8202").post("/mcp/", json=call, headers={
        "Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"})
    assert answer.status_code == 200, answer.text


def test_the_start_can_open_it(tmp_path):
    deps = bootstrap({"OKTO_NEXUS_DASHBOARD_LOCAL_ONLY": "false"}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
    assert other(build_app(deps)).get("/").status_code == 200
