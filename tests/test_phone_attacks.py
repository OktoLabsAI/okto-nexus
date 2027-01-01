"""What somebody could try: around the gate, on the way between, with the QR code of another person, and at the main port."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import os
import sqlite3
import uuid
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
from fastapi.testclient import TestClient
from phone_client import Terminal
from phone_relay_server import SmallRelay
from phone_world import UI, Nexus, until
from starlette.requests import HTTPConnection
from test_agent_console_answers import world  # noqa: F401

import okto_nexus.domain.phones as rules
from okto_nexus.adapters.inbound.http import identity_ctx
from okto_nexus.adapters.inbound.http.app import _loopback_trust_ok
from okto_nexus.adapters.inbound.http.dashboard_access import signed_in_operator
from okto_nexus.adapters.inbound.http.local_request import from_this_computer, is_loopback, through_proxy
from okto_nexus.adapters.inbound.http.operator_auth import COOKIE
from okto_nexus.adapters.inbound.phones import port as port_module

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
STOP = "/administrator/stop"


@pytest.fixture
def nexus(world):  # noqa: F811
    with Nexus(world) as nexus:
        yield nexus


def times(nexus, path=STOP):
    """How often the application did it."""
    with nexus.app.state.operator_auth.db() as db:
        return db.execute("SELECT count(*) FROM audit WHERE path = ?", ("/api/v1" + path,)).fetchone()[0]


class Middle:
    """Somebody on the way, for example the server. It sees only sealed bytes, and ``change`` decides what it does with them."""

    def __init__(self, phone):
        self._phone, self.seen, self.free = phone, bytearray(), asyncio.Event()
        self.free.set()
        self.change = None

    async def __aenter__(self):
        self._home = self._phone.addresses
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self._phone.addresses = [f"127.0.0.1:{self._server.sockets[0].getsockname()[1]}"]
        return self

    async def __aexit__(self, *error):
        self._phone.addresses = self._home
        self._server.close()

    async def _client(self, reader, writer):
        host, _, port = self._home[0].rpartition(":")
        far = await asyncio.open_connection(host, int(port))

        async def to_nexus():
            while data := await reader.read(65536):
                await self.free.wait()
                for part in self.change(data) if self.change else [data]:
                    if part is None:  # It cuts here.
                        far[1].close()
                        return writer.close()
                    far[1].write(part)
            far[1].close()

        async def to_phone():
            while data := await far[0].read(65536):
                self.seen += data
                writer.write(data)
            writer.close()

        await asyncio.gather(to_nexus(), to_phone(), return_exceptions=True)


def sealed(data):
    """The sizes of the TLS records. Everybody on the way sees them."""
    sizes = []
    while len(data) >= 5:
        size = int.from_bytes(data[3:5], "big")
        sizes.append(size)
        data = data[5 + size:]
    return sizes


# -- the gate -----------------------------------------------------------------------

def test_a_method_with_the_name_of_the_websocket_does_not_pass(nexus):
    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        found = await line.ask("WS", "/api/v1/consoles/ghost/stream", headers=[phone.bearer])
        assert found.status == 404 and found.json["error"]["message"] == "Nexus does not have this for a phone."
        line.close()

    asyncio.run(go())


def test_a_websocket_opens_only_the_terminal(nexus):
    async def go():
        phone = await nexus.connect()
        for path in ("/api/v1/stream", "/api/v1/agents", "/phone/v1/pair", "/phone/v1/forget", f"/phone/v1/command/{uuid.uuid4()}", "/mcp", "/",
                     "/api/v1/runtime-management/attachments/x/stream", "/api/v1/consoles/a%2Fb/stream", "//api/v1/consoles/ghost/stream",
                     "/api/v1/consoles/ghost/stream/", "/api/v1/consoles/ghost/%73tream/x", "/v1/runtime/executors/x/link"):
            found = (await Terminal(await phone.line()).open(path, [phone.bearer])).refused
            assert (found.status, found.json["error"]["code"]) == (404, "NOT_FOUND"), path
        assert nexus.phones()["phones"][0]["last_seen_at"]

    asyncio.run(go())


def test_paths_with_another_form_on_the_real_port(nexus):
    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        for path in ("/api/v1/agents%00", "/api/v1/%2e%2e/v1/settings", "/api/v1/agents/..%2fsettings", "/api/v1/agents;/settings", "/api/v1/agents%3Fx",
                     "/api/v1/agents%23x", "/api/v1/agents%0d%0aX:1", "/api/v1/artifacts/%252e%252e", "/api/v1/artifacts/a%5cb", "/%61pi/v1/settings",
                     "http://127.0.0.1:8202/api/v1/settings", "/api/v1/consoles/../settings", "/api/v1/agents%E2%80%A8", "*"):
            found = await line.ask("GET", path, headers=[phone.bearer])
            assert (found.status, found.json["error"]["code"]) == (404, "NOT_FOUND"), path
        assert (await line.ask("GET", "/%61pi/v1/agents", headers=[phone.bearer])).status == 200  # The same path in other letters.
        line.close()

    asyncio.run(go())


# -- the QR code of another person, and the places of a phone ------------------------------

def test_a_phone_has_four_connections_also_before_it_is_allowed(nexus):
    """Who saw the QR code is not allowed yet, and must not take all files of this process."""
    async def go():
        phone, lines = await nexus.pair(), []
        connections = nexus.app.state.phones.port.connections
        for _ in range(12):
            lines.append(await phone.line())
            await lines[-1].send("POST", "/phone/v1/wait", json.dumps({"id": phone.binding}).encode())
        await until(lambda: len(connections) <= 4)
        nexus.go("POST", f"/phones/pending/{nexus.pending['id']}/allow")
        found = (await lines[-1].answer()).json
        assert found["state"] == "allowed"
        phone.phone_id = found["phone"]
        for _ in range(12):
            lines.append(await phone.line())
            assert (await phone.enter(line=lines[-1])).status == 200
        await until(lambda: len(connections) <= 4)
        assert (await phone.get("/api/v1/agents", line=lines[-1])).status == 200
        nexus.go("DELETE", f"/phones/{phone.phone_id}")
        await until(lambda: not connections)
        for line in lines:
            line.close()

    asyncio.run(go())


def test_a_part_of_a_request_does_not_keep_a_connection(nexus, monkeypatch):
    monkeypatch.setattr(port_module, "_QUIET_SECONDS", 0.4)

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        assert (await phone.get("/api/v1/agents", line=line)).status == 200
        line.writer.write(b"GET /api/v1/agents HTTP/1.1\r\nHost: nexus")
        assert await line.ended(3)
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        assert (await events.event()).status_code == 200 and not await events.ended(1)
        events.close()

    asyncio.run(go())


def test_a_terminal_that_was_replaced_types_nothing_after_the_end(nexus, monkeypatch):
    """Nexus gives it some seconds to hear why. The person can remove the phone in this time."""
    monkeypatch.setattr(port_module, "_LEAVE_SECONDS", 60)

    async def go():
        phone = await nexus.connect()
        agent = nexus.world.agent(nexus.here, "Shop")
        assert (await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})).status == 200
        old, new = await phone.terminal(agent), await phone.terminal(agent)
        await asyncio.to_thread(nexus.go, "DELETE", f"/phones/{phone.phone_id}")
        assert await new.line.ended(3)
        old.send(type="input", data="AFTER-THE-END\r", time=phone.now())
        await asyncio.sleep(0.5)
        viewer = await asyncio.to_thread(nexus.here.portal.call, nexus.app.state.agent_console.attach, agent)
        seen = [await asyncio.to_thread(nexus.here.portal.call, viewer.read) for _ in range(2)]
        assert "AFTER-THE-END" not in str(seen)
        old.line.close()

    asyncio.run(go())


# -- somebody on the way ------------------------------------------------------------------

def test_the_size_of_an_answer_says_little(nexus):
    """The headers and the body travel in own records, so only the body itself can hide its size."""
    for i in range(12):
        nexus.world.agent(nexus.here, f"Agent {i}")

    async def go():
        phone = await nexus.connect()
        async with Middle(phone) as middle:
            line, sizes = await phone.line(), set()
            for _ in range(12):
                middle.seen.clear()
                found = await phone.get("/api/v1/agents", [("Accept-Encoding", "gzip")], line=line)
                assert found.headers["content-encoding"] == "gzip"
                sizes.add(max(sealed(middle.seen)))
            assert len(sizes) > 6
            line.close()

    asyncio.run(go())


def test_what_somebody_holds_back_does_not_run_later(nexus, monkeypatch):
    monkeypatch.setattr(rules, "FRESH_MILLISECONDS", 500)

    async def go():
        phone = await nexus.connect()
        agent = nexus.world.agent(nexus.here, "Shop")
        assert (await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})).status == 200
        async with Middle(phone) as middle:
            async def held(answer):
                middle.free.clear()
                work = asyncio.create_task(answer())
                await asyncio.sleep(0.8)
                middle.free.set()
                return await work

            line = await phone.line()
            late = await held(lambda: phone.command("POST", STOP, line=line))
            assert (late.status, late.json["error"]["code"], times(nexus)) == (409, "COMMAND_EXPIRED", 0)
            number, head = str(uuid.uuid4()), await phone.line()
            headers = "".join(f"{name}: {value}\r\n" for name, value in phone.command_headers(number))
            head.writer.write(f"POST /api/v1{STOP} HTTP/1.1\r\nHost: x\r\n{headers}Content-Length: 2\r\n\r\n".encode())
            await asyncio.sleep(0.8)  # Only the body is late.
            head.writer.write(b"{}")
            refusal = await asyncio.wait_for(head.reader.readuntil(b"COMMAND_EXPIRED"), 10)
            assert refusal.startswith(b"HTTP/1.1 409 ") and times(nexus) == 0
            assert (await phone.get(f"/phone/v1/command/{number}")).json == {"state": "unknown"}
            terminal = await phone.terminal(agent)
            middle.free.clear()
            terminal.send(type="input", data="HELD-BACK\r", time=phone.now())
            await asyncio.sleep(0.8)
            middle.free.set()
            seen = await terminal.until(lambda seen: False)
            assert seen[-1] == 4408 and "HELD-BACK" not in str(seen)

    asyncio.run(go())


def test_a_command_that_somebody_cuts_anywhere_runs_once(nexus):
    async def go():
        phone = await nexus.connect()
        async with Middle(phone) as middle:
            line = await phone.line()
            assert (await phone.get("/api/v1/agents", line=line)).status == 200  # Now TLS is ready.
            sent = []
            middle.change = lambda data: sent.append(len(data)) or [data]
            assert (await phone.command("POST", STOP, line=line)).status == 200
            line.close()
            for cut in [*range(0, sum(sent), 97), sum(sent) - 1, sum(sent)]:
                middle.change, before, number = None, times(nexus), str(uuid.uuid4())
                line = await phone.line()
                assert (await phone.get("/api/v1/agents", line=line)).status == 200
                middle.change = lambda data, cut=cut: [data[:cut], None]
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(3):
                        await phone.command("POST", STOP, number=number, line=line)
                line.close()
                middle.change = None
                await until(lambda: not nexus.app.state.phones.commands._running)
                state = (await phone.get(f"/phone/v1/command/{number}")).json["state"]
                again = await phone.command("POST", STOP, number=number)
                assert again.status == 200 and times(nexus) == before + 1, cut
                assert (state, again.headers.get("okto-repeated")) in (("done", "1"), ("unknown", None)), cut

    asyncio.run(go())


def test_another_order_of_the_records_ends_the_connection(nexus):
    async def go():
        phone = await nexus.connect()
        async with Middle(phone) as middle:
            line, kept = await phone.line(), []
            assert (await phone.get("/api/v1/agents", line=line)).status == 200  # Now TLS is ready.

            def turned(data):
                kept.append(data)
                return kept[::-1] if len(kept) == 2 else []

            middle.change = turned
            line.http.start_next_cycle()
            await line.send("POST", "/api/v1" + STOP, headers=phone.command_headers())
            await asyncio.sleep(0.2)
            line.writer.write(b"GET / HTTP/1.1\r\n")
            assert await line.ended(3) and len(kept) == 2 and times(nexus) == 0

    asyncio.run(go())


# -- the main port ------------------------------------------------------------------------

def _allowed_in_0_6_2(connection) -> bool:
    """``agent_console._allowed`` before there were phones."""
    return bool(from_this_computer(connection) or (
        connection.app.state.deps.config.console_remote_enabled and connection.url.scheme in ("https", "wss") and signed_in_operator(connection)))


def _status_in_0_6_2(request) -> int:
    """What ``ApiKeyAuthMiddleware`` said to a call of the API without a key."""
    human = request.app.state.operator_auth.resolve(request.cookies.get(COOKIE))
    if not (human or request.client is not None and is_loopback(request.client.host) and not through_proxy(request)):
        return 401
    return 200 if human or from_this_computer(request, by_name=True) and _loopback_trust_ok(request) else 403


def test_nobody_else_got_more_rights(nexus):
    """The app is on and a phone is connected. Everybody else gets what 0.6.2 gave, also with the headers of a phone."""
    phone, app, config = nexus.connected(), nexus.app, nexus.world.deps.config
    app.state.operator_auth.configure("ana", "a-long-password-1", local=True)
    cookie = ("cookie", f"{COOKIE}={app.state.operator_auth.login('ana', 'a-long-password-1')}")
    imitation = [("okto_nexus.phone", phone.phone_id), ("x-okto-phone", phone.phone_id), ("okto-command", str(uuid.uuid4())), ("okto-time", str(phone.now()))]

    async def ask(kind, path, scheme, client, headers, method="GET", body=b""):
        scope = {"type": kind, "asgi": {"version": "3.0"}, "http_version": "1.1", "scheme": scheme, "path": path, "raw_path": path.encode(), "root_path": "",
                 "query_string": b"", "headers": [(name.encode(), value.encode()) for name, value in headers], "client": client,
                 "server": ("192.168.0.5", 8202), "state": {"connection": None, "okto_nexus.phone": phone.phone_id}, "extensions": {}, "app": app}
        scope |= {"method": method} if kind == "http" else {"subprotocols": []}
        first, sent = [{"type": "websocket.connect"} if kind == "websocket" else {"type": "http.request", "body": body}], []

        async def receive():
            return first.pop() if first else await asyncio.Event().wait()

        async def send(message):
            sent.append(message)

        await app(dict(scope), receive, send)
        return HTTPConnection(scope), sent[0].get("status") or sent[0]["code"], b"".join(message.get("body", b"") for message in sent)

    async def everybody():
        seen = {200: 0, 401: 0, 403: 0, 4403: 0, 4404: 0, True: 0, False: 0}
        for local_only, remote, secure in itertools.product((True, False), repeat=3):
            config.dashboard_local_only, config.console_remote_enabled = local_only, remote
            for client, host in itertools.product((("127.0.0.1", 5), ("192.168.0.9", 5), ("192.168.0.5", 5), None),
                                                  ("127.0.0.1:8202", "192.168.0.5:8202", "nexus.invalid")):
                own = ("origin", f"{'https' if secure else 'http'}://{host}")
                for more in ([], [own], [cookie, own], imitation, [*imitation, own], [("x-forwarded-for", "127.0.0.1"), own], [("origin", "https://evil.example")]):
                    given, web = [("host", host), *more], "https" if secure else "http"
                    connection, status, body = await ask("http", "/api/v1/consoles", web, client, given)
                    cross = cookie in more and status == 403 and local_only and not from_this_computer(connection, by_name=True)
                    assert cross or status == _status_in_0_6_2(connection), (local_only, remote, web, client, given)
                    seen[status] += 1
                    if status == 200:
                        assert json.loads(body)["data"]["allowed"] is _allowed_in_0_6_2(connection), (local_only, remote, web, client, given)
                        seen[json.loads(body)["data"]["allowed"]] += 1
                    connection, code, _ = await ask("websocket", "/api/v1/consoles/ghost/stream", web.replace("http", "ws"), client, given)
                    assert code == (4404 if own in more and _allowed_in_0_6_2(connection) else 4403), (local_only, remote, web, client, given)
                    seen[code] += 1
                    _, status, _ = await ask("http", "/api/v1/settings", web, client, [*given, ("content-type", "application/json")], "PATCH",
                                             b'{"mobile_app_enabled":"maybe"}')
                    assert status in (401, 403) or _allowed_in_0_6_2(connection), (local_only, remote, web, client, given)
        assert all(seen.values()), seen

    nexus.here.portal.call(everybody)


def test_an_agent_with_its_key_connects_no_phone(nexus):
    """The rule of the terminals: the key of an agent is not the person, also on this computer."""
    phone = nexus.connected()
    key = nexus.go("POST", "/agents", {"agent_id": "bob"})["api_key"]
    for method, path in (("GET", "/phones"), ("POST", "/phones/connect"), ("POST", "/phones/pending/x/allow"), ("POST", "/phones/pending/x/refuse"),
                         ("PATCH", f"/phones/{phone.phone_id}"), ("DELETE", f"/phones/{phone.phone_id}"), ("POST", "/phones/server/retry"), ("POST", "/phones/sign-in"),
                         ("POST", "/phones/sign-out"), ("PATCH", "/settings")):
        body = {"name": "x"} if path.startswith("/phones/") else {"mobile_app_enabled": False}
        for headers in ({"x-api-key": key}, {"authorization": f"Bearer {key}"}):
            refused = nexus.here.request(method, "/api/v1" + path, json=body if method == "PATCH" else None, headers=UI | headers)
            assert (refused.status_code, refused.json()["error"]["code"]) == (403, "PERMISSION_DENIED"), path
    assert [found["name"] for found in nexus.phones()["phones"]] == ["Ana's phone"]


def test_a_phone_does_not_get_the_identity_of_who_opened_the_port(nexus, monkeypatch):
    """A connection starts with the context of the request that opened the port, for example an operator with a key."""
    key, seen, service = nexus.go("POST", "/agents/operator/regenerate-key")["api_key"], [], nexus.app.state.agent_console
    real = service.describe

    async def describe():
        seen.append((identity_ctx.current_agent.get(), identity_ctx.current_operator.get(), identity_ctx.administrator_call.get()))
        return await real()

    monkeypatch.setattr(service, "describe", describe)
    monkeypatch.setitem(UI, "x-api-key", key)

    async def go():
        phone = await nexus.connect()
        assert (await phone.get("/api/v1/consoles")).status == 200

    asyncio.run(go())
    assert seen == [(None, None, False)]


def test_the_main_port_knows_no_phone(nexus):
    phone = nexus.connected()
    there = TestClient(nexus.app, client=("192.168.0.9", 5), base_url="http://192.168.0.5:8202")
    for client in (nexus.here, there):
        for path in ("pair", "number", "wait", "challenge", "enter", "forget"):
            assert client.post(f"/phone/v1/{path}", json={"phone": phone.phone_id}).status_code in (401, 404, 405), path
        for more in ({"headers": {"authorization": f"Bearer {phone.session}"}}, {"headers": {"x-api-key": phone.session}}, {"params": {"api_key": phone.session}}):
            assert client.get("/api/v1/agents", **more).status_code == 401
            assert client.post("/api/v1" + STOP, **more).status_code == 401
    assert times(nexus) == 0


# -- secrets ----------------------------------------------------------------------------------

def test_secrets_stay_where_they_belong(world, tmp_path, caplog):  # noqa: F811
    """Not in a log at any level, not in the events, not in a file, and not in what the page or a phone reads."""
    for name in (None, "uvicorn", "uvicorn.error", "uvicorn.access", "asyncio", "okto_nexus"):
        caplog.set_level(1, logger=name)
    ticket = "1893456000.this-is-the-ticket"

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with Nexus(world, mobile_server_ca=str(relay.authority), mobile_server_address=relay.address, mobile_server_ticket=ticket) as nexus:
                phone = await nexus.connect()
                secrets = {ticket, phone.qr["s"][0], phone.qr["p"][0], phone.relay_pass, phone.session, phone.challenge, phone.number}
                await until(lambda: nexus.phones()["server"]["state"] == "connected")
                agent = world.agent(nexus.here, "Shop")
                assert (await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})).status == 200
                terminal = await phone.terminal(agent)
                terminal.send(type="input", data="TYPED-SECRET\r", time=phone.now())
                await terminal.until(lambda seen: "TYPED-SECRET" in str(seen))
                assert (await phone.command("POST", f"/consoles/{agent}/ask", {"text": "ASKED-SECRET"})).status == 200
                answers = [(await phone.get("/api/v1" + path)).body.decode() for path in ("/agents", "/consoles", "/consoles/machines", "/administrator", "/team")]
                answers += [nexus.here.get("/api/v1" + path).text for path in ("/phones", "/settings", "/info", "/events?project_root=" + str(world.project))]
                phone.session = "wrong"
                await phone.get("/api/v1/agents")
                await phone.post("/phone/v1/enter", {"phone": phone.phone_id, "challenge": "x", "proof": "x"})
                terminal.line.close()
                return nexus.world.deps.config, secrets, answers

    config, secrets, answers = asyncio.run(asyncio.wait_for(go(), 60))
    home = Path(config.home_dir)
    with sqlite3.connect(config.db_path) as db:
        phones = "".join(map(str, db.execute("SELECT * FROM phones")))
        rows = "\n".join(line for line in db.iterdump() if not line.startswith('INSERT INTO "phones"'))
    assert sum(secret in phones for secret in secrets) == 1  # Only the pass of the relay, which each entry gives back.
    files = "".join(path.read_text(errors="replace") for path in home.rglob("*") if path.is_file() and path.name.partition(".db")[0] != "nexus"
                    and path.suffix != ".pem")
    for secret in secrets:
        for place in (caplog.text, rows, files, *answers):
            assert secret not in place
    assert "TYPED-SECRET" not in caplog.text + rows and "ASKED-SECRET" not in caplog.text and "PRIVATE KEY" not in caplog.text + rows + files
    for path in home.rglob("*.pem"):
        assert path.stat().st_mode & 0o077 == 0, path
