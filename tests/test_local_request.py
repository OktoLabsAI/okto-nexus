"""Nexus opens without a sign-in only for a direct call from this computer."""

import socket

import pytest
from fastapi.testclient import TestClient

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.bootstrap.dependencies import bootstrap

ACCOUNT = {"username": "ana", "password": "a-long-password-1"}


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    # Without the setting, so that only this rule decides. test_dashboard_access.py tests the setting.
    deps = bootstrap({}, ["--home", str(tmp_path_factory.mktemp("home")), "--embedding-mode", "off",
                          "--dashboard-local-only", "false"])
    return build_app(deps)


def caller(app, host="127.0.0.1:8202", peer="127.0.0.1", http_version="1.1", **headers):
    async def server(scope, receive, send):
        if scope["type"] == "http":
            scope = {**scope, "http_version": http_version, "server": ("127.0.0.1", 8202)}
        await app(scope, receive, send)

    # It does not start the app: every test here only reads the answer of the access rule.
    return TestClient(server, client=(peer, 50000), base_url="http://127.0.0.1:8202",
                      headers={"host": host} | {name.replace("_", "-"): value for name, value in headers.items()})


def access(client):
    consoles = client.get("/api/v1/consoles")
    return {
        "agents": client.get("/api/v1/agents").status_code == 200,
        "terminals": consoles.status_code == 200 and consoles.json()["data"]["allowed"],
        "local": client.get("/api/v1/operator-auth/status").json()["data"]["local"],
        # Without a running service, 503 is the answer to the person of this computer.
        "service": client.get("/api/v1/service").status_code == 503,
    }


BROWSER = {"origin": "http://127.0.0.1:8202", "sec_fetch_site": "same-origin"}


@pytest.mark.parametrize("call", [
    {}, {"host": "localhost:8202"}, {"host": "[::1]:8202", "peer": "::1"}, {"host": "127.0.1.1:8202"},
    {"peer": "::ffff:127.0.0.1"}, BROWSER, BROWSER | {"host": "localhost:8202", "origin": "http://localhost:8202"},
    # An SSH tunnel to this computer, with another port on the other side.
    {"host": "127.0.0.1:9000", "origin": "http://127.0.0.1:9000", "sec_fetch_site": "same-origin"},
    # The development server of the dashboard.
    {"host": "localhost:5202", "origin": "http://localhost:5202", "sec_fetch_site": "same-origin"},
    {"host": "localhost.:8202"}, {"user_agent": "curl/8", "x_request_id": "1"},
])
def test_a_person_or_a_program_on_this_computer_has_everything(app, call):
    assert access(caller(app, **call)) == dict.fromkeys(("agents", "terminals", "local", "service"), True)


@pytest.mark.parametrize("name", [socket.gethostname(), socket.gethostname().partition(".")[0], "0.0.0.0"])
def test_a_script_can_use_another_name_of_this_computer_but_no_terminal(app, name):
    """Another page can sometimes make such a name lead here, and a terminal is a shell."""
    client = caller(app, host=f"{name}:8202")
    assert access(client) == {"agents": True, "terminals": False, "local": True, "service": True}
    assert client.post("/api/v1/consoles/nobody/open", json={}).status_code == 403
    page = caller(app, host=f"{name}:8202", origin=f"http://{name}:8202")
    assert page.post("/api/v1/operator-auth/account", json=ACCOUNT, headers={"x-nexus-ui": "1"}).status_code == 403


@pytest.mark.parametrize("call", [
    {"http_version": "1.0"},  # nginx with its defaults, before 1.29.7.
    {"x_forwarded_for": "203.0.113.5"}, {"x_forwarded_proto": "https"}, {"x_forwarded_host": "nexus.example"},
    {"x_forwarded_port": "443"}, {"x_real_ip": "203.0.113.5"}, {"forwarded": "for=203.0.113.5"}, {"via": "1.1 proxy"},
    {"cf_connecting_ip": "203.0.113.5"}, {"cf_ray": "1"}, {"cdn_loop": "cloudflare"},
    {"tailscale_user_login": "ana@example.test"}, {"x_original_host": "nexus.example"}, {"x_client_ip": "203.0.113.5"},
    {"x_cluster_client_ip": "203.0.113.5"}, {"true_client_ip": "203.0.113.5"},
    # A proxy that keeps the address of the visitor's browser.
    {"host": "nexus.example"}, {"host": "nexus.example:8202"}, {"host": f"{socket.gethostname()}"},
    {"host": "127.0.0.1.nexus.example:8202"}, {"host": "[::1"}, {"host": ""},
    {"host": "nexus.localhost:8202"}, {"host": "nexus.localhost:8202", "origin": "http://nexus.localhost:8202"},
    {"host": "nexus.example", "sec_fetch_site": "same-origin"},
    # A page of another site, and another computer.
    {"origin": "https://evil.example"}, {"peer": "192.168.0.9"}, {"peer": "192.168.0.9", "host": "127.0.0.1:8202"},
])
def test_a_visitor_of_a_proxy_a_page_or_another_computer_has_nothing(app, call):
    client = caller(app, **call)
    assert not any(value for name, value in access(client).items() if name != "service")
    assert client.get("/api/v1/service").status_code in (401, 403)
    created = client.post("/api/v1/operator-auth/account", json=ACCOUNT, headers={"x-nexus-ui": "1"})
    assert created.status_code == 403
    assert client.post("/api/v1/consoles", json={}).status_code in (401, 403)
    assert not app.state.operator_auth.configured()


def test_two_addresses_in_one_request_are_not_local(app):
    client = caller(app)
    client.headers = [("host", "127.0.0.1:8202"), ("host", "nexus.example")]
    assert client.get("/api/v1/agents").status_code == 403


@pytest.mark.parametrize("full", ["desk", "desk.lan", "Desk.local"])
def test_the_own_network_knows_the_computer_as_local(app, monkeypatch, full):
    monkeypatch.setattr(socket, "gethostname", lambda: full)
    for name in ("desk", "desk.local", "desk.local."):
        assert access(caller(app, host=f"{name}:8202")) == {
            "agents": True, "terminals": False, "local": True, "service": True}, name
    for host in ("other.local:8202", "desk.local", "desk.local:9000", "desk.local.example:8202", "desk.local:x"):
        assert caller(app, host=host).get("/api/v1/agents").status_code == 403, host


@pytest.mark.parametrize("full", ["", "localhost", "localhost.localdomain"])
def test_a_computer_without_an_own_name_has_no_other_name(app, monkeypatch, full):
    monkeypatch.setattr(socket, "gethostname", lambda: full)
    assert caller(app).get("/api/v1/agents").status_code == 200
    for host in (".:8202", ".local:8202", "localhost.local:8202", "localhost.localdomain:8202"):
        assert caller(app, host=host).get("/api/v1/agents").status_code == 403, host


def test_a_program_learns_why_nexus_wants_a_key(app):
    for call in ({"http_version": "1.0"}, {"via": "1.1 proxy"}):
        refused = caller(app, **call).get("/api/v1/agents")
        assert refused.status_code == 401 and "HTTP/1.0" in refused.json()["error"]["message"], call
    wrong = caller(app, via="1.1 proxy", x_api_key="nxs_wrong").get("/api/v1/agents")
    assert "unknown or inactive api_key" in wrong.json()["error"]["message"]


def test_the_refusal_says_which_address_to_use(app):
    refused = caller(app, host="nexus.example").get("/api/v1/agents")
    assert refused.status_code == 403
    assert "http://127.0.0.1:8202" in refused.json()["error"]["message"]
