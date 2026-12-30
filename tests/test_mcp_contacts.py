"""A harness that joins through MCP is shown as connected, and a passive read still writes nothing."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.http.mcp_contacts import McpContacts, client_name
from okto_nexus.bootstrap.dependencies import bootstrap

HEADERS = {"accept": "application/json, text/event-stream"}


def initialize(info):
    return {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": info}}


def test_start_of_a_session_is_a_contact_but_not_activity(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
    with TestClient(build_app(deps), base_url="http://127.0.0.1:8202", client=("127.0.0.1", 50000)) as client:
        key = client.post("/api/v1/agents", json={"agent_id": "laptop"}).json()["data"]["api_key"]

        def row():
            items = client.get("/api/v1/agents").json()["data"]["items"]
            return next(item for item in items if item["agent_id"] == "laptop")

        body = initialize({"name": "claude-code", "version": "2"})
        assert row()["mcp"] is None
        assert client.post("/mcp", json=body, headers=HEADERS).status_code == 401
        assert client.post("/mcp", json=body, headers=HEADERS | {"x-api-key": "nxs_" + "0" * 48}).status_code == 401
        assert row()["mcp"] is None

        assert client.post("/mcp", json=body, headers=HEADERS | {"x-api-key": key}).status_code == 200
        first = row()
        assert first["mcp"]["client"] == "claude-code" and first["mcp"]["at"]
        assert first["last_seen_at"] is None

        # A later request does not repeat the client's name.
        listing = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
        client.post("/mcp", json=listing, headers=HEADERS | {"x-api-key": key})
        assert row()["mcp"]["client"] == "claude-code"
        assert row()["mcp"]["at"] >= first["mcp"]["at"]


@pytest.mark.parametrize("rpc, expected", [
    (initialize({"name": "pi", "title": "Pi"}), "Pi"),
    (initialize({"name": "a\x1b[31m\nb"}), "a[31mb"),
    (initialize({"name": "x" * 500}), "x" * 80),
    (initialize({"name": 3}), None),
    (initialize(None), None),
    ({"method": "tools/list", "params": {"clientInfo": {"name": "pi"}}}, None),
    ([], None), (None, None),
])
def test_client_name_is_short_display_text(rpc, expected):
    assert client_name(rpc) == expected


def test_contacts_are_copies():
    contacts = McpContacts()
    contacts.record("a", "t1", "Pi")
    contacts.get("a")["client"] = "changed"
    assert contacts.get("a") == {"at": "t1", "client": "Pi"}
    assert contacts.get("b") is None
