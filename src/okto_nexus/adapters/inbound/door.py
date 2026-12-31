"""A port that everybody in the network can reach: the one of the other computers, and the one of the phones."""

from __future__ import annotations

import contextlib
import os
import socket
from collections import Counter

#: Connections that did not say yet who they are.
_MAX_STRANGERS = 64


def own_address() -> str | None:
    """The address of this computer in its network. Nothing is sent."""
    with contextlib.suppress(OSError), socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))  # Reserved for documentation: only the route matters.
        return probe.getsockname()[0]
    return None


def shown_address(host: str, port: int) -> str:
    """What another device uses to reach a port that listens on ``host``."""
    host = host if host not in ("0.0.0.0", "::", "") else own_address() or "127.0.0.1"
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


class Door(socket.socket):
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
