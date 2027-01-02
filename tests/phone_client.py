"""A small phone: what the app does on the port of the phones, at home or over a relay. Only for tests."""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import ssl
import time
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qs

import h11
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from nexus_connector_core.console.pairing import digest, fingerprint, new_secret
from wsproto import ConnectionType, WSConnection
from wsproto.connection import ConnectionState
from wsproto.events import AcceptConnection, BytesMessage, CloseConnection, Ping, RejectConnection, RejectData, Request, TextMessage

from okto_nexus.application.phones import phone_code


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def text(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class OtherComputer(Exception):
    """The certificate is not the one of the QR code."""


@dataclass
class Answer:
    status: int
    headers: dict[str, str]
    body: bytes

    @property
    def json(self):
        return json.loads(self.body)


class Line:
    """One connection. HTTP on it can repeat."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.http = h11.Connection(h11.CLIENT)

    async def ask(self, method, path, body=b"", headers=(), *, until=None) -> Answer:
        """``until`` stops an answer that never ends."""
        if self.http.our_state is h11.DONE:
            self.http.start_next_cycle()
        await self.send(method, path, body, headers)
        return await self.answer(until=until)

    async def send(self, method, path, body=b"", headers=()):
        lines = [("Host", "nexus.invalid"), *headers]
        if body or method != "GET":
            lines.append(("Content-Length", str(len(body))))
        data = self.http.send(h11.Request(method=method, target=path, headers=lines))
        self.writer.write(data + self.http.send(h11.Data(data=body)) + self.http.send(h11.EndOfMessage()))
        await self.writer.drain()

    async def event(self):
        while (event := self.http.next_event()) is h11.NEED_DATA:
            self.http.receive_data(await self.reader.read(65536))
        return event

    async def answer(self, *, until=None) -> Answer:
        start, body = await self.event(), bytearray()
        while not isinstance(event := await self.event(), h11.EndOfMessage):
            body.extend(event.data)
            if until and until in body:
                break
        return Answer(start.status_code, {k.decode(): v.decode() for k, v in start.headers}, bytes(body))

    async def ended(self, seconds=5.0) -> bool:
        """The other side closed or cut it in this time."""
        try:
            async with asyncio.timeout(seconds):
                while await self.reader.read(65536):
                    pass
        except TimeoutError:
            return False
        except OSError:
            pass
        return True

    def close(self):
        self.writer.transport.abort()


class Terminal:
    def __init__(self, line: Line):
        self.line, self.ws, self.pings = line, WSConnection(ConnectionType.CLIENT), 0
        self.answers_pings = True
        self.refused: Answer | None = None

    async def open(self, path, headers):
        self.line.writer.write(self.ws.send(Request(host="nexus.invalid", target=path, extra_headers=[
            (name.encode(), value.encode()) for name, value in headers])))
        event = await self._event()
        if isinstance(event, RejectConnection):
            body = await self._event()
            assert isinstance(body, RejectData)
            self.refused = Answer(event.status_code, {}, bytes(body.data))
        else:
            assert isinstance(event, AcceptConnection)
        return self

    async def _event(self):
        while True:
            for event in self.ws.events():
                if isinstance(event, Ping):
                    self.pings += 1
                    if self.answers_pings:
                        self.line.writer.write(self.ws.send(event.response()))
                    continue
                return event
            data = await self.line.reader.read(65536)
            if not data:
                return CloseConnection(code=1006)
            self.ws.receive_data(data)

    async def message(self):
        """Some output as text, the next message as JSON, or the close code."""
        parts = ""
        while True:
            event = await self._event()
            if isinstance(event, CloseConnection):
                if self.ws.state is ConnectionState.REMOTE_CLOSING:
                    self.line.writer.write(self.ws.send(event.response()))
                return event.code
            if isinstance(event, BytesMessage):  # The output. A frame can end inside a character.
                return bytes(event.data).decode(errors="replace")
            parts += event.data
            if event.message_finished:
                return json.loads(parts)

    async def until(self, found, seconds=10.0):
        seen = []
        async with asyncio.timeout(seconds):
            while True:
                seen.append(await self.message())
                if isinstance(seen[-1], int) or found(seen):
                    return seen

    def send(self, **message):
        self.line.writer.write(self.ws.send(TextMessage(data=json.dumps(message))))


class PhoneClient:
    """``relay`` is ``(address, port, authority)`` and then all connections go over it."""

    def __init__(self, qr: str, *, relay=None):
        scheme, _, query = qr.partition("?")
        assert scheme == "okto-nexus-phone:1"
        self.qr = {key: values for key, values in parse_qs(query).items()}
        self.fingerprint = base64.urlsafe_b64decode(self.qr["f"][0] + "=").hex()
        self.addresses, self.relay = self.qr["a"], relay
        self.computer, self.relay_pass = self.qr.get("c", [None])[0], self.qr.get("p", [None])[0]
        self._key = ec.generate_private_key(ec.SECP256R1())
        self.key = text(self._key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.app, self.number = "0.1.0", new_secret()
        self.phone_id = self.session = self.challenge = None
        self.ahead = 0.0
        self.code = None

    # -- connections ---------------------------------------------------------

    @staticmethod
    def _context():
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
        return context

    async def line(self) -> Line:
        async with asyncio.timeout(15):
            if self.relay is None:
                host, _, port = self.addresses[0].rpartition(":")
                reader, writer = await asyncio.open_connection(host.strip("[]"), int(port), ssl=self._context(), server_hostname="nexus.invalid")
            else:
                reader, writer = await self._over_relay()
        if fingerprint(writer.get_extra_info("ssl_object").getpeercert(True)) != self.fingerprint:
            writer.transport.abort()
            raise OtherComputer
        return Line(reader, writer)

    async def _over_relay(self):
        address, port, authority = self.relay
        reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ssl.create_default_context(cafile=authority), server_hostname=address)
        writer.write((f"GET /v1/phone HTTP/1.1\r\nHost: {address}\r\nConnection: Upgrade\r\nUpgrade: okto-relay/1\r\n"
                      f"Okto-Computer: {self.computer}\r\nAuthorization: Bearer {self.relay_pass}\r\n\r\n").encode())
        head = await reader.readuntil(b"\r\n\r\n")
        if not head.startswith(b"HTTP/1.1 101"):
            writer.transport.abort()
            raise ConnectionRefusedError(head.split(b"\r\n")[0].decode())
        await writer.start_tls(self._context(), server_hostname="nexus.invalid")
        return reader, writer

    async def post(self, path, body, headers=()) -> Answer:
        line = await self.line()
        try:
            return await line.ask("POST", path, json.dumps(body).encode(), headers)
        finally:
            line.close()

    # -- binding and entry -----------------------------------------------------

    def pair_body(self, **changes):
        return {"secret": self.qr["s"][0], "key": self.key, "name": "Ana's phone", "model": "Pixel 9", "promise": digest(self.number),
                "app": self.app} | changes

    async def pair(self) -> str:
        """The code that the person compares."""
        first = await self.post("/phone/v1/pair", self.pair_body())
        assert first.status == 200, first.body
        self.binding, theirs = first.json["id"], first.json["number"]
        second = await self.post("/phone/v1/number", {"id": self.binding, "number": self.number})
        assert second.status == 200, second.body
        self.code = phone_code(fingerprint=self.fingerprint, key=self.key, phone=self.number, nexus=theirs)
        return self.code

    async def wait(self) -> dict:
        found = await self.post("/phone/v1/wait", {"id": self.binding})
        if found.status == 200 and found.json["state"] == "allowed":
            self.phone_id = found.json["phone"]
            self.learn(found.json)
        return found.json

    def learn(self, found):
        if "relays" in found:
            self.computer, self.relay_pass = found["computer"], found["pass"]

    def proof(self, challenge, *, phone=None):
        signed = bytes.fromhex(digest("okto-nexus phone 1", self.fingerprint, phone or self.phone_id, challenge))
        return text(self._key.sign(signed, ec.ECDSA(hashes.SHA256())))

    async def enter(self, *, line=None) -> Answer:
        own = line or await self.line()
        try:
            if self.challenge is None:
                asked = await own.ask("POST", "/phone/v1/challenge", json.dumps({"phone": self.phone_id}).encode())
                self.challenge = asked.json["challenge"]
            challenge, self.challenge = self.challenge, None
            found = await own.ask("POST", "/phone/v1/enter", json.dumps(
                {"phone": self.phone_id, "challenge": challenge, "proof": self.proof(challenge), "app": self.app}).encode())
        finally:
            if line is None:
                own.close()
        if found.status == 200:
            self.session, self.challenge = found.json["session"], found.json["challenge"]
            self.ahead = found.json["now"] / 1000 - time.time()
            self.learn(found.json)
        return found

    # -- calls -------------------------------------------------------------------

    @property
    def bearer(self):
        return ("Authorization", f"Bearer {self.session}")

    def now(self) -> int:
        return int((time.time() + self.ahead) * 1000)

    def command_headers(self, number=None, at=None, kind="application/json"):
        return [self.bearer, ("Okto-Command", number or str(uuid.uuid4())), ("Okto-Time", str(self.now() if at is None else at)),
                ("Content-Type", kind)]

    async def get(self, path, headers=(), *, line=None) -> Answer:
        own = line or await self.line()
        try:
            return await own.ask("GET", path, headers=[self.bearer, *headers])
        finally:
            if line is None:
                own.close()

    async def command(self, method, path, body=None, *, number=None, at=None, line=None, kind="application/json") -> Answer:
        data = body if isinstance(body, bytes) else b"" if body is None else json.dumps(body).encode()
        own = line or await self.line()
        try:
            return await own.ask(method, "/api/v1" + path, data, self.command_headers(number, at, kind))
        finally:
            if line is None:
                own.close()

    async def terminal(self, agent, *, line=None) -> Terminal:
        return await Terminal(line or await self.line()).open(f"/api/v1/consoles/{agent}/stream", [self.bearer])
