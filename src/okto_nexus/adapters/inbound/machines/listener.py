"""Accept the other computers. The port is open only while somebody can use it."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import socket
from collections import Counter
from pathlib import Path

from nexus_connector_core.console.link import LinkLost
from nexus_connector_core.console.pairing import CLOSED, STEP_SECONDS, Refused
from nexus_connector_core.console.websocket import FIRST_MESSAGES, WebSocketWire

from ....application.console_machines import WINDOW_SECONDS, ConsoleMachineService
from ....errors import ErrorCode, OktoNexusError
from .certificate import server_certificate

#: Connections that did not say yet who they are.
_MAX_STRANGERS = 64
_LOOK_SECONDS = 30.0
_LOG = logging.getLogger(__name__)


def own_address() -> str | None:
    """The address of this computer in its network. Nothing is sent."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # Reserved for documentation: only the route matters.
        return probe.getsockname()[0]
    return None


class _Door(socket.socket):
    """The open port. Everybody in the network can connect to it, and each connection takes one of
    the few files that this process can open. With too many strangers, the oldest one of the address
    that has most of them leaves. So a computer that says at once who it is always gets in.

    On Windows, asyncio does not use ``accept``. A process can open many files there."""

    def __init__(self, host: str, port: int) -> None:
        family, kind, protocol, _, address = socket.getaddrinfo(host or None, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)[0]
        super().__init__(family, kind, protocol)
        self._strangers: list[tuple[socket.socket, str]] = []
        try:
            if os.name == "posix":
                self.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            if family == socket.AF_INET6:
                self.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
            self.bind(address)
        except BaseException:
            self.close()
            raise

    def accept(self):
        connection, address = super().accept()
        self._strangers = [item for item in self._strangers if item[0].fileno() >= 0]
        if len(self._strangers) >= _MAX_STRANGERS:
            [(busiest, _)] = Counter(host for _, host in self._strangers).most_common(1)
            leaves = next(item for item in self._strangers if item[1] == busiest)
            self._strangers.remove(leaves)
            with contextlib.suppress(OSError):  # Its owner closes it when it sees the end.
                leaves[0].shutdown(socket.SHUT_RDWR)
        self._strangers.append((connection, address[0]))
        return connection, address

    def knows(self, connection) -> None:
        """This one stays."""
        number = connection.transport.get_extra_info("socket").fileno()
        self._strangers = [item for item in self._strangers if item[0].fileno() != number]


class MachineListener:
    def __init__(self, service: ConsoleMachineService, *, home: Path, host: str) -> None:
        self._service = service
        self._home = home
        self._host = host
        self._server = None
        self._door: _Door | None = None
        self._owner: asyncio.Task | None = None
        self._opening = asyncio.Lock()

    def address(self) -> str:
        """What a person types on the other computer."""
        host = self._host if self._host not in ("0.0.0.0", "::", "") else own_address() or "127.0.0.1"
        return f"[{host}]:{self._service.port}" if ":" in host else f"{host}:{self._service.port}"

    async def start(self) -> None:
        self._owner = asyncio.create_task(self._watch(), name="console-machines-port")

    async def shutdown(self) -> None:
        if self._owner is not None:
            self._owner.cancel()
            await asyncio.gather(self._owner, return_exceptions=True)
        await self._close()

    async def _watch(self) -> None:
        while True:
            self._service.changed.clear()
            try:
                await (self.open() if self._service.wants_port() else self._close())
            except OktoNexusError as error:
                _LOG.warning("%s", error.message)
            with contextlib.suppress(TimeoutError):
                # On Python 3.11, wait_for can lose the cancellation of shutdown().
                async with asyncio.timeout(_LOOK_SECONDS):
                    await self._service.changed.wait()

    async def open(self) -> None:
        async with self._opening:
            if self._server is not None:
                return
            from websockets.asyncio.server import serve

            try:
                context, self._certificate = await asyncio.to_thread(server_certificate, self._home)
                self._door = _Door(self._host, self._service.port)
                self._server = await serve(self._connection, sock=self._door, ssl=context, ssl_handshake_timeout=STEP_SECONDS,
                                           compression=None, max_size=FIRST_MESSAGES, open_timeout=STEP_SECONDS,
                                           close_timeout=2, ping_interval=None, server_header=None)
            except OSError as error:
                if self._door is not None:
                    self._door.close()
                taken = error.errno == errno.EADDRINUSE
                self._service.problem = (
                    f"Another program uses port {self._service.port} on this computer. Close it, or start Nexus with "
                    "--machine-port and another number." if taken else
                    f"Nexus could not open port {self._service.port} for other computers: {error.strerror or error}.")
                raise OktoNexusError(ErrorCode.CONFLICT, self._service.problem, {}) from error
            self._service.problem = None

    async def _close(self) -> None:
        async with self._opening:
            server, self._server = self._server, None
            if server is not None:
                server.close()
                await server.wait_closed()

    # -- one connection ------------------------------------------------------

    async def _connection(self, connection) -> None:
        wire = WebSocketWire(connection)
        try:
            hello = await self._step(wire)
            if "pair" in hello:
                return await self._new(wire, hello, connection)
            machine = await self._valid(self._service.recognize(hello))
            self._door.knows(connection)
            wire.trust()
            await wire.send_object({"welcome": machine.name, "boot": self._service.boot(machine)})
            await self._service.run(machine, wire, str(hello.get("boot")))
        except Refused as refused:
            with contextlib.suppress(LinkLost):
                await wire.send_object({"refused": refused.reason, "message": refused.message})
        except (LinkLost, TimeoutError):
            pass

    @staticmethod
    async def _step(wire: WebSocketWire) -> dict:
        async with asyncio.timeout(STEP_SECONDS):
            return await wire.receive_object()

    @staticmethod
    async def _valid(work):
        """What a stranger sends can have any form, for example text that no database takes."""
        try:
            return await work
        except (ValueError, TypeError) as error:
            raise LinkLost("The computer sent a message that is not valid.") from error

    async def _new(self, wire: WebSocketWire, hello: dict, connection) -> None:
        """The conversation that ``nexus_connector_core.console.pairing`` describes."""
        async def number(mine: str) -> str:
            await wire.send_object({"number": mine})
            return str((await self._step(wire)).get("number"))

        item = await self._valid(self._service.propose(hello, certificate=self._certificate, number=number,
                                                       address=str(connection.remote_address[0])))
        self._door.knows(connection)
        # The computer says nothing while the person compares the code. A message means that it left.
        left = asyncio.create_task(wire.receive_object())
        try:
            await wire.send_object({"wait": item.machine.name})
            await asyncio.wait({left, item.decision}, timeout=WINDOW_SECONDS, return_when=asyncio.FIRST_COMPLETED)
            if item.decision.done():
                await wire.send_object({"allowed": item.decision.result().name})
            elif not left.done():
                raise Refused(CLOSED, "Nobody allowed this computer in Nexus.")
        finally:
            self._service.withdraw(item)
            left.cancel()
            await asyncio.gather(left, return_exceptions=True)
