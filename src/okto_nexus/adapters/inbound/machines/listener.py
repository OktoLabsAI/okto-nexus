"""Accept the other computers. The port is open only while somebody can use it."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import socket
from pathlib import Path

from nexus_connector_core.console.link import LinkLost
from nexus_connector_core.console.pairing import CLOSED, STEP_SECONDS, Refused
from nexus_connector_core.console.websocket import FIRST_MESSAGES, WebSocketWire

from ....application.console_machines import (
    WINDOW_SECONDS,
    ConsoleMachineService,
    Refused,
)
from ....errors import ErrorCode, OktoNexusError
from .certificate import server_certificate

#: Connections that did not say yet who they are.
_MAX_UNKNOWN = 32
_LOOK_SECONDS = 30.0
_LOG = logging.getLogger(__name__)


def own_address() -> str | None:
    """The address of this computer in its network. Nothing is sent."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # Reserved for documentation: only the route matters.
        return probe.getsockname()[0]
    return None


class MachineListener:
    def __init__(self, service: ConsoleMachineService, *, home: Path, host: str) -> None:
        self._service = service
        self._home = home
        self._host = host
        self._server = None
        self._owner: asyncio.Task | None = None
        self._opening = asyncio.Lock()
        self._unknown = 0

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
                await asyncio.wait_for(self._service.changed.wait(), _LOOK_SECONDS)

    async def open(self) -> None:
        async with self._opening:
            if self._server is not None:
                return
            from websockets.asyncio.server import serve

            try:
                context, self._certificate = await asyncio.to_thread(server_certificate, self._home)
                self._server = await serve(self._connection, self._host, self._service.port, ssl=context, compression=None,
                                           max_size=FIRST_MESSAGES, open_timeout=STEP_SECONDS, close_timeout=2,
                                           ping_interval=None, server_header=None)
            except OSError as error:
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
        if self._unknown >= _MAX_UNKNOWN:
            return
        self._unknown += 1
        try:
            try:
                hello = await self._step(wire)
                if "pair" in hello:
                    return await self._new(wire, hello, str(connection.remote_address[0]))
                machine = await self._service.recognize(hello)
                await wire.send_object({"welcome": machine.name, "boot": self._service.boot(machine)})
            finally:
                self._unknown -= 1
            wire.trust()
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

    async def _new(self, wire: WebSocketWire, hello: dict, address: str) -> None:
        """The conversation that ``nexus_connector_core.console.pairing`` describes."""
        async def number(mine: str) -> str:
            await wire.send_object({"number": mine})
            return str((await self._step(wire)).get("number"))

        item = await self._service.propose(hello, certificate=self._certificate, address=address, number=number)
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
