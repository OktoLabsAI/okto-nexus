"""The way to the phones over a server. The server is a stranger: nothing that it does may end or slow Nexus."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import socket
import ssl
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

pytest.importorskip("cryptography")
import h11
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from nexus_connector_core.console.pairing import digest
from phone_client import Line, PhoneClient, free_port
from phone_relay_server import GoRelay, SmallRelay
from phone_world import Nexus, until
from test_agent_console_answers import world  # noqa: F401

from okto_nexus.adapters.outbound import phone_relay as module
from okto_nexus.adapters.outbound.phone_relay import ComputerKey, PhoneRelay, Way, own_key, split_address

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
#: From docs/protocol-vectors.json of okto-nexus-mobile-server-infra. The seed is public.
SEED = "77f96c01558434a857a35eae19b9ee1d4e079cb9e5fe5dfb3483a7c3255c860b"
PUBLIC = "jOGBrA6dJo3Zbd8velrIlRjp4G6pcLyeJOrzQSeHqsI"
COMPUTER = "m3dzx6qzbbxcgkdjrozwdszhh4"
PROOF = "v_Uk2LDclU8FEMrTQk4RO9BkYWJ8WMaHLiCTAMfaIeUQO61wJ7HSBGuJ-VTmqSzCmFVQvtTMgPbh3lKZTSSCDQ"


class Part:
    """The part of Nexus alone, with a port of the phones that sends each text back."""

    def __init__(self, home, relay, **more):
        self.passes, self.joined = ["d" * 64], 0
        given = {"ticket": "", "authority": str(relay.authority)} | more
        self.key, self.ticket = own_key(home), given.pop("ticket")
        self.relay = PhoneRelay(version="0.7.0", passes=lambda: list(self.passes), join=self._join, **given)

    async def __aenter__(self):
        async def echo(reader, writer):
            while data := await reader.read(65536):
                writer.write(data)
            writer.close()

        self._port = await asyncio.start_server(echo, "127.0.0.1", 0)
        return self

    async def __aexit__(self, *error):
        await self.relay.stop()
        self._port.close()
        assert not [task for task in asyncio.all_tasks() if task.get_name().startswith("phone-relay")]

    async def _join(self):
        self.joined += 1
        return await asyncio.open_connection(*self._port.sockets[0].getsockname())

    def use(self, *addresses, ticket=None):
        self.relay.use(Way(self.key, self.ticket if ticket is None else ticket, addresses) if addresses != (None,) else None)

    def describe(self, address):
        return self.relay.describe(address, self.key.computer)

    async def is_now(self, state, reason=None):
        await until(lambda: self.relay.state[0] == state)
        found = self.describe(self.relay._way.relays[0])
        assert reason is None or found["reason"] == reason
        return found


@pytest.fixture
def quick(monkeypatch):
    """The waiting times are short. ``test_the_waiting_times`` has the real ones."""
    waited = []
    monkeypatch.setattr(module, "_pause", lambda word, last: waited.append((word, last)) or 0.05)
    return waited


def run(work):
    asyncio.run(asyncio.wait_for(work, 60))


# -- the protocol ------------------------------------------------------------------

def test_the_values_of_the_contract(tmp_path):
    key = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(SEED))
    (tmp_path / "phones").mkdir()
    (tmp_path / "phones" / "relay-key.pem").write_bytes(key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    key = own_key(tmp_path)
    assert key.computer == COMPUTER and ComputerKey.from_text(key.secret_text()).computer == COMPUTER
    relay, way = PhoneRelay(authority="", version="0.7.0", passes=list, join=None), Way(key, "t", ("relay.test",))
    for address in ("relay.test", "relay.test:8443"):  # The proof has the name without the port.
        assert json.loads(relay._hello(way, address, "ab" * 32)) == {"type": "hello", "key": PUBLIC, "ticket": "t", "proof": PROOF, "version": "0.7.0"}
    assert digest("EtjDbmrJkKLo-rdI-UAKRrDZgo43XqkybAiFDJGejk4") == "533f4b6b1f7a15f7800422ef9c98fb938f879311b97e0d0bcc211c9b613b7c3f"
    assert (split_address("a.example"), split_address("a.example:8443")) == (("a.example", 443), ("a.example", 8443))


def test_the_key_is_only_for_this_user_and_stays(tmp_path):
    numbers = set()
    for _ in range(2):
        numbers.add(own_key(tmp_path).computer)
    assert len(numbers) == 1
    path = tmp_path / "phones" / "relay-key.pem"
    assert path.stat().st_mode & 0o777 == 0o600 and path.parent.stat().st_mode & 0o777 == 0o700
    assert [entry.name for entry in path.parent.iterdir()] == ["relay-key.pem"]


@pytest.mark.parametrize("ticket", ["", "1893456000.abc"])
def test_the_hello_the_passes_and_the_ping(tmp_path, monkeypatch, ticket):
    monkeypatch.setattr(module, "_PING_SECONDS", 0.1)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay, ticket=ticket) as part:
            assert part.describe(relay.address)["state"] == "waiting"
            part.use(relay.address)
            assert part.describe(relay.address)["state"] == "connecting"
            found = await part.is_now("connected")
            assert found["text"] == f"Connected to {relay.address}." and found["reason"] is None
            [hello] = relay.hellos
            assert set(hello) == {"type", "key", "ticket", "proof", "version"} and hello["ticket"] == ticket
            Ed25519PrivateKey.from_private_bytes(bytes.fromhex(SEED))
            key = serialization.load_pem_private_key((tmp_path / "phones" / "relay-key.pem").read_bytes(), None).public_key()
            key.verify(base64.urlsafe_b64decode(hello["proof"] + "=="), bytes.fromhex(digest("okto-relay computer 1", "localhost", "ab" * 32)))
            path, headers = relay.requests[0]
            assert (path, headers["host"], headers["upgrade"], headers["connection"]) == ("/v1/computer", relay.address, "okto-relay/1", "Upgrade")
            await until(lambda: relay.passes == ["d" * 64])
            await until(lambda: {"type": "ping"} in relay.heard)
            relay.say({"type": "pong"}, {"type": "something new", "x": 1})
            part.passes.append("e" * 64)
            part.relay.passes_changed()
            await until(lambda: relay.passes == ["d" * 64, "e" * 64])
            assert part.describe(relay.address)["state"] == "connected" and len(relay.computers) == 1

    run(go())


def test_a_call_and_the_spare_connection(tmp_path):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            for spare in (False, True):
                reader, writer = await relay.call(spare=spare)
                writer.write(b"hello" * 50_000)
                assert await reader.readexactly(250_000) == b"hello" * 50_000
                writer.close()
                await until(lambda: not part.relay._answers)
            assert part.joined == 2
            for wrong in ("x", "", None, 5, ["a"], "A" * 32, "a" * 33, "../../../v1/computer"):
                relay.say({"type": "call", "id": wrong}, {"type": "spare", "id": wrong})
            relay.say({"type": "call"})
            await relay.call()
            await until(lambda: part.joined == 3)
            assert len([path for path, _ in relay.requests if path == "/v1/answer"]) == 3

    run(go())


def test_a_wrong_or_used_call_touches_nothing(tmp_path):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            relay.status = b"404 Not Found"
            relay.say({"type": "call", "id": "a" * 32})
            await until(lambda: relay.requests[-1][0] == "/v1/answer" and not part.relay._answers)
            assert part.joined == 0 and part.describe(relay.address)["state"] == "connected"

    run(go())


def test_sixteen_places(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "_PLACE_SECONDS", 0.3)
    monkeypatch.setattr(module, "_HOLD_SECONDS", 0.1)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            relay.unused = "b" * 32
            relay.say({"type": "spare", "id": relay.unused})
            await until(lambda: relay.spare_ended is False)
            lines = [await relay.call() for _ in range(15)]
            assert relay.spare_ended is False
            lines.append(await relay.call())  # The spare one leaves its place for a phone.
            await until(lambda: relay.spare_ended)
            with pytest.raises(TimeoutError):
                await relay.call(seconds=1)
            waiting = asyncio.create_task(relay.call())
            await asyncio.sleep(0.05)
            lines.pop()[1].close()
            lines.append(await waiting)
            for _ in range(1000):  # A server that calls without an end.
                relay.say({"type": "call", "id": "c" * 32})
            await asyncio.sleep(0.1)
            assert len(part.relay._answers) <= 32 and part.describe(relay.address)["state"] == "connected"

    run(go())


def test_a_spare_connection_never_waits_before_a_call(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "_PLACES", 2)
    monkeypatch.setattr(module, "_HOLD_SECONDS", 0.0)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            lines, answers = [await relay.call() for _ in range(2)], len(relay.requests)
            relay.say({"type": "spare", "id": "b" * 32})
            await asyncio.sleep(0.1)
            lines.pop()[1].close()
            await until(lambda: len(part.relay._answers) == 1)
            assert len(relay.requests) == answers and part.relay._spare is None  # The server asks again later.
            relay.unused = "c" * 32
            number = "d" * 32  # Both at once, for the last place.
            relay._waiting[number] = asyncio.get_running_loop().create_future()
            relay.say({"type": "spare", "id": relay.unused}, {"type": "call", "id": number})
            await asyncio.wait_for(relay._waiting[number], 3)
            assert not part.relay._waiting

    run(go())


def test_a_place_in_the_line_comes_back(tmp_path):
    """Also of a call that ends before it began."""
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            for _ in range(40):
                part.relay._called(relay.address, "e" * 32, spare=True)
            for _ in range(3):
                await asyncio.sleep(0)
            assert len(part.relay._waiting) <= 1
            await part.is_now("connected")
            await relay.call()

    run(go())


def test_a_call_has_its_place_for_a_moment(tmp_path, monkeypatch):
    """Else a server could make Nexus start TLS without an end."""
    monkeypatch.setattr(module, "_PLACES", 1)
    monkeypatch.setattr(module, "_HOLD_SECONDS", 0.5)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            (await relay.call())[1].close()
            began = time.monotonic()
            await relay.call()
            assert time.monotonic() - began > 0.35

    run(go())


# -- the end of a connection ----------------------------------------------------------

@pytest.mark.parametrize(("word", "state"), [("ticket", "unknown"), ("proof", "refused"), ("version", "refused"), ("blocked", "refused"),
                                             ("full", "refused"), ("something new", "refused")])
def test_each_refusal(tmp_path, monkeypatch, word, state):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            relay.answer = {"type": "refused", "reason": word}
            part.use(relay.address)
            found = await part.is_now(state, word if word != "something new" else "other")
            assert found["computer"] == part.key.computer and relay.address in found["text"]
            if word == "ticket":
                assert found["text"] == (f"{relay.address} does not know this computer yet. Send this number to the person who runs the server.")
            await asyncio.sleep(0.2)
            assert len(relay.hellos) == 1  # The next try is after 15 minutes, or when the person asks.
            relay.answer = {"type": "ready"}
            part.relay.retry()
            assert part.describe(relay.address)["state"] == "connecting"
            await part.is_now("connected")
            part.relay.retry()  # It changes nothing now.
            assert part.describe(relay.address)["state"] == "connected" and len(relay.hellos) == 2

    run(go())


def test_the_waiting_times():
    def times(word, count):
        last, found = 0.0, []
        for _ in range(count):
            found.append(last := module._pause(word, last))
        return found

    assert times("lost", 8) == [1, 2, 4, 8, 16, 32, 60, 60]
    assert times("replaced", 3) == [60, 60, 60]
    assert times("full", 6) == [60, 120, 240, 480, 900, 900]
    for word in ("ticket", "version", "blocked", "proof", "other"):
        assert times(word, 2) == [900, 900]


def test_a_lost_connection_comes_back_and_a_replaced_one_waits(tmp_path, quick):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            for count in (1, 2, 3):
                await until(lambda count=count: len(relay.computers) == count)
                relay.computers[-1].transport.abort()
            await until(lambda: len(relay.computers) == 4)
            assert {word for word, _ in quick} == {"lost"}
            relay.say({"type": "replaced"})
            await until(lambda: quick[-1][0] == "replaced")
            await until(lambda: len(relay.computers) == 5)
            relay.say({"type": "refused", "reason": "ticket"})  # The ticket ended.
            await until(lambda: quick[-1] == ("ticket", 0.0))

    run(go())


def test_a_server_that_becomes_silent(tmp_path, monkeypatch, quick):
    monkeypatch.setattr(module, "_SILENCE_SECONDS", 0.2)
    monkeypatch.setattr(module, "_STEP_SECONDS", 0.3)

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await until(lambda: len(relay.computers) >= 2)
            relay.answer = None  # Nothing after the hello.
            assert (await part.is_now("no_answer"))["reason"] == "There was no answer in time."
            relay.status = None  # Nothing after the request.
            await until(lambda: len([path for path, _ in relay.requests if path == "/v1/computer"]) > 4)
            assert part.describe(relay.address)["reason"] == "There was no answer in time."

    run(go())


@pytest.mark.parametrize(("status", "reason"), [
    (b"404 Not Found", "The address answers, but not as a server for the mobile app."), (b"200 OK", "The address answers, but not as a server for the mobile app."),
    (b"503 Service Unavailable", "The server has no free place now."), (b"101 " + b"x" * 9000, "The address answers, but not as a server for the mobile app."),
    (b"101 " + b"x" * 200_000, "The address answers, but not as a server for the mobile app.")])
def test_another_web_server(tmp_path, quick, status, reason):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            relay.status = status
            part.use(relay.address)
            await part.is_now("no_answer", reason)
            assert not any(relay.hellos)

    run(go())


@pytest.mark.parametrize("bad", [b"\n", b"x\n", b"[]\n", b"5\n", b"null\n", b'{"type":5}\n', b"{}\n", b"\xff\xfe\n", b"[" * 4000 + b"\n", b'{"a":' * 800 + b"\n",
                                 b'{"type":"pong","x":"' + b"a" * 5000 + b'"}\n', b"a" * 300_000])
def test_lines_that_are_not_the_protocol(tmp_path, quick, caplog, bad):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            relay.say(bad)  # In a connection that is ready,
            await until(lambda: len(relay.computers) == 2)
            relay.first = bad  # and before.
            relay.say(b"{}\n")
            await part.is_now("no_answer", "The server sent something that Nexus does not understand.")
            relay.first = None
            await part.is_now("connected")

    with caplog.at_level(logging.ERROR):
        run(go())
    assert not caplog.records


def test_a_wrong_certificate(tmp_path, quick):
    async def go():
        async with SmallRelay(tmp_path / "other", name="other.example") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("no_answer", "The certificate of this server is not valid for this name.")
        async with SmallRelay(tmp_path / "own") as relay, Part(tmp_path, relay, authority="") as part:  # The normal authorities do not know it.
            part.use(relay.address)
            await part.is_now("no_answer", "The certificate of this server is not valid for this name.")
            assert relay.requests == []
            assert part.relay._context.verify_mode == ssl.CERT_REQUIRED and part.relay._context.check_hostname

    run(go())


@pytest.mark.parametrize("days, more, wrong", [(30, {}, True), (-30, {}, True), (0, {"authority": ""}, False)])
def test_a_certificate_of_another_time_is_a_wrong_clock(tmp_path, days, more, wrong):
    async def go():
        async with SmallRelay(tmp_path / "tls", days=days) as relay, Part(tmp_path, relay, **more) as part:
            part.use(relay.address)
            await part.is_now("no_answer", "The certificate of this server is not valid for this name.")
            assert part.relay.wrong_clock is wrong and relay.requests == []
        async with SmallRelay(tmp_path / "other", name="other.example") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("no_answer")
            assert part.relay.wrong_clock is False

    run(go())


def _together(folder, *relays):
    path = folder / "authorities.pem"
    path.write_bytes(b"".join(relay.authority.read_bytes() for relay in relays))
    return str(path)


def test_the_servers_of_a_sign_in_are_used_in_a_circle(tmp_path, quick):
    async def go():
        async with SmallRelay(tmp_path / "1") as one, SmallRelay(tmp_path / "2") as two, SmallRelay(tmp_path / "3") as three:
            two.answer = {"type": "refused", "reason": "full"}
            async with Part(tmp_path, one, authority=_together(tmp_path, one, two, three)) as part:
                part.use(one.address, two.address, three.address)
                await until(lambda: part.relay.state[0] == "connected")
                assert (len(one.hellos), len(two.hellos), len(three.hellos)) == (1, 0, 0)
                one.computers[-1].transport.abort()  # The second one is full, so the third one.
                await until(lambda: three.hellos and part.relay.state[0] == "connected")
                assert (len(one.hellos), len(two.hellos), len(three.hellos)) == (1, 1, 1)
                three.computers[-1].transport.abort()
                await until(lambda: len(one.hellos) == 2 and part.relay.state[0] == "connected")
                one.say({"type": "refused", "reason": "ticket"})  # Another server would say the same.
                await until(lambda: len(one.hellos) == 3)
                assert len(two.hellos) == 1

    run(go())


def test_each_server_has_a_try_before_the_long_pause(tmp_path, monkeypatch):
    waited = []
    monkeypatch.setattr(module, "_pause", lambda word, last: waited.append((word, last)) or 0.01 * (len(waited) + 1))

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(*(f"localhost:{free_port()}" for _ in range(3)))
            await until(lambda: len(waited) >= 6)
            # Two short pauses, and then the one of the round, which grows.
            assert [last for _, last in waited[:6]] == [0.0, 0.0, 0.0, 0.0, 0.0, pytest.approx(0.04)]

    run(go())


def test_a_new_ticket_ends_only_the_line_of_the_computer(tmp_path):
    async def go():
        async with SmallRelay(tmp_path / "1") as relay, SmallRelay(tmp_path / "2") as other:
            async with Part(tmp_path, relay, authority=_together(tmp_path, relay, other)) as part:
                part.use(relay.address, ticket="1.a")
                await part.is_now("connected")
                reader, writer = await relay.call()
                part.use(relay.address, ticket="1.a")  # The same.
                assert part.relay.state[0] == "connected"
                part.use(relay.address, ticket="2.b")
                await until(lambda: len(relay.hellos) == 2 and part.relay.state[0] == "connected")
                assert [hello["ticket"] for hello in relay.hellos] == ["1.a", "2.b"]
                writer.write(b"still here")
                assert await reader.readexactly(10) == b"still here"
                part.use(other.address, ticket="2.b")  # Another server: the phones of the old one end.
                assert await reader.read() == b""
                await until(lambda: other.hellos)

    run(go())


def test_the_word_ticket_asks_for_another_one(tmp_path):
    asked = []

    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.relay.on_ticket = lambda: asked.append(1)
            for word in ("full", "ticket", "blocked"):
                relay.answer = {"type": "refused", "reason": word}
                part.use(relay.address, ticket=word)
                await until(lambda: part.relay.state[1] == word)
            assert asked == [1]

    run(go())


def test_nobody_is_there(tmp_path, quick):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            address = f"localhost:{free_port()}"
            part.use(address)
            found = await part.is_now("no_answer")
            assert found["text"] == f"{address} does not answer. Nexus tries again by itself." and found["reason"]
            await until(lambda: len(quick) > 3)
            part.use(relay.address)  # A new address starts at once.
            await part.is_now("connected")
            part.use(None)
            assert part.describe(relay.address)["state"] == "waiting"
            await until(lambda: relay.computers[-1].is_closing() or relay.computers[-1].transport.is_closing())

    run(go())


def test_a_name_without_an_answer_holds_no_thread_of_nexus(tmp_path, monkeypatch, quick):
    """The system can look for a name for half a minute. All of Nexus uses the threads of the event loop."""
    asked, answers, real = [], threading.Event(), socket.getaddrinfo

    def slow(host, *given, **named):
        if host != "localhost":
            return real(host, *given, **named)
        asked.append(host)
        answers.wait(20)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 0)) for address in ("192.0.2.1", "127.0.0.1")]

    async def go():
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(1))
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            monkeypatch.setattr(socket, "getaddrinfo", slow)
            await relay.call()  # It goes to the same place as the connection of this computer.
            assert asked == []
            monkeypatch.setattr(module, "_STEP_SECONDS", 0.1)
            relay.computers[-1].close()
            await until(lambda: len(quick) > 3)
            await asyncio.wait_for(asyncio.to_thread(int), 1)
            assert asked == ["localhost"] and part.describe(relay.address)["reason"] == "There was no answer in time."
            monkeypatch.setattr(module, "_STEP_SECONDS", 10)
            monkeypatch.setattr(module, "_ADDRESS_SECONDS", 0.2)  # Nobody is at the first address.
            answers.set()
            await part.is_now("connected")

    try:
        run(go())
    finally:
        answers.set()


def test_the_end_of_the_server_ends_its_phones(tmp_path):
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay, Part(tmp_path, relay) as part:
            part.use(relay.address)
            await part.is_now("connected")
            reader, _ = await relay.call()
            part.use(None)
            with pytest.raises((asyncio.IncompleteReadError, OSError)):
                await asyncio.wait_for(reader.readexactly(1), 2)

    run(go())


# -- with the whole Nexus -----------------------------------------------------------

def test_a_phone_away_from_home(world, tmp_path):  # noqa: F811
    """Binding, entry, calls, a command, the terminal and the events over a server."""
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with Nexus(world, mobile_server_ca=str(relay.authority), mobile_server_address=relay.address) as nexus:
                await asyncio.sleep(0.2)
                assert relay.requests == []
                phone = await _in_thread(nexus, relay.phone_way())
                agent = world.agent(nexus.here, "Shop")
                assert (await phone.get("/api/v1/agents")).status == 200
                await _use(nexus, phone, agent)
                assert digest(phone.relay_pass) in relay.passes
                await asyncio.to_thread(nexus.go, "DELETE", f"/phones/{phone.phone_id}")
                assert digest(phone.relay_pass) in relay.passes  # Until the phone learned it.
                phone.challenge = None
                assert (await phone.enter()).json == {"refused": "removed"}
                nexus.app.state.phones.service._old_passes.clear()  # 30 seconds later.
                nexus.app.state.phones.service.on_change()
                await until(lambda: nexus.phones()["server"]["state"] == "waiting")

    run(go())


async def _in_thread(nexus, way):
    """The server of the test runs in this loop, so nothing may block it for long."""
    qr = (await asyncio.to_thread(nexus.go, "POST", "/phones/connect"))["qr"]
    await until(lambda: nexus.phones()["server"]["state"] == "connected")
    phone = PhoneClient(qr, relay=way)
    code = await phone.pair()
    pending = nexus.phones()["pending"]
    assert pending["code"] == code
    await asyncio.to_thread(nexus.go, "POST", f"/phones/pending/{pending['id']}/allow")
    assert (await phone.wait())["state"] == "allowed" and (await phone.enter()).status == 200
    return phone


async def _use(nexus, phone, agent):
    opened = await phone.command("POST", f"/consoles/{agent}/open", {"columns": 80, "rows": 24})
    assert opened.status == 200
    terminal, events = await phone.terminal(agent), await phone.line()
    await events.send("GET", "/api/v1/stream", headers=[phone.bearer])
    assert (await events.event()).status_code == 200
    terminal.send(type="input", data="exit\r", time=phone.now())
    seen = await terminal.until(lambda seen: isinstance(seen[-1], dict) and seen[-1].get("type") == "ended")
    assert seen[-1]["exit"] == 7
    events.close()


def test_a_server_that_repeats_or_holds_bytes(world, tmp_path):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with Nexus(world, mobile_server_ca=str(relay.authority), mobile_server_address=relay.address) as nexus:
                phone = await _in_thread(nexus, relay.phone_way())
                far = await relay.call()
                own = await asyncio.open_connection("127.0.0.1", nexus.port)  # What the server heard, sent once more.
                kept = []
                near = await _pipe(lambda one: relay.join(one, far, lambda data: kept.append(data) or [data]))
                await near[1].start_tls(PhoneClient._context(), server_hostname="nexus.invalid")
                number = "11111111-2222-3333-4444-555555555555"
                first = await Line(*near).ask("POST", "/api/v1/administrator/stop", headers=phone.command_headers(number))
                assert first.status == 200
                own[1].write(b"".join(kept))
                assert b"okto-repeated" not in await _rest(own[0])
                far = await relay.call()
                near = await _pipe(lambda one: relay.join(one, far, lambda data: [data, data]))
                with pytest.raises((OSError, h11.RemoteProtocolError)):
                    async with asyncio.timeout(3):
                        await near[1].start_tls(PhoneClient._context(), server_hostname="nexus.invalid")
                        await Line(*near).ask("GET", "/api/v1/agents", headers=[phone.bearer])
                old = phone.now() - 31_000  # It held the command for half a minute.
                late = await phone.command("POST", "/administrator/stop", at=old)
                assert (late.status, late.json["error"]["code"]) == (409, "COMMAND_EXPIRED")
                # The other certificate of a server between them is not the one of the QR code: test_phone_port.py.

    run(go())


async def _rest(reader):
    try:
        async with asyncio.timeout(1):
            return await reader.read(-1)
    except (TimeoutError, OSError):
        return b""


async def _pipe(serve):
    """Streams of a phone whose other side ``serve`` gets."""
    port, tasks = free_port(), []

    async def client(reader, writer):
        await serve((reader, writer))

    server = await asyncio.start_server(client, "127.0.0.1", port)
    tasks.append(server)
    return await asyncio.open_connection("127.0.0.1", port)


def test_an_error_in_this_part_leaves_nexus_alone(world, tmp_path, monkeypatch):  # noqa: F811
    async def go():
        async with SmallRelay(tmp_path / "tls") as relay:
            with Nexus(world, mobile_server_ca=str(relay.authority), mobile_server_address=relay.address) as nexus:
                async def broken(*given, **named):
                    raise MemoryError("broken")

                monkeypatch.setattr(PhoneRelay, "_connected", broken)
                nexus.go("POST", "/phones/connect")
                await until(lambda: nexus.phones()["server"]["state"] == "no_answer")
                assert nexus.here.get("/healthz").status_code == 200
                phone = await nexus.connect()  # At home everything works.
                assert (await phone.get("/api/v1/agents")).status == 200

    run(go())


def test_a_key_that_nexus_cannot_read_keeps_the_home_network(world, tmp_path):  # noqa: F811
    folder = Path(world.deps.config.home_dir) / "phones"
    folder.mkdir()
    (folder / "relay-key.pem").write_text("broken")
    with Nexus(world, mobile_server_address="relay1.example.com") as nexus:
        assert "could not start" in nexus.phones()["problem"]
        qr = nexus.go("POST", "/phones/connect")["qr"]
        assert "&r=" not in qr and nexus.connected().session


# -- with the real server ---------------------------------------------------------------

@pytest.fixture
def real(tmp_path):
    source = os.environ.get("OKTO_RELAY_SERVER")
    if not source:
        pytest.skip("OKTO_RELAY_SERVER has no folder with the server.")
    relay = GoRelay(Path(source), tmp_path / "relay")
    relay.start()
    yield relay
    relay.stop()


def test_the_real_server(world, real):  # noqa: F811
    with Nexus(world, mobile_server_ca=str(real.authority), mobile_server_address=real.address) as nexus:
        async def go():
            nexus.go("POST", "/phones/connect")
            await until(lambda: nexus.phones()["server"]["state"] == "unknown")
            real.let_in(nexus.phones()["server"]["computer"])
            await _until_known(nexus)
            phone = await _in_thread(nexus, real.phone_way())
            agent = world.agent(nexus.here, "Shop")
            await _use(nexus, phone, agent)
            real.stop()
            await until(lambda: nexus.phones()["server"]["state"] == "no_answer")
            assert nexus.here.get("/healthz").status_code == 200
            real.start()
            await until(lambda: nexus.phones()["server"]["state"] == "connected", 15)
            assert (await phone.get("/api/v1/agents")).status == 200
            nexus.set(mobile_app_enabled=False)
            with pytest.raises((OSError, asyncio.IncompleteReadError)):
                await phone.get("/api/v1/agents")

        run(go())


async def _until_known(nexus):
    """The server reads its list each few seconds."""
    for _ in range(60):
        nexus.go("POST", "/phones/server/retry")
        await asyncio.sleep(0.5)
        if nexus.phones()["server"]["state"] == "connected":
            return
    raise AssertionError(nexus.phones()["server"])


def test_the_real_server_with_a_ticket(world, real):  # noqa: F811
    ticket = real.ticket(own_key(world.deps.config.home_dir).computer)
    with Nexus(world, mobile_server_ca=str(real.authority), mobile_server_address=real.address, mobile_server_ticket=ticket) as nexus:
        async def go():
            phone = await _in_thread(nexus, real.phone_way())
            assert (await phone.get("/api/v1/agents")).status == 200

        run(go())
