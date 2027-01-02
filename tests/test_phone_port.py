"""Port 8211 with real TLS, HTTP and WebSocket, and phones that connect to it."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import ssl
import threading
import time
import uuid

import pytest

pytest.importorskip("cryptography")
import h11
from phone_client import Line, OtherComputer, PhoneClient
from phone_world import Nexus, until
from test_agent_console_answers import world  # noqa: F401

from okto_nexus.adapters.inbound.phones import port as port_module

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


@pytest.fixture
def nexus(world):  # noqa: F811
    with Nexus(world) as nexus:
        yield nexus


def raw(nexus, *, most=ssl.TLSVersion.TLSv1_3):
    context = PhoneClient._context()
    context.minimum_version, context.maximum_version = ssl.TLSVersion.TLSv1_2, most
    return asyncio.open_connection("127.0.0.1", nexus.port, ssl=context, server_hostname="nexus.invalid")


# -- the port ------------------------------------------------------------------

def test_the_port_is_open_only_while_somebody_can_use_it(nexus):
    async def go():
        assert not nexus.is_open_now()
        phone = await nexus.connect()
        assert nexus.is_open_now()
        nexus.go("DELETE", f"/phones/{phone.phone_id}")
        assert nexus.is_open_now()  # The phone must learn it.
        phone.challenge = None
        assert ((found := await phone.enter()).status, found.json) == (401, {"refused": "removed"})
        nexus.app.state.phones.service._old_passes.clear()  # 30 seconds later.
        nexus.app.state.phones.service.on_change()
        await until(lambda: not nexus.is_open_now())

    def is_open_now():
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", nexus.port)) == 0

    nexus.is_open_now = is_open_now
    asyncio.run(go())


def test_only_tls_1_3_with_the_certificate_of_nexus(nexus):
    async def go():
        phone = await nexus.connect()
        with pytest.raises(OSError):
            await raw(nexus, most=ssl.TLSVersion.TLSv1_2)
        line = await phone.line()
        assert line.writer.get_extra_info("ssl_object").version() == "TLSv1.3"
        line.close()
        nexus.go("POST", "/consoles/machines/connect")
        reader, writer = await asyncio.open_connection("127.0.0.1", nexus.world.deps.config.machine_port, ssl=PhoneClient._context(),
                                                       server_hostname="nexus.invalid")
        phone.addresses = [f"127.0.0.1:{nexus.world.deps.config.machine_port}"]
        (await phone.line()).close()  # The port of the computers has the same one.
        writer.close()
        phone.fingerprint = "00" * 32
        with pytest.raises(OtherComputer):
            await phone.line()

    asyncio.run(go())


def test_another_program_has_the_port(world):  # noqa: F811
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        with Nexus(world, mobile_port=other.getsockname()[1]) as nexus:
            refused = nexus.go("POST", "/phones/connect", status=409)
            assert "--mobile-port" in refused["message"] and str(nexus.port) in refused["message"]
            assert nexus.phones()["expects_seconds"] == 0
            nexus.go("GET", "/agents")
        other.close()
    world.start_again()
    with Nexus(world, mobile_port=nexus.port) as nexus:
        assert nexus.connected().session


def test_the_phone_app_in_order(nexus):
    """One connection, as the app uses it."""
    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        first = await phone.get("/api/v1/agents", line=line)
        number = str(uuid.uuid4())
        made = [await phone.command("POST", "/consoles", {"name": "Shop", "harness": "claude_code", "project_root": str(nexus.world.project)},
                                    number=number, line=line) for _ in range(2)]
        assert first.status == 200 and [answer.status for answer in made] == [200, 200] and made[0].json == made[1].json
        assert "okto-repeated" not in made[0].headers and made[1].headers["okto-repeated"] == "1"
        assert "shop" in {row["agent_id"] for row in (await phone.get("/api/v1/consoles", line=line)).json["data"]["items"]}
        assert not {"server", "date"} & set(first.headers)
        shown = nexus.phones()["phones"][0]
        assert shown["online"] and shown["id"] == phone.phone_id and shown["app_version"] == "0.1.0"
        line.close()
        await until(lambda: not nexus.phones()["phones"][0]["online"])

    asyncio.run(go())


def test_a_file_of_the_phone(nexus):
    async def go():
        phone = await nexus.connect()
        made = await phone.command("POST", "/consoles", {"name": "Shop", "harness": "claude_code", "project_root": str(nexus.world.project)})
        workspace = nexus.go("GET", f"/meta-harness/agents/{made.json['data']['agent_id']}/workspaces")
        [workspace] = [row["workspace_id"] for row in workspace["items"]]
        data, number = os.urandom(5_000_000), str(uuid.uuid4())
        path = f"/meta-harness/artifacts?workspace={workspace}&filename=photo.jpg"
        line = await phone.line()  # It breaks in the middle.
        line.writer.write((f"POST /api/v1{path} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(data)}\r\n"
                           + "".join(f"{name}: {value}\r\n" for name, value in phone.command_headers(number, kind="image/jpeg")) + "\r\n").encode()
                          + data[:2_000_000])
        await line.writer.drain()
        await until(lambda: nexus.app.state.phones.commands._running)
        line.close()
        await until(lambda: not nexus.app.state.phones.commands._running, 40)  # At the latest when it was quiet for 30 seconds.
        assert (await phone.get(f"/phone/v1/command/{number}")).json == {"state": "unknown"}
        sent = await phone.command("POST", path, data, number=number, kind="image/jpeg")
        assert sent.status == 200, sent.body
        assert (await phone.command("POST", path, b"x", number=number, kind="image/jpeg")).json == sent.json
        too_large = await phone.command("POST", path, b"x" * (25 * 1024 * 1024 + 1), kind="image/jpeg")
        assert too_large.status == 413 and too_large.json["error"]["code"] == "CONTENT_TOO_LARGE"

    asyncio.run(go())


# -- strangers -----------------------------------------------------------------

def test_a_silent_stranger_leaves_and_a_phone_that_waits_stays(nexus, monkeypatch):
    monkeypatch.setattr(port_module, "_STRANGER_SECONDS", 0.4)

    async def go():
        phone = await nexus.pair()
        reader, writer = await raw(nexus)
        began = time.monotonic()
        waiting = asyncio.create_task(phone.wait())
        assert await Line(reader, writer).ended(3) and time.monotonic() - began < 2
        asking = Line(*await raw(nexus))  # Also one that always asks for something new.
        with pytest.raises((OSError, h11.RemoteProtocolError)):
            for _ in range(100):
                await asking.ask("POST", "/phone/v1/challenge", b'{"phone":"x"}')
                await asyncio.sleep(0.05)
        await asyncio.sleep(0.3)
        nexus.go("POST", f"/phones/pending/{nexus.pending['id']}/allow")
        assert (await waiting)["state"] == "allowed"

    asyncio.run(go())


def test_many_strangers_do_not_keep_a_phone_out(nexus):
    async def go():
        phone = await nexus.connect()
        own = await phone.line()
        assert (await phone.get("/api/v1/agents", line=own)).status == 200
        strangers = []
        for _ in range(90):
            _, writer = await asyncio.open_connection("127.0.0.1", nexus.port)
            strangers.append(writer)
        assert (await phone.get("/api/v1/agents")).status == 200
        assert (await phone.get("/api/v1/agents", line=own)).status == 200
        for writer in strangers:
            writer.close()
        own.close()

    asyncio.run(go())


def test_false_calls_do_not_slow_nexus_and_never_reach_the_disk(nexus, monkeypatch):
    phone, phones = nexus.connected(), nexus.app.state.phones

    async def attack(line, count):
        for i in range(count):
            found = await line.ask("GET", "/api/v1/agents", headers=[("Authorization", f"Bearer {i}")])
            assert found.status == 401
            assert (await line.ask("POST", "/phone/v1/enter", json.dumps({"phone": phone.phone_id, "challenge": "x", "proof": "x", "app": "0.1.0"}).encode())).status == 403

    async def go():
        for part in (phones.service, phones.commands):
            monkeypatch.setattr(part, "_factory", None)
        monkeypatch.setattr(port_module, "_STRANGER_SECONDS", 60)
        lines = [await phone.line() for _ in range(4)]
        times, work = [], asyncio.gather(*(attack(line, 250) for line in lines))
        while not work.done():
            began = time.perf_counter()
            assert await asyncio.to_thread(lambda: nexus.here.get("/healthz").status_code) == 200
            times.append(time.perf_counter() - began)
            await asyncio.sleep(0.01)
        await work
        for line in lines:
            line.close()
        assert sorted(times)[len(times) // 2] < 0.1

    asyncio.run(go())


def test_a_database_that_is_locked_does_not_delay_an_entry(nexus):
    async def go():
        phone = await nexus.connect()
        import sqlite3
        with sqlite3.connect(nexus.world.deps.config.db_path, isolation_level=None) as other:
            other.execute("BEGIN IMMEDIATE")
            began = time.perf_counter()
            assert (await phone.enter()).status == 200
            assert time.perf_counter() - began < 1
            refused = await phone.command("POST", "/administrator/stop")
            assert refused.status == 503 and refused.json["error"]["code"] == "DB_ERROR"
            other.execute("ROLLBACK")
        assert (await phone.command("POST", "/administrator/stop")).status == 200

    asyncio.run(go())


# -- connections of one phone -----------------------------------------------------

def test_four_connections_and_the_fifth(nexus):
    async def go():
        phone = await nexus.connect()
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        assert (await events.event()).status_code == 200
        lines = []
        for _ in range(4):
            lines.append(await phone.line())
            assert (await phone.get("/api/v1/agents", line=lines[-1])).status == 200
        assert await lines[0].ended(2)  # The quiet one with the oldest call, and not the events.
        assert (await phone.get("/api/v1/agents", line=lines[1])).status == 200
        assert await lines[2].ended(0.2) is False
        for line in (events, *lines[1:]):
            line.close()

    asyncio.run(go())


def test_new_events_replace_the_old_ones(nexus):
    async def go():
        phone, other = await nexus.connect(), await nexus.connect()
        lines = []
        for one in (phone, other, phone):
            lines.append(await one.line())
            await lines[-1].send("GET", "/api/v1/stream", headers=[one.bearer])
            assert (await lines[-1].event()).status_code == 200
        assert await lines[0].ended(2) and not await lines[1].ended(0.2) and not await lines[2].ended(0.2)
        for line in lines[1:]:
            line.close()

    asyncio.run(go())


def test_a_new_terminal_closes_the_old_one_with_a_code(nexus):
    async def go():
        phone, other = await nexus.connect(), await nexus.connect()
        agent, old = await _terminal(nexus, phone)
        theirs = await other.terminal(agent)
        new = await phone.terminal(agent)
        assert (await old.until(lambda seen: False))[-1] == 4409 and await old.line.ended(2)
        old, new = new, await phone.terminal(agent)
        await until(lambda: len(nexus.app.state.phones.port.connections) == 2)  # Also when the old one reads nothing any more.
        new.send(type="input", data="to the new one\r", time=phone.now())
        await new.until(lambda seen: "to the new one" in _written(seen))
        await theirs.until(lambda seen: "to the new one" in _written(seen))
        old.line.close()

    asyncio.run(go())


def test_the_events_have_a_sign_of_life(nexus):
    nexus.app.state.sse_ping_seconds = 0.2

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        found = await line.ask("GET", "/api/v1/stream?view=attention", headers=[phone.bearer], until=b": ping")
        assert found.status == 200 and found.headers["content-type"].startswith("text/event-stream")
        assert "content-encoding" not in found.headers
        line.close()

    asyncio.run(go())


def test_the_end_of_a_session_ends_its_streams(nexus):
    async def go():
        phone = await nexus.connect()
        agent = nexus.world.agent(nexus.here, "Shop")
        assert (await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})).status == 200
        terminal = await phone.terminal(agent)
        await terminal.until(_started)
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        await events.event()
        quiet = await phone.line()
        await phone.get("/api/v1/agents", line=quiet)
        began = time.perf_counter()
        nexus.go("DELETE", f"/phones/{phone.phone_id}")
        for line in (terminal.line, events, quiet):
            assert await line.ended(2)
        assert time.perf_counter() - began < 1
        assert agent in nexus.app.state.console_machines.get(None).running()  # Only the window is gone.

    asyncio.run(go())


def test_forget_gets_its_answer(nexus):
    async def go():
        phone, line = await nexus.connect(), None
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        line = await phone.line()
        found = await line.ask("POST", "/phone/v1/forget", b"{}", [phone.bearer])
        assert found.json == {"forgotten": True} and await line.ended(2) and await events.ended(2)
        assert nexus.phones()["phones"] == [] and (await phone.get("/api/v1/agents")).json == {"refused": "session"}

    asyncio.run(go())


# -- the terminal ------------------------------------------------------------------

async def _terminal(nexus, phone, name="Shop"):
    agent = nexus.world.agent(nexus.here, name)
    assert (await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})).status == 200
    terminal = await phone.terminal(agent)
    await terminal.until(_started)
    return agent, terminal


def _written(seen):
    return "".join(row for row in seen if isinstance(row, str))


def _started(seen):
    return any(isinstance(row, dict) and row.get("type") == "start" for row in seen)


def test_the_terminal_types_only_what_is_fresh(nexus):
    async def go():
        phone = await nexus.connect()
        agent, terminal = await _terminal(nexus, phone)
        terminal.send(type="resize", columns=90, rows=30)
        terminal.send(type="input", data="hello there\r", time=phone.now())
        await terminal.until(lambda seen: "hello there" in _written(seen))
        terminal.send(type="input", data="HELD-BACK\r", time=phone.now() - 31_000)
        assert (await terminal.until(lambda seen: False))[-1] == 4408
        for value in (None, "x", 1.5, phone.now() + 31_000):
            again = await phone.terminal(agent)
            again.send(type="input", data="HELD-BACK\r", time=value)
            assert (await again.until(lambda seen: False))[-1] == 4408, value
        again = await phone.terminal(agent)
        again.send(type="input", data="exit\r", time=phone.now())
        seen = await again.until(lambda seen: isinstance(seen[-1], dict) and seen[-1].get("type") == "ended")
        assert "HELD-BACK" not in _written(seen) and (seen[-1]["code"], seen[-1]["exit"]) == (7, 7)

    asyncio.run(go())


def test_open_streams_do_not_depend_on_who_may_open_the_dashboard(nexus):
    """``dashboard_local_only`` is for browsers of other computers."""
    nexus.app.state.sse_poll_seconds = 0.05

    async def go():
        phone = await nexus.connect()
        _, terminal = await _terminal(nexus, phone)
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        assert (await events.event()).status_code == 200
        for local_only in (False, True):
            nexus.set(dashboard_local_only=local_only)
            await asyncio.sleep(0.3)
            terminal.send(type="input", data=f"only here {local_only}\r", time=phone.now())
            await terminal.until(lambda seen: f"only here {local_only}" in _written(seen))
            assert not await events.ended(0.2)

    asyncio.run(go())


def test_the_dashboard_needs_no_time(nexus):
    agent = nexus.world.agent(nexus.here, "Shop")
    nexus.go("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})
    with nexus.here.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers={"origin": "http://127.0.0.1:8202"}) as ws:
        ws.send_text(json.dumps({"type": "input", "data": "exit\r"}))
        while (message := ws.receive()).get("text") is None or '"ended"' not in message["text"]:
            pass
        assert json.loads(message["text"])["exit"] == 7


def test_a_terminal_without_a_session_does_not_open(nexus):
    async def go():
        phone = await nexus.connect()
        phone.session = "wrong"
        refused = (await phone.terminal("shop")).refused
        assert (refused.status, refused.json) == (401, {"refused": "session"})

    asyncio.run(go())


def test_ping_and_a_side_that_is_silent(nexus):
    async def go():
        phone = await nexus.connect()
        config = nexus.app.state.phones.port._config
        assert (config.ws_ping_interval, config.ws_ping_timeout, config.timeout_keep_alive) == (20, 25, 75)
        config.ws_ping_interval, config.ws_ping_timeout = 0.1, 0.2
        agent, terminal = await _terminal(nexus, phone)
        await asyncio.wait_for(_pinged(terminal, 3), 5)
        terminal.answers_pings = False
        assert isinstance((await terminal.until(lambda seen: False))[-1], int)

    async def _pinged(terminal, count):
        while terminal.pings < count:
            try:
                async with asyncio.timeout(0.1):
                    await terminal.message()
            except TimeoutError:
                pass

    asyncio.run(go())


# -- a restart ------------------------------------------------------------------------

def test_a_restart_and_what_the_phone_sees(world):  # noqa: F811
    with Nexus(world) as nexus:
        phone, number = nexus.connected(), str(uuid.uuid4())
        first = asyncio.run(phone.command("POST", "/administrator/stop", number=number))
        with world.deps.connection_factory.unit_of_work() as uow:  # As if Nexus ended while the second one ran.
            uow.connection.execute("INSERT INTO phone_commands (phone_id, command_id, method, target, created_at) VALUES (?,?,?,?,?)",
                                   (phone.phone_id, str(uuid.UUID(int=7)), "POST", "/api/v1/administrator/stop", time.time()))
    assert not nexus.is_open()
    world.start_again()
    with Nexus(world, mobile_port=nexus.port) as nexus:
        async def go():
            assert (await phone.get("/api/v1/agents")).json == {"refused": "session"}
            assert (await phone.enter()).json == {"refused": "denied"}  # The long challenge is gone, and the phone starts with step 1.
            assert (await phone.enter()).status == 200
            again = await phone.command("POST", "/administrator/stop", number=number)
            assert again.json == first.json and again.headers["okto-repeated"] == "1"
            lost = await phone.command("POST", "/administrator/stop", number=str(uuid.UUID(int=7)))
            assert (lost.status, lost.json["error"]["code"]) == (409, "COMMAND_INTERRUPTED")
            assert (await phone.get(f"/phone/v1/command/{uuid.UUID(int=7)}")).json == {"state": "interrupted"}

        asyncio.run(go())


def test_the_stop_of_nexus_with_open_streams(world, monkeypatch):  # noqa: F811
    """On its own event loop, so the test sees what stays."""
    nexus = Nexus(world)
    nexus.__enter__()
    phone = nexus.connected()

    async def streams():
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        await events.event()
        waiting = await phone.line()
        began = time.monotonic()
        await asyncio.to_thread(nexus.__exit__, None, None, None)
        assert time.monotonic() - began < 6
        assert await events.ended(1) and await waiting.ended(1)

    asyncio.run(streams())
    assert not nexus.is_open()
    assert not [name for name in (thread.name for thread in threading.enumerate()) if name.startswith("phone")]


def test_an_error_at_the_stop_does_not_keep_the_other_port_open(world):  # noqa: F811
    with Nexus(world) as nexus:
        nexus.connected()
        nexus.go("POST", "/consoles/machines/connect")
        machines = world.deps.config.machine_port

        async def fails():
            raise RuntimeError("broken")

        nexus.app.state.phones.port.close = fails
    with socket.socket() as probe:
        assert probe.connect_ex(("127.0.0.1", machines)) != 0
