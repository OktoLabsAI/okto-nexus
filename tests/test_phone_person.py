"""A connected phone is the person at the computer, and only the gate can say so."""

from __future__ import annotations

import ast
import asyncio
import json
import os
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
from phone_world import UI, Nexus
from test_agent_console_answers import world  # noqa: F401

import okto_nexus
from okto_nexus.adapters.inbound.http.local_request import PHONE, PhoneMark
from okto_nexus.adapters.inbound.phones.gate import CALLS, COMMAND, CONTENT, DISMISS, FILE, READ
from okto_nexus.application.phones import Session

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
SOURCE = Path(okto_nexus.__file__).parent


@pytest.fixture
def nexus(world):  # noqa: F811
    with Nexus(world) as nexus:
        yield nexus


def without_ids(value):
    return {key: item for key, item in value.items() if key in ("ok", "allowed")} | {"code": (value.get("error") or {}).get("code")}


@pytest.mark.parametrize("local_only", [True, False])
def test_each_call_gives_the_phone_what_it_gives_the_person_here(nexus, local_only):
    nexus.set(dashboard_local_only=local_only)
    queries = {"/conversations/peers": "?agent=operator", "/messages": "?agent=operator&include_body=true&page_size=50",
               "/operator/unread-count": "?since=2026-01-01T00:00:00Z&limit=100", "/handoffs": "?status=open",
               "/attention": "?category=action_required&state=active&limit=50", "/artifacts/{artifact}": "?workspace=all&include_content=true",
               "/artifacts": "?workspace=all&q=a&artifact_type=file&agents=ana&page=1&page_size=100", "/artifacts/{artifact}/content": "?workspace=all",
               "/meta-harness/artifacts": "?workspace=ghost&filename=a.txt", "/handoffs/{handoff}/cancel": "?workspace=ghost"}

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        for call in CALLS:
            path = call.path.removeprefix("/api/v1")
            target = path.replace("{harness}", "claude_code").replace("{", "").replace("}", "") + queries.get(path, "")
            body = {"action": "dismiss"} if call.kind == DISMISS else {}
            if call.kind in (READ, CONTENT):
                there = await phone.get("/api/v1" + target, line=line)
                here = nexus.here.get("/api/v1" + target)
            elif call.kind in (COMMAND, DISMISS, FILE):
                there = await phone.command(call.method, target, body, line=line)
                here = nexus.here.request(call.method, "/api/v1" + target, json=body)
            else:
                continue
            assert there.status == here.status_code and there.status not in (401, 403), (call, there.status, there.body, here.text)
            assert without_ids(there.json) == without_ids(here.json()), call
        line.close()

    asyncio.run(go())


def test_the_phone_answers_a_message_that_was_not_confirmed(nexus):
    agents = [nexus.world.agent(nexus.here, name, answers_messages=False) for name in ("Reviewer", "Writer")]
    for agent in agents:
        nexus.world.send("operator", agent, "Ready?")
    with nexus.world.deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE message_deliveries SET status='parked', attempts=5")

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        waiting = {item["agent_id"]: item for item in (await phone.get("/api/v1/attention?state=active", line=line)).json["data"]["items"]}
        for agent, action in zip(agents, ("send_again", "dismiss"), strict=True):
            path, body = f"/attention/{waiting[agent]['attention_id']}/delivery", {"action": action, "source_revision": waiting[agent]["source_revision"]}
            answer = await phone.command("POST", path, body, line=line)
            assert answer.status == 200 and answer.json["ok"] and answer.json["agent_id"] == agent, answer.body
            assert (await phone.command("POST", path, body, line=line)).status == 404
        line.close()

    asyncio.run(go())
    with nexus.world.deps.connection_factory.unit_of_work(write=False) as uow:
        assert dict(uow.connection.execute("SELECT recipient_agent_id, status FROM message_deliveries")) == dict(zip(agents, ("unread", "read"), strict=True))


def test_the_audit_names_the_phone(nexus):
    async def go():
        phone = await nexus.connect()
        assert (await phone.command("POST", "/administrator/stop")).status == 200
        return phone.phone_id

    phone_id = asyncio.run(go())
    with nexus.app.state.operator_auth.db() as db:
        rows = [tuple(row) for row in db.execute("SELECT username, action, path FROM audit ORDER BY id DESC LIMIT 1")]
    assert rows == [(f"phone {phone_id}", "POST", "/api/v1/administrator/stop")]


