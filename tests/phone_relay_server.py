"""A certificate authority, a small relay that can also behave badly, and the real relay of okto-nexus-mobile-server-infra.
Only for tests."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import socket
import ssl
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from phone_client import free_port


def authority(folder: Path, name: str = "localhost", *, days: int = 0) -> tuple[Path, Path, Path]:
    """``(authority, certificate, key)`` for a server with this name. ``days``: as if it was made on another day."""
    now = datetime.now(UTC) + timedelta(days=days)

    def certificate(subject, issuer, key, signer, *, ca):
        builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer).public_key(key.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=2))
                   .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True)
                   .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                   .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()), critical=False)
                   .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=ca, crl_sign=ca, content_commitment=False, key_encipherment=False,
                                                data_encipherment=False, key_agreement=False, encipher_only=False, decipher_only=False), critical=True))
        if not ca:
            builder = (builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False)
                       .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False))
        return builder.sign(signer, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)

    def named(text):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, text)])

    root, key = ec.generate_private_key(ec.SECP256R1()), ec.generate_private_key(ec.SECP256R1())
    folder.mkdir(parents=True, exist_ok=True)
    paths = tuple(folder / f"{name}-{part}.pem" for part in ("authority", "certificate", "key"))
    paths[0].write_bytes(certificate(named("Test"), named("Test"), root, root, ca=True))
    paths[1].write_bytes(certificate(named(name), named("Test"), key, root, ca=False))
    paths[2].write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return paths


class SmallRelay:
    """``answer`` is what a computer hears after its hello, or None for silence. Everything runs in the loop of the test."""

    def __init__(self, folder: Path, *, name="localhost", days=0):
        self.authority, certificate, key = authority(folder, name, days=days)
        self._context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._context.load_cert_chain(certificate, key)
        self.port, self.name = free_port(), name
        self.address = f"localhost:{self.port}"
        self.nonce, self.answer, self.status = "ab" * 32, {"type": "ready"}, b"101 Switching Protocols"
        self.first: bytes | None = None  # Raw bytes instead of the challenge.
        self.computers, self.hellos, self.heard, self.requests = [], [], [], []
        self.unused, self.spare_ended = None, None  # The number of a spare connection for which no phone comes.
        self._waiting: dict[str, asyncio.Future] = {}
        self._tasks: set[asyncio.Task] = set()

    async def __aenter__(self):
        self._server = await asyncio.start_server(self._client, "127.0.0.1", self.port, ssl=self._context)
        return self

    async def __aexit__(self, *error):
        self._server.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def say(self, *messages) -> None:
        """To the newest computer."""
        self.computers[-1].write(b"".join(m if isinstance(m, bytes) else json.dumps(m).encode() + b"\n" for m in messages))

    @property
    def passes(self):
        return next((message["passes"] for message in reversed(self.heard) if message["type"] == "phones"), None)

    async def call(self, *, spare=False, seconds=5.0):
        """Raw bytes of the port of the phones."""
        number = secrets.token_hex(16)
        self._waiting[number] = asyncio.get_running_loop().create_future()
        self.say({"type": "spare" if spare else "call", "id": number})
        async with asyncio.timeout(seconds):
            return await self._waiting[number]

    async def _client(self, reader, writer):
        self._tasks.add(asyncio.current_task())
        with contextlib.suppress(OSError, asyncio.IncompleteReadError):
            head = (await reader.readuntil(b"\r\n\r\n")).decode()
            path = head.split()[1]
            headers = {name.lower(): value for name, _, value in (row.partition(": ") for row in head.split("\r\n")[1:])}
            self.requests.append((path, headers))
            if path == "/v1/phone":
                far = await self.call()
                writer.write(b"HTTP/1.1 101 Switching Protocols\r\n\r\n")
                await self.join((reader, writer), far)
                return
            if self.unused and headers.get("okto-call") == self.unused:
                self.spare_ended = False
                await reader.read(1)
                self.spare_ended = True
                return
            if self.status is None:
                await asyncio.sleep(60)
            writer.write(b"HTTP/1.1 " + self.status + b"\r\nUpgrade: okto-relay/1\r\n\r\n")
            if path == "/v1/answer" and self.status.startswith(b"101"):
                self._waiting.pop(headers["okto-call"]).set_result((reader, writer))
                await asyncio.sleep(3600)
            if self.status.startswith(b"101"):
                await self._computer(reader, writer)
        writer.close()

    async def _computer(self, reader, writer):
        writer.write(self.first or json.dumps({"type": "challenge", "nonce": self.nonce}).encode() + b"\n")
        self.hellos.append(json.loads(await reader.readline() or b"null"))
        if self.answer is not None:
            writer.write(json.dumps(self.answer).encode() + b"\n")
            if self.answer["type"] == "refused":
                return
        self.computers.append(writer)
        while line := await reader.readline():
            self.heard.append(json.loads(line))

    @staticmethod
    async def join(one, two, change=None):
        """``change`` makes other pieces of what ``one`` sends."""
        async def copy(reader, writer, change=None):
            with contextlib.suppress(OSError):
                while data := await reader.read(65536):
                    for part in change(data) if change else [data]:
                        writer.write(part)
                    await writer.drain()
            writer.close()  # Also when the other side broke.

        await asyncio.gather(copy(one[0], two[1], change), copy(two[0], one[1]))

    def phone_way(self):
        return "localhost", self.port, str(self.authority)


class GoRelay:
    """``source`` is the folder ``server``, or a folder with the programs ``relay`` and ``ticket``."""

    def __init__(self, source: Path, folder: Path):
        self.folder, self.port, self._process = folder, free_port(), None
        folder.mkdir(parents=True, exist_ok=True)
        self.programs = source
        if (source / "go.mod").exists():
            self.programs = folder / "bin"
            self.programs.mkdir(exist_ok=True)
            subprocess.run(["go", "build", "-o", f"{self.programs}/", "./cmd/relay", "./cmd/ticket"], cwd=source, check=True, timeout=90)
        self.authority, certificate, key = authority(folder / "tls")
        self.guests, self.blocked = folder / "guests", folder / "blocked"
        self.let_in()
        self.blocked.write_text('{"computers":[],"versions":[]}')
        (folder / "data").mkdir(exist_ok=True)
        self._ticket("new")
        self._environment = {
            "RELAY_HOST": "localhost", "RELAY_LISTEN": f"127.0.0.1:{self.port}", "RELAY_LOCAL": f"127.0.0.1:{free_port()}",
            "RELAY_DATA": str(folder / "data"), "RELAY_ISSUER": self._ticket("public"), "RELAY_CERTIFICATE": str(certificate), "RELAY_KEY": str(key),
            "RELAY_GUEST_FILE": str(self.guests), "RELAY_BLOCK_FILE": str(self.blocked)}
        self.address = f"localhost:{self.port}"

    def let_in(self, *computers) -> None:
        self.guests.write_text(json.dumps({"computers": computers}))

    def _ticket(self, *words) -> str:
        done = subprocess.run([str(self.programs / "ticket"), words[0], "--key", str(self.folder / "issuer.pem"), *words[1:]],
                              capture_output=True, text=True, check=True, timeout=20)
        return done.stdout.strip()

    def ticket(self, computer: str) -> str:
        return self._ticket("sign", "--computer", computer, "--days", "2")

    def start(self) -> None:
        self._log = open(self.folder / "relay.log", "ab")
        self._process = subprocess.Popen([str(self.programs / "relay")], env={"PATH": os.environ["PATH"], **self._environment},
                                         stdout=self._log, stderr=self._log)
        for _ in range(200):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            assert self._process.poll() is None, (self.folder / "relay.log").read_text()
            time.sleep(0.05)
        raise AssertionError("The relay does not listen.")

    def stop(self) -> None:
        if self._process is not None:
            self._process.terminate()
            self._process.wait(20)
            self._process = None
            self._log.close()

    def phone_way(self):
        """For ``PhoneClient(relay=…)``."""
        return "localhost", self.port, str(self.authority)
