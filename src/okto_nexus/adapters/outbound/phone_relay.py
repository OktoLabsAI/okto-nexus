"""The way to the phones away from home: a server (relay) that joins two outgoing connections and sees only sealed bytes.

``docs/protocol.md`` of okto-nexus-mobile-server-infra is the contract. The server can say "a phone is calling" and no more.
Each call becomes a new connection to the port of the phones, inside this process, where TLS and the session decide.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import random
import re
import socket
import ssl
import threading
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from nexus_connector_core.console.pairing import digest

_STEP_SECONDS = 10
#: For an address of the server when it has one more.
_ADDRESS_SECONDS = 2
_PING_SECONDS = 20
_SILENCE_SECONDS = 50
_SPARE_SECONDS = 600
_MAX_HEAD, _MAX_LINE = 8 * 1024, 4096
_PLACES = 16
_PLACE_SECONDS = 2
#: Calls without an end must not become TLS starts without an end.
_HOLD_SECONDS = 1.0
_MINUTE, _LONG = 60.0, 900.0
_CALL = re.compile(r"[0-9a-f]{32}")
_LOG = logging.getLogger(__name__)

_REFUSED = {
    "blocked": "{} does not accept this computer. Ask the person who runs the server.",
    "version": "{} does not work with this version of Nexus. Update Nexus.",
    "full": "{} has no free place now. Nexus tries again by itself.",
    "proof": "{} does not accept the key of this computer. Compare the server address with the one that you received.",
    "replaced": "Another Nexus with the key of this computer uses {}. Nexus tries again by itself.",
}


def base64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class ComputerKey:
    """The key of this computer. Its public part gives the number that a server and the ticket service know."""

    def __init__(self, key: Any = None) -> None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        self._key = Ed25519PrivateKey.generate() if key is None else key
        if not isinstance(self._key, Ed25519PrivateKey):
            raise ValueError("This is not a key of the kind Ed25519.")
        public = self._key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.public = base64url(public)
        self.computer = base64.b32encode(hashlib.sha256(public).digest()[:16]).decode().rstrip("=").lower()

    @classmethod
    def from_text(cls, text: str) -> ComputerKey:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        return cls(Ed25519PrivateKey.from_private_bytes(base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)))

    def secret_text(self) -> str:
        return base64url(self._key.private_bytes_raw())

    def sign(self, *parts: str) -> str:
        return base64url(self._key.sign(bytes.fromhex(digest(*parts))))


def own_key(home: Path) -> ComputerKey:
    """For an own server. Its number is in a guest list, so the key stays. The first use creates it."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    path = Path(home) / "phones" / "relay-key.pem"
    if not path.exists():
        write_secret(path, Ed25519PrivateKey.generate().private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return ComputerKey(serialization.load_pem_private_key(path.read_bytes(), None))


def write_secret(path: Path, data: bytes) -> None:
    """Only for this user, and complete or not at all."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    part.unlink(missing_ok=True)
    with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(data)
    os.replace(part, path)


@dataclass(frozen=True)
class Way:
    """The servers that this computer uses, and how it proves itself there."""

    key: ComputerKey
    #: Empty: the list of the server decides.
    ticket: str
    relays: tuple[str, ...]


class _Ended(Exception):
    """Why this connection ended, in words for a person."""


class _Status(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


def split_address(address: str) -> tuple[str, int]:
    name, _, port = address.partition(":")
    return name, int(port or 443)


def _pause(word: str, last: float) -> float:
    """Seconds until the next try. ``last`` is the one before, or 0 after a good connection or for another reason."""
    if word == "lost":
        return min(max(2 * last, 1.0), _MINUTE)
    if word == "full":
        return min(max(2 * last, _MINUTE), _LONG)
    return _MINUTE if word == "replaced" else _LONG


def clock_is_wrong(error: Exception) -> bool:
    """The certificate is not valid yet, or not any more. The servers renew theirs, so it is nearly always the clock here."""
    return isinstance(error, ssl.SSLCertVerificationError) and error.verify_code in (9, 10)


def tls_context(authority: str) -> ssl.SSLContext:
    """It uses the disk."""
    context = ssl.create_default_context(cafile=authority or None)
    if not authority and not context.cert_store_stats()["x509_ca"]:
        with contextlib.suppress(ImportError):  # Some builds of Python find no authorities on this computer.
            import certifi
            context.load_verify_locations(certifi.where())
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.set_alpn_protocols(["http/1.1"])
    return context


def _why(error: Exception) -> str:
    if isinstance(error, _Ended):
        return str(error)
    if isinstance(error, ssl.SSLCertVerificationError):
        return "The certificate of this server is not valid for this name."
    if isinstance(error, _Status):
        return "The server has no free place now." if error.status == 503 else "The address answers, but not as a server for the mobile app."
    if isinstance(error, socket.gaierror):
        return "Nobody knows this name in the internet, or this computer is offline."
    if isinstance(error, TimeoutError):
        return "There was no answer in time."
    if isinstance(error, EOFError | ConnectionError):
        return "The connection ended."
    return "The connection failed."


class PhoneRelay:
    """``join`` opens a connection to the port of the phones. ``passes`` has the digests that the server may know."""

    def __init__(self, *, authority: str, version: str, passes: Callable[[], list[str]],
                 join: Callable[[], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]) -> None:
        self._authority = authority
        self._version = version
        self._passes = passes
        self._join = join
        self._context: ssl.SSLContext | None = None
        self._way: Way | None = None
        #: Which of its servers is next.
        self._at = 0
        #: The server refuses the ticket.
        self.on_ticket: Callable[[], None] = lambda: None
        #: Where this computer is connected. A call must go to the same place, and so it needs no DNS.
        self._place: str | None = None
        self._finding: tuple[str, asyncio.Future] | None = None
        self._state: tuple[str, str] = ("connecting", "")
        #: The reason of ``no_answer``.
        self.wrong_clock = False
        self._task: asyncio.Task | None = None
        self._answers: set[asyncio.Task] = set()
        self._spare: asyncio.Task | None = None
        self._places = asyncio.Semaphore(_PLACES)
        #: Calls without a place.
        self._waiting: set[asyncio.Task] = set()
        self._changed = asyncio.Event()
        self._again = asyncio.Event()

    # -- what the switch says ----------------------------------------------------

    def use(self, way: Way | None) -> None:
        """The way that must be open now, or none. An older one and its phones end at once. With a new ticket only the line of
        this computer ends and comes back: the server keeps the phones meanwhile."""
        old, self._way = self._way, way
        if way == old:
            return
        same = old is not None and way is not None and (way.key, way.relays) == (old.key, old.relays)
        for task in (self._task, *(() if same else self._answers)):
            if task is not None:
                task.cancel()
        self._task = None
        if not same:
            self._at = 0
        if way is not None:
            self._state = ("connecting", "")
            self._task = asyncio.create_task(self._stay(way), name="phone-relay")

    def passes_changed(self) -> None:
        self._changed.set()

    def retry(self) -> None:
        if self._task is not None and self._state[0] != "connected":
            self._state = ("connecting", "")
            self._again.set()

    async def stop(self) -> None:
        tasks = [task for task in (self._task, *self._answers) if task is not None]
        self.use(None)
        if tasks:
            await asyncio.wait(tasks, timeout=2)

    @property
    def state(self) -> tuple[str, str]:
        """``(state, reason)``. While nobody needs a connection, it is ``waiting``."""
        return self._state if self._way is not None else ("waiting", "")

    def describe(self, address: str, computer: str | None) -> dict[str, Any]:
        """The page of an own server, also while nobody needs a connection."""
        state, reason = self.state
        text = {
            "waiting": f"Nexus connects to {address} when a phone is connected.",
            "connecting": f"Connecting to {address}…",
            "connected": f"Connected to {address}.",
            "no_answer": f"{address} does not answer. Nexus tries again by itself.",
            "unknown": f"{address} does not know this computer yet. Send this number to the person who runs the server.",
        }.get(state) or _REFUSED.get(reason, "{} refused this computer.").format(address)
        return {"state": state, "address": address, "computer": computer, "reason": reason or None, "text": text}

    # -- the connection of this computer -------------------------------------------

    async def _stay(self, way: Way) -> None:
        loop = asyncio.get_running_loop()
        before, pause, failed = "", 0.0, 0
        while True:
            self._again.clear()
            began = loop.time()
            try:
                word = await self._connected(way, way.relays[self._at % len(way.relays)])
                self._state = ("unknown" if word == "ticket" else "refused", word)
            except Exception as error:  # Nothing that a server does ends this task, or Nexus.
                word, why, self.wrong_clock = "lost", _why(error), clock_is_wrong(error)
                if self._state != ("no_answer", why):
                    expected = isinstance(error, OSError | EOFError | _Ended | _Status)
                    _LOG.log(logging.INFO if expected else logging.ERROR, "The server for the phones does not answer: %s", why,
                             exc_info=None if expected else error)
                self._state = ("no_answer", why)
            if loop.time() - began > _MINUTE:
                before, pause, failed = "", 0.0, 0
            failed += 1
            others = word in ("lost", "full") and failed % len(way.relays) > 0  # Each other server has one try first.
            if word in ("lost", "full"):
                self._at += 1
            if others:
                seconds = _pause("lost", 0.0)
            else:
                before, pause = word, _pause(word, pause if word == before else 0.0)
                seconds = pause
            if word != "lost":
                _LOG.warning("The server for the phones refused this computer: %s", word)
            if word == "ticket":
                self.on_ticket()
            with contextlib.suppress(TimeoutError):  # Many computers must not come back in the same second.
                async with asyncio.timeout(seconds * (random.uniform(0.5, 1) if word == "lost" or others else random.uniform(1, 1.1))):
                    await self._again.wait()
                before, pause, failed = "", 0.0, 0

    async def _connected(self, way: Way, address: str) -> str:
        """The word with which the server ended the connection."""
        self._place = None
        async with asyncio.timeout(_STEP_SECONDS):
            reader, writer = await self._open(address, "/v1/computer", {})
        self._place, teller = (writer.get_extra_info("peername") or [None])[0], None
        try:
            async with asyncio.timeout(_STEP_SECONDS):
                while (message := await self._line(reader))["type"] != "ready":
                    if message["type"] == "refused":
                        return self._word(message)
                    if message["type"] == "challenge":
                        writer.write(self._hello(way, address, str(message.get("nonce"))))
            self._state = ("connected", "")
            teller = asyncio.create_task(self._tell(writer), name="phone-relay-passes")
            while True:
                async with asyncio.timeout(_SILENCE_SECONDS):
                    message = await self._line(reader)
                if message["type"] == "replaced":
                    return "replaced"
                if message["type"] == "refused":
                    return self._word(message)
                if message["type"] in ("call", "spare"):
                    self._called(address, message.get("id"), spare=message["type"] == "spare")
        finally:
            if teller is not None:
                teller.cancel()
            writer.transport.abort()

    @staticmethod
    def _word(message: dict[str, Any]) -> str:
        word = message.get("reason")
        return word if word in _REFUSED or word == "ticket" else "other"

    def _hello(self, way: Way, address: str, nonce: str) -> bytes:
        proof = way.key.sign("okto-relay computer 1", split_address(address)[0], nonce)
        return _json_line({"type": "hello", "key": way.key.public, "ticket": way.ticket, "proof": proof, "version": self._version})

    @staticmethod
    async def _line(reader: asyncio.StreamReader) -> dict[str, Any]:
        try:
            line = await reader.readuntil(b"\n")
            message = json.loads(line) if len(line) <= _MAX_LINE else None
        except (ValueError, RecursionError, asyncio.LimitOverrunError):
            message = None
        if not isinstance(message, dict) or not isinstance(message.get("type"), str):
            raise _Ended("The server sent something that Nexus does not understand.")
        return message

    async def _tell(self, writer: asyncio.StreamWriter) -> None:
        """The passes when they change, and a sign of life."""
        sent = None
        with contextlib.suppress(OSError):  # The reader sees the end.
            while True:
                self._changed.clear()
                passes = self._passes()
                if passes != sent:
                    writer.write(_json_line({"type": "phones", "passes": passes}))
                    sent = passes
                else:
                    writer.write(_json_line({"type": "ping"}))
                await writer.drain()
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(_PING_SECONDS):
                        await self._changed.wait()

    async def _find(self, name: str) -> list[str]:
        """The addresses of a name. Without a network, the system can need half a minute for this. The threads of the event loop
        belong to all of Nexus, and its end waits for them. So this has a thread of its own, one for all who ask."""
        if self._finding is None or self._finding[0] != name:
            loop = asyncio.get_running_loop()
            found = loop.create_future()

            def tell(answer) -> None:
                if self._finding is not None and self._finding[1] is found:
                    self._finding = None
                found.set_result(answer)

            def look() -> None:
                try:
                    answer: Any = [item[4][0] for item in socket.getaddrinfo(name, None, type=socket.SOCK_STREAM)]
                except (OSError, UnicodeError) as error:
                    answer = error
                with contextlib.suppress(RuntimeError):  # Nexus ended meanwhile.
                    loop.call_soon_threadsafe(tell, answer)

            threading.Thread(target=look, name="phone-relay-dns", daemon=True).start()
            self._finding = name, found
        answer = await asyncio.shield(self._finding[1])
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def _reach(self, name: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        places = [self._place] if self._place else list(dict.fromkeys(await self._find(name)))
        for place in places:
            last = place == places[-1]
            try:
                async with asyncio.timeout(None if last else _ADDRESS_SECONDS):
                    return await asyncio.open_connection(place, port, ssl=self._context, server_hostname=name, ssl_shutdown_timeout=2)
            except OSError:  # For example IPv6 without a way to the internet.
                if last:
                    raise
        raise socket.gaierror

    async def _open(self, address: str, path: str, headers: dict[str, str], *, answer_seconds: float | None = None):
        """A connection after its ``101``. ``answer_seconds`` starts when the request is away. The caller limits the rest."""
        name, port = split_address(address)
        if self._context is None:
            self._context = await asyncio.to_thread(tls_context, self._authority)
        reader, writer = await self._reach(name, port)
        try:
            _keep_alive(writer.get_extra_info("socket"))
            lines = [f"GET {path} HTTP/1.1", f"Host: {address}", "Connection: Upgrade", "Upgrade: okto-relay/1",
                     *(f"{key}: {value}" for key, value in headers.items())]
            writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
            async with asyncio.timeout(answer_seconds):
                try:
                    head = await reader.readuntil(b"\r\n\r\n")
                except asyncio.LimitOverrunError:
                    head = b""
            status = re.match(rb"HTTP/1\.1 (\d{3})\b", head[:_MAX_HEAD])
            if len(head) > _MAX_HEAD or status is None:
                raise _Status(0)
            if status[1] != b"101":
                raise _Status(int(status[1]))
            return reader, writer
        except BaseException:
            writer.transport.abort()
            raise

    # -- a phone calls -----------------------------------------------------------

    def _called(self, address: str, call: object, *, spare: bool) -> None:
        if not isinstance(call, str) or not _CALL.fullmatch(call) or len(self._waiting) >= _PLACES:
            return
        if spare:
            self._end_spare()  # Only one.
        task = asyncio.create_task(self._answer(address, call, spare), name="phone-relay-answer")
        for tasks in (self._answers, self._waiting):
            tasks.add(task)
            task.add_done_callback(tasks.discard)
        if spare:
            self._spare = task

    def _end_spare(self) -> None:
        if self._spare is not None:
            self._spare.cancel()  # Without a byte on it, so that the server can call again for a phone that came now.
            self._spare = None

    async def _answer(self, address: str, call: str, spare: bool) -> None:
        loop = asyncio.get_running_loop()
        if self._places.locked():
            if spare:  # It never waits before a call.
                self._spare = None
                return
            self._end_spare()
        try:
            async with asyncio.timeout(_PLACE_SECONDS):
                await self._places.acquire()
        except TimeoutError:
            return
        self._waiting.discard(asyncio.current_task())
        began = loop.time()
        try:
            await self._joined(address, call, spare)
        except Exception as error:  # Normal: a phone that leaves, or a network that changes.
            _LOG.debug("A connection of a phone over the server ended: %s", type(error).__name__)
        finally:
            if self._spare is asyncio.current_task():
                self._spare = None
            loop.call_later(max(0.0, began + _HOLD_SECONDS - loop.time()), self._places.release)

    async def _joined(self, address: str, call: str, spare: bool) -> None:
        async with asyncio.timeout(None) as limit:
            limit.reschedule(asyncio.get_running_loop().time() + _STEP_SECONDS + (_SPARE_SECONDS if spare else 0))
            outer = await self._open(address, "/v1/answer", {"Okto-Call": call}, answer_seconds=_SPARE_SECONDS if spare else _STEP_SECONDS)
        if self._spare is asyncio.current_task():
            self._spare = None
        try:
            inner = await self._join()
        except BaseException:
            outer[1].transport.abort()
            raise
        ways = [asyncio.create_task(_copy(outer[0], inner[1])), asyncio.create_task(_copy(inner[0], outer[1]))]
        try:
            await asyncio.wait(ways, return_when=asyncio.FIRST_COMPLETED)
            for _, writer in (outer, inner):
                writer.close()  # What it already has still goes out.
        except BaseException:
            for _, writer in (outer, inner):
                writer.transport.abort()
            raise
        finally:
            for way in ways:
                way.cancel()


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    with contextlib.suppress(OSError):
        while data := await reader.read(64 * 1024):
            writer.write(data)
            await writer.drain()


def _json_line(message: dict[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


def _keep_alive(connection: socket.socket) -> None:
    """Finds a dead connection, also the spare one. Each system has its own names."""
    with contextlib.suppress(OSError):
        connection.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for names, value in ((("TCP_KEEPIDLE", "TCP_KEEPALIVE"), 20), (("TCP_KEEPINTVL",), 20), (("TCP_KEEPCNT",), 2)):
            option = next((getattr(socket, name) for name in names if hasattr(socket, name)), None)
            if option is not None:
                connection.setsockopt(socket.IPPROTO_TCP, option, value)