def test_only_the_mark_of_the_gate_counts(nexus):
    """The scope of the gate, with other things in the place of the mark."""
    async def ask(path, **more):
        sent, scope = [], {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "GET", "scheme": "https", "path": path,
                           "raw_path": path.encode(), "root_path": "", "query_string": b"", "headers": [(b"host", b"nexus.invalid")],
                           "client": None, "server": None, "state": {}, "extensions": {}}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            sent.append(message)

        await nexus.app(scope | more, receive, send)
        return sent[0]["status"], b"".join(message.get("body", b"") for message in sent)

    def call(path, **more):
        return nexus.here.portal.call(lambda: ask(path, **more))

    session = Session("p1", 0.0)
    status, body = call("/api/v1/consoles", **{PHONE: PhoneMark(session)})
    assert status == 200 and json.loads(body)["data"]["allowed"] is True

    class Imitation(PhoneMark):
        pass

    ended = Session("p1", 0.0, ended=True)
    for mark in (None, "p1", {"session": session, "phone_id": "p1"}, session, True, PhoneMark(ended), Imitation(session)):
        for path in ("/api/v1/consoles", "/api/v1/agents"):
            assert call(path, **{PHONE: mark})[0] == 401, mark
    for headers in ([(PHONE.encode(), b"p1")], [(b"x-okto-phone", b"p1")], [(b"x-forwarded-for", b"127.0.0.1")]):
        assert call("/api/v1/consoles", headers=[(b"host", b"127.0.0.1:8202"), *headers])[0] == 401
    session.ended = True
    assert call("/api/v1/consoles", **{PHONE: PhoneMark(session)})[0] == 401


def test_a_phone_cannot_change_who_may_come_in(nexus):
    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        for method, path, body in (("PATCH", "/settings", {"mobile_app_enabled": False}), ("GET", "/settings", None), ("POST", "/settings/reset", {}),
                                   ("GET", "/phones", None), ("POST", "/phones/connect", {}), ("DELETE", f"/phones/{phone.phone_id}", None),
                                   ("POST", "/operator-auth/account", {"username": "a", "password": "a-long-password-1"}), ("GET", "/info", None),
                                   ("POST", "/consoles/machines/connect", {}), ("POST", "/agents/operator/regenerate-key", {}), ("POST", "/admin/reset", {})):
            answer = await phone.get("/api/v1" + path, line=line) if method == "GET" else await phone.command(method, path, body, line=line)
            assert answer.status == 404, path
        line.close()

    asyncio.run(go())


def test_the_routes_of_the_page_are_only_for_the_person_here(nexus):
    """The same rule as for a terminal, and no other page of this browser."""
    from fastapi.testclient import TestClient

    routes = [("GET", "/phones"), ("POST", "/phones/connect"), ("POST", "/phones/pending/x/allow"), ("POST", "/phones/pending/x/refuse"),
              ("PATCH", "/phones/x"), ("DELETE", "/phones/x"), ("POST", "/phones/server/retry"), ("POST", "/phones/sign-in"), ("POST", "/phones/sign-out")]
    key = nexus.go("POST", "/agents/operator/regenerate-key")["api_key"]
    nexus.set(dashboard_local_only=False)
    there = TestClient(nexus.app, client=("192.168.0.9", 5), base_url="http://192.168.0.5:8202")
    for method, path in routes:
        body = {"name": "x"} if method == "PATCH" else None
        refused = there.request(method, "/api/v1" + path, json=body, headers=UI | {"x-api-key": key})
        assert refused.status_code == 403 and refused.headers["cache-control"] == "no-store", path
        assert there.request(method, "/api/v1" + path, json=body, headers=UI).status_code == 401
        if method != "GET":
            assert nexus.here.request(method, "/api/v1" + path, json=body).status_code == 403  # Without the header of the dashboard.
        other = nexus.here.request(method, "/api/v1" + path, json=body, headers=UI | {"Origin": "http://localhost:3000"})
        assert other.status_code == 403, path
    assert not nexus.is_open()


# -- the source ------------------------------------------------------------------

def _uses(name):
    """Files with a call of ``name``, or with ``name`` as a function that somebody else calls."""
    found = set()
    for path in SOURCE.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == name:
                found.add(path.relative_to(SOURCE).as_posix())
    return found


def test_only_the_gate_makes_the_mark():
    assert _uses("PhoneMark") == {"adapters/inbound/phones/gate.py"}


def test_each_place_that_asks_who_is_here_is_known():
    """A new place must also decide what it says to a phone. See "Every existing check" in the design."""
    http = "adapters/inbound/http/"
    assert _uses("from_this_computer") == {http + name for name in (
        "app.py", "dashboard_access.py", "operator_auth.py", "service_lifecycle.py", "dashboard_session_presentations.py", "local_request.py")}
    assert _uses("by_phone") == {http + "app.py", http + "agent_console.py"}
    assert _uses("terminal_allowed") == {http + name for name in ("agent_console.py", "routes.py", "phones.py")}
