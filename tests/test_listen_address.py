"""Nexus can listen on one address only. Everything that it starts must get that address."""
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from okto_nexus.adapters.inbound.cli import serve
from okto_nexus.adapters.inbound.http import app as http_app
from okto_nexus.adapters.inbound.machines.listener import own_address


def reachable(host):
    try:
        with socket.create_server((host, 0), family=socket.AF_INET6 if ":" in host else socket.AF_INET):
            return True
    except (OSError, TypeError):
        return False


HOSTS = ["127.0.0.1", "0.0.0.0", "::1", "::", own_address()]


@pytest.fixture(params=HOSTS, ids=["loopback", "all", "loopback6", "all6", "network"])
def nexus(request, tmp_path, monkeypatch):
    """The real `serve` command, stopped at the end by its own server object."""
    host = request.param
    if not reachable(host):
        pytest.skip("This computer has no such address.")
    with socket.create_server(("127.0.0.1", 0)) as probe:
        port = probe.getsockname()[1]
    made, servers = {}, []
    build, start = http_app.build_app, uvicorn.Server.__init__

    def build_app(deps, **options):
        made["app"], made["managed"] = build(deps, **options), options["runtime_owner_api_url"]
        return made["app"]

    def server(self, config):
        start(self, config)
        servers.append(self)
    monkeypatch.setattr(http_app, "build_app", build_app)
    monkeypatch.setattr(uvicorn.Server, "__init__", server)
    monkeypatch.setenv("OKTO_NEXUS_CONNECTOR_VAULT", "file")
    monkeypatch.setenv("OKTO_NEXUS_CONNECTOR_HOME", str(tmp_path / "connector"))
    thread = threading.Thread(target=serve.run_serve, args=(
        ["--home", str(tmp_path / "home"), "--host", host, "--port", str(port), "--project-root", str(tmp_path)], {}))
    thread.start()
    try:
        end = time.monotonic() + 30
        while not (servers and servers[0].started):
            assert thread.is_alive() and time.monotonic() < end
            time.sleep(.05)
        yield host, made["app"], made["managed"]
    finally:
        for item in servers:
            item.should_exit = True
        thread.join(30)
        assert not thread.is_alive()


def test_harnesses_get_an_address_where_nexus_listens(nexus):
    host, app, managed = nexus
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    with httpx.Client(trust_env=False) as client:
        for address, key in (app.state.console_keys.issue("operator"), app.state.administrator_keys.issue("administrator")):
            answer = client.post(address, json=body, headers={
                "x-api-key": key, "accept": "application/json, text/event-stream"})
            assert answer.status_code == 200 and '"inputSchema"' in answer.text, answer.text[:200]
        assert client.get(managed + "/healthz").status_code == 200
        shown = client.get(managed + "/api/v1/operator-auth/status").json()["data"]
        if host == own_address():
            # No loopback address: Nexus takes nobody for the person at this computer.
            assert shown["local_address"] is None and not shown["local"]
        else:
            assert client.get(shown["local_address"] + "/api/v1/operator-auth/status").json()["data"]["local"]
