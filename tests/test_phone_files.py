"""The files of the agents on a phone: a file goes out in pieces, other calls stay fast, and a part is never the whole."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import ssl
import time
import tracemalloc

import pytest

pytest.importorskip("cryptography")
import h11
from phone_relay_server import SmallRelay
from phone_world import Nexus, until
from test_agent_console_answers import world  # noqa: F401
from test_phone_relay import _in_thread, run

from okto_nexus.adapters.inbound.phones import gate as gate_module
from okto_nexus.adapters.inbound.phones.gate import CONTENT, EVENTS, READ
from okto_nexus.adapters.inbound.phones.port import PhoneConnection, PhonePort
from okto_nexus.application.phones import Session

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
LARGE = 500_000_000
_ENDS = (h11.RemoteProtocolError, ConnectionError, ssl.SSLError)


@pytest.fixture
def nexus(world):  # noqa: F811
    with Nexus(world) as nexus:
        yield nexus


async def begin(phone, path, *headers, most=1_000_000):
    """A file of which the phone took the first bytes."""
    line = await phone.line()
    await line.send("GET", path, headers=[phone.bearer, *headers])
    start = await line.event()
    assert start.status_code in (200, 206)
    return line, await take(line, most)


async def take(line, most=LARGE * 2, *, rate=None):
    """How many bytes came until ``most`` or the end. ``rate`` is the speed of a slow line."""
    taken, began = 0, time.monotonic()
    async with asyncio.timeout(60):
        while taken < most and not isinstance(event := await line.event(), h11.EndOfMessage):
            taken += len(event.data)
            if rate:
                await asyncio.sleep(max(0, began + taken / rate - time.monotonic()))
    return taken


def work(nexus):
    """What the port still does for its phones."""
    return nexus.app.state.phones.port._state.tasks


def test_the_list_and_a_file_as_the_person_here_sees_them(nexus):
    drawing, text = os.urandom(300_000), "# Ready\n" * 2000
    paths = [nexus.file("hero.png", drawing)[0], nexus.file("notes.md", text.encode(), kind="markdown")[0]]

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        query = "/api/v1/artifacts?workspace=all&q=hero&artifact_type=file&page=1&page_size=100"
        there, here = await phone.get(query, line=line), nexus.here.get(query)
        assert there.json == here.json() and [item["name"] for item in there.json["data"]["items"]] == ["hero.png"]
        for path, data in zip(paths, (drawing, text.encode()), strict=True):
            there, here = await phone.get(path, [("Accept-Encoding", "gzip")], line=line), nexus.here.get(path)
            assert (there.status, there.body) == (200, data) and there.headers == dict(here.headers)
            assert there.headers["content-length"] == str(len(data)) and there.headers["accept-ranges"] == "bytes"
        part = await phone.get(paths[0], [("Range", "bytes=1000-1999")], line=line)
        assert (part.status, part.body, part.headers["content-range"]) == (206, drawing[1000:2000], "bytes 1000-1999/300000")
        rest = await phone.get(paths[0], [("Range", "bytes=299990-")], line=line)
        assert (rest.status, rest.body) == (206, drawing[-10:])
        behind = await phone.get(paths[0], [("Range", "bytes=300000-")], line=line)
        assert (behind.status, behind.headers["content-range"]) == (416, "bytes */300000")
        for more in ([("Range", "bytes=0-9,20-29")], [("Range", "bytes=0-9"), ("Range", "bytes=20-29")], [("Range", "bytes=-9")]):
            assert (await phone.get(paths[0], more, line=line)).body == drawing, more
        line.close()
        for method in ("HEAD", "POST", "DELETE"):  # Only for reading.
            line = await phone.line()
            await line.send(method, paths[0], headers=phone.command_headers())
            assert (await line.event()).status_code == 404
            line.close()

    asyncio.run(go())


def test_the_search_finds_the_name_that_the_person_gave_the_agent(nexus):
    drawer = nexus.world.agent(nexus.here, "Night shift, 100%")
    nexus.file("hero.png", agent=drawer)
    nexus.file("notes.md")

    def found(words):
        return [item["name"] for item in nexus.here.get("/api/v1/artifacts", params={"workspace": "all", "q": words}).json()["data"]["items"]]

    nexus.file("sketch.png", agent="operator")
    assert "shift, 100%" not in drawer
    assert [found("NIGHT SHIFT"), found(drawer), found("day shift"), found("You")] == [["hero.png"], ["hero.png"], [], ["sketch.png"]]


def test_what_is_no_file_of_the_store(nexus, tmp_path, caplog):
    """A link that leaves the store, a file that somebody deleted, another project, and a file that was never copied."""
    (tmp_path / "secret").write_text("SECRET")
    (link, outside), (gone, missing), (other, _), (old, _) = (nexus.file(name) for name in ("link.txt", "gone.txt", "other.txt", "old.txt"))
    outside.unlink()
    outside.symlink_to(tmp_path / "secret")
    missing.unlink()
    with nexus.world.deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE artifacts SET storage_path = NULL, path = ? WHERE artifact_id = ?",
                               (str(tmp_path / "secret"), old.split("/")[4]))

    async def go():
        phone = await nexus.connect()
        line = await phone.line()
        for path, status in ((link, 500), (gone, 500), (other.partition("?")[0] + "?workspace=ghost", 404), (old, 404),
                             ("/api/v1/artifacts/ghost/content?workspace=all", 404)):
            found = await phone.get(path, line=line)
            assert found.status == status == nexus.here.get(path).status_code and found.json["ok"] is False and b"SECRET" not in found.body, path
        line.close()

    asyncio.run(go())


def test_a_text_in_the_database(nexus):
    """It is short, so a part of it is the whole. Its name and its type can be anything."""
    path, _ = nexus.file()

    def keep(name, media_type):
        with nexus.world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE artifacts SET storage_path = NULL, filename = NULL, content = 'héllo', name = ?, media_type = ?", (name, media_type))

    async def go():
        phone = await nexus.connect()
        keep('a "b";\r\nX-Evil: 1\n.txt', "text/plain")
        found = await phone.get(path, [("Range", "bytes=0-1")])
        assert (found.status, found.body.decode(), found.headers["content-length"]) == (200, "héllo", "6")
        assert "accept-ranges" not in found.headers and "x-evil" not in found.headers
        assert found.headers["content-disposition"] == "inline; filename*=UTF-8''a%20%22b%22%3B%0D%0AX-Evil%3A%201%0A.txt"
        keep("a.txt", "text/plain\r\nX-Evil: 1")
        with pytest.raises(_ENDS):
            await phone.get(path)

    asyncio.run(go())


def test_a_large_file_is_never_in_the_memory(nexus):
    path, _ = nexus.file(size=200_000_000)

    async def go():
        phone = await nexus.connect()
        calls, line, left = await phone.line(), await phone.line(), 200_000_000
        assert (await phone.get("/api/v1/agents", line=calls)).status == 200

        async def load():
            nonlocal left
            await line.send("GET", path, headers=[phone.bearer])
            assert b"content-length: 200000000\r\n" in await line.reader.readuntil(b"\r\n\r\n")
            while left and (data := await line.reader.read(left)):
                left -= len(data)

        tracemalloc.start()
        try:
            loading, answers = asyncio.create_task(load()), 0
            while not loading.done():  # Other calls do not wait for it.
                async with asyncio.timeout(5):
                    answers += (await phone.get("/api/v1/agents", line=calls)).status == 200
                await asyncio.sleep(0.2)
            most = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
        await loading
        assert left == 0 and answers > 1 and most < 20_000_000, (answers, most)
        for one in (line, calls):
            one.close()

    asyncio.run(go())


@pytest.mark.parametrize("end", ["removed", "off", "stopped", "left", "silent"])
def test_what_ends_a_file(nexus, monkeypatch, caplog, end):
    """Nexus stops to read it at once, and the phone does not take the part for the whole. All this is normal, so no line in the log."""
    path, _ = nexus.file(size=LARGE)
    if end == "silent":  # The phone is there and takes nothing.
        monkeypatch.setattr(gate_module, "_TAKEN_SECONDS", 1)

    async def go():
        phone = await nexus.connect()
        line, _ = await begin(phone, path)
        assert work(nexus)
        if end == "removed":
            nexus.go("DELETE", f"/phones/{phone.phone_id}")
        elif end == "off":
            nexus.set(mobile_app_enabled=False)
        elif end == "stopped":
            nexus.here.portal.call(nexus.app.state.phones.shutdown)
        elif end == "left":
            line.close()
        await until(lambda: not work(nexus), 4)
        assert not nexus.app.state.phones.port.connections
        if end != "left":
            with pytest.raises(_ENDS):
                await take(line)

    asyncio.run(go())
    assert not [record for record in caplog.records if record.levelno >= logging.ERROR]


def test_a_slow_phone_keeps_its_file(nexus, monkeypatch):
    monkeypatch.setattr(gate_module, "_TAKEN_SECONDS", 1)
    path, _ = nexus.file(size=12_000_000)

    async def go():
        phone = await nexus.connect()
        line, taken = await begin(phone, path)
        taken += await take(line, 8_000_000, rate=2_000_000)
        assert taken + await take(line) == 12_000_000
        line.close()

    asyncio.run(go())


def test_files_have_own_places(nexus):
    """Events, the terminal and two calls beside two files. A third file ends the one that stood still for the longest time."""
    path, _ = nexus.file(size=LARGE)

    async def go():
        phone = await nexus.connect()
        events = await phone.line()
        await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
        assert (await events.event()).status_code == 200
        # The one that stands still is also the newer one, so its age does not decide.
        (moves, _), (still, _) = await begin(phone, path), await begin(phone, path)
        lines = []
        for _ in range(6):
            lines.append(await phone.line())
            assert (await phone.get("/api/v1/agents", line=lines[-1])).status == 200
        assert len(nexus.app.state.phones.port.connections) == 6 and not await events.ended(0.2)
        assert await take(still, 5_000_000) >= 5_000_000
        await asyncio.sleep(0.5)
        assert await take(moves, 20_000_000) >= 20_000_000
        new, _ = await begin(phone, path)
        with pytest.raises(_ENDS):
            await take(still)
        for line in (moves, new):
            assert await take(line, 20_000_000) >= 20_000_000
        assert len(nexus.app.state.phones.port.connections) == 6
        for line in (events, moves, new, *lines):
            line.close()

    asyncio.run(go())


def test_the_end_of_a_file_keeps_its_place():
    """For Nexus the answer is complete, and the last half megabyte still waits for a slow line."""
    class Transport:
        aborted = False

        def abort(self):
            self.aborted = True

    async def go():
        port, session = PhonePort(lambda: None, None, host="127.0.0.1", port=1), Session("p1", 0.0)
        port.takes_calls = True
        connections = [PhoneConnection(port) for _ in range(6)]
        for connection in connections:
            connection.made(Transport())
        file, *calls = connections
        with file.call(session, CONTENT):
            pass
        with contextlib.ExitStack() as running:
            for connection, kind in zip(calls, (EVENTS, READ, READ, READ, READ), strict=True):
                running.enter_context(connection.call(session, kind))
            assert [connection.transport.aborted for connection in connections] == [False, True, False, False, False, False]
        with file.call(session, READ):  # Now it is a connection as the others.
            assert sum(not connection.transport.aborted for connection in connections) == 4

    asyncio.run(go())


def test_a_file_away_from_home_goes_on_where_it_stopped(world, tmp_path):  # noqa: F811
    data = os.urandom(6_000_000)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with Nexus(world, mobile_server_ca=str(relay.authority), mobile_server_address=relay.address) as nexus:
                path, _ = nexus.file("film.mp4", data)
                phone = await _in_thread(nexus, relay.phone_way())
                whole = await phone.get(path)
                assert (whole.status, whole.body, whole.headers["content-type"]) == (200, data, "video/mp4")
                line, taken = await begin(phone, path)
                line.close()  # The phone changes the network.
                await until(lambda: not work(nexus))
                rest = await phone.get(path, [("Range", f"bytes={taken}-")])
                assert (rest.status, rest.headers["content-range"]) == (206, f"bytes {taken}-5999999/6000000") and data[:taken] + rest.body == data
                line, _ = await begin(phone, nexus.file("large.mp4", size=LARGE)[0])
                await asyncio.to_thread(nexus.go, "DELETE", f"/phones/{phone.phone_id}")
                await until(lambda: not work(nexus), 4)
                with pytest.raises(_ENDS):
                    await take(line)

    run(go())
