"""The port of the phones: TLS 1.3 with the certificate of Nexus, in the event loop of the main server."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import errno
import logging
import socket
import ssl
from collections.abc import Callable, Coroutine, Iterator
from typing import Any

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol
from uvicorn.protocols.websockets.wsproto_impl import WSProtocol
from uvicorn.server import ServerState

from ....application.phones import Session
from ..door import Door, shown_address
from .gate import CONTENT, EVENTS, TERMINAL

_TLS_SECONDS = 5
_STRANGER_SECONDS = 15.0
#: Uvicorn ends a quiet connection after 75 seconds, but not one with a part of a request.
_QUIET_SECONDS = 90.0
_LEAVE_SECONDS = 2.0
#: For each phone: events, terminal, and two for calls. Files have own places, or a call would end a long one.
_MAX_CONNECTIONS, _MAX_FILES = 4, 2
_LOG = logging.getLogger(__name__)
#: Everybody can send a broken request, and the lines of uvicorn have paths with names of agents.
_QUIET = logging.getLogger("okto_nexus.phones.connections")
_QUIET.setLevel(logging.ERROR)


class PhoneConnection:
    def __init__(self, port: PhonePort) -> None:
        self._port = port
        self.transport: asyncio.Transport | None = None
        self.session: Session | None = None
        #: Of a phone that has no session yet.
        self.binding: str | None = None
        self.kind: str | None = None
        self.calls = 0
        self.last = 0.0
        #: Its last answer is on its way, so nothing cuts it.
        self.leaving = False
        #: Of an open terminal: closes it with the reason.
        self.replace: Callable[[], Coroutine[Any, Any, None]] | None = None
        self._trusted = False
        self._limit: asyncio.TimerHandle | None = None

    def made(self, transport: asyncio.Transport) -> None:
        self.transport = transport
        self._port.connections.add(self)
        self._limit = asyncio.get_running_loop().call_later(_STRANGER_SECONDS, self.end)
        if not self._port.takes_calls:  # The port closed while TLS started.
            self.end()

    def lost(self) -> None:
        self._port.connections.discard(self)
        self._limit.cancel()

    @property
    def owner(self) -> str | None:
        return self.session.phone_id if self.session is not None else self.binding

    def trust(self, binding: str) -> None:
        """This is no stranger any more, but a phone that the person did not allow yet."""
        self.binding, self.last = binding, asyncio.get_running_loop().time()
        self._known()
        self._port.make_place(self)
        self._wait()

    def _known(self) -> None:
        self._limit.cancel()
        if not self._trusted:
            self._trusted = True
            self._port.knows(self)

    def _wait(self) -> None:
        """For the next request, also when only a part of it arrives."""
        self._limit.cancel()
        if self in self._port.connections:
            self._limit = asyncio.get_running_loop().call_later(_QUIET_SECONDS, self.end)

    def end(self) -> None:
        self._port.connections.discard(self)
        self._limit.cancel()
        self.transport.abort()

    def end_replaced(self) -> None:
        if self.replace is None:
            return self.end()
        self.leaving = True
        loop = asyncio.get_running_loop()
        self._port.keep(loop.create_task(self.replace(), name="phone-terminal-replaced"))
        loop.call_later(_LEAVE_SECONDS, self.end)  # The old one is often a network that is gone.

    @contextlib.contextmanager
    def call(self, session: Session, kind: str) -> Iterator[None]:
        self._known()
        self.session, self.kind, self.last = session, kind, asyncio.get_running_loop().time()
        self.calls += 1
        self._port.make_place(self)
        try:
            yield
        finally:
            self.calls -= 1
            self.replace = None
            if kind != CONTENT:  # The end of a file can still be on its way, and no call may take its place.
                self.kind = None
            self._wait()

    def moved(self) -> bool:
        """The phone took a piece of a file. ``False`` when it is gone."""
        self.last = asyncio.get_running_loop().time()
        return self in self._port.connections


class _Http(H11Protocol):
    def __init__(self, *given, **named) -> None:
        super().__init__(*given, **named)
        self.logger, self.access_log = _QUIET, False

    def connection_made(self, transport) -> None:
        self.app_state["connection"].made(transport)
        super().connection_made(transport)

    def connection_lost(self, exc) -> None:
        self.app_state["connection"].lost()
        super().connection_lost(exc)


class _WebSocket(WSProtocol):
    def __init__(self, *given, **named) -> None:
        super().__init__(*given, **named)
        self.logger = _QUIET

    def connection_lost(self, exc) -> None:
        self.app_state["connection"].lost()
        super().connection_lost(exc)


class PhonePort:
    def __init__(self, gate, context: ssl.SSLContext, *, host: str, port: int) -> None:
        self._context = context
        self._host = host
        self.port = port
        #: Why it could not open.
        self.problem: str | None = None
        self.connections: set[PhoneConnection] = set()
        #: Also while another program has the port: the calls of the relay do not use it.
        self.takes_calls = False
        self._door: Door | None = None
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task] = set()
        self._config = uvicorn.Config(
            gate, interface="asgi3", http=_Http, ws=_WebSocket, lifespan="off", log_config=None, proxy_headers=False,
            server_header=False, date_header=False, timeout_keep_alive=75, ws_ping_interval=20, ws_ping_timeout=25,
            ws_per_message_deflate=False, ws_max_size=1024 * 1024, h11_max_incomplete_event_size=16 * 1024)
        self._config.load()
        self._config.loaded_app = gate  # At the level "trace", uvicorn would write each header into the log.
        self._state = ServerState()

    def _protocol(self) -> _Http:
        return _Http(self._config, self._state, {"connection": PhoneConnection(self)})

    def address(self) -> str:
        return shown_address(self._host, self.port)

    async def open(self) -> None:
        self.takes_calls = True
        if self._server is None:
            await asyncio.create_task(self._open(), context=contextvars.Context())

    async def _open(self) -> None:
        """In an empty context. Each connection gets the one of the opening, which else says who made that request."""
        door = None
        try:
            door = Door(self._host, self.port)
            self._server = await asyncio.get_running_loop().create_server(
                self._protocol, sock=door, ssl=self._context, ssl_handshake_timeout=_TLS_SECONDS, ssl_shutdown_timeout=2)
        except OSError as error:
            if door is not None:
                door.close()
            problem = (f"Another program uses port {self.port} on this computer. Close it, or start Nexus with --mobile-port "
                       "and another number." if error.errno == errno.EADDRINUSE else
                       f"Nexus could not open port {self.port} for phones: {error.strerror or error}.")
            if problem != self.problem:
                _LOG.warning("%s", problem)
            self.problem = problem
            return
        self._door, self.problem = door, None

    async def close(self) -> None:
        """The connections end first: ``wait_closed`` waits for each one since Python 3.12."""
        server, self._server, self.problem = self._server, None, None
        self.takes_calls = False
        if server is not None:
            server.close()
        for task in self._tasks:
            task.cancel()
        for connection in list(self.connections):
            connection.end()
        if server is not None:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(2):
                    await server.wait_closed()
        self._door = None

    async def join(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """The other end of a new connection, for the relay. It does not use the open port."""
        here, there = socket.socketpair()
        here.setblocking(False)
        there.setblocking(False)
        self.keep(asyncio.create_task(self._serve(there), name="phone-relay-tls", context=contextvars.Context()))
        return await asyncio.open_connection(sock=here)

    def keep(self, task: asyncio.Task) -> None:
        """The event loop itself does not keep a task."""
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _serve(self, connection: socket.socket) -> None:
        try:
            await asyncio.get_running_loop().connect_accepted_socket(
                self._protocol, connection, ssl=self._context, ssl_handshake_timeout=_TLS_SECONDS, ssl_shutdown_timeout=2)
        except OSError:  # The other side is no phone, or it left.
            connection.close()

    def knows(self, connection: PhoneConnection) -> None:
        if self._door is not None and not connection.transport.is_closing():
            self._door.knows(connection)

    def make_place(self, new: PhoneConnection) -> None:
        """A new stream or terminal replaces the old one. Else, with too many, the one that was quiet for the longest time ends."""
        others = [other for other in self.connections if other is not new and other.owner == new.owner and not other.leaving]
        for other in list(others):
            if new.kind in (EVENTS, TERMINAL) and other.kind == new.kind:
                others.remove(other)
                other.end_replaced()
        file = new.kind == CONTENT
        others = sorted((other for other in others if (other.kind == CONTENT) == file), key=lambda other: (other.calls > 0, other.last))
        for other in others[:max(0, len(others) + 1 - (_MAX_FILES if file else _MAX_CONNECTIONS))]:
            other.end()

    def end(self, session: Session) -> None:
        for connection in list(self.connections):
            if connection.session is session and not connection.leaving:
                connection.end()

    def online(self) -> set[str]:
        return {connection.session.phone_id for connection in self.connections
                if connection.session is not None and not connection.session.ended}
