"""Which requests come directly from the person at this computer.

Nexus opens the dashboard, the terminals and the Administrator without a sign-in for
that person. A proxy or a tunnel that runs here also connects from a loopback address,
and then its visitor would get the same access. So the address alone is not enough.

A proxy that hides every sign of itself cannot be told from a local program. For this
reason the guide says never to point one at Nexus.
"""
from __future__ import annotations

import re
import socket
from dataclasses import dataclass
from ipaddress import ip_address
from typing import Any
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

from ....domain.server_origin import reachable_host

_PROXY_HEADERS = frozenset({"forwarded", "via", "x-real-ip", "x-client-ip", "x-cluster-client-ip",
    "true-client-ip", "cdn-loop"})
#: Where the login page sends the browser back to.
_OWN_HOST = re.compile(r"(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?")
_PROXY_PREFIXES = ("x-forwarded", "x-original-", "cf-", "tailscale-")


def host_name(value: str) -> str:
    """The name in an ``Origin`` or a ``Host``, in lower case and without the port.

    An opaque or broken value gives ``""``, which is not a local name.
    """
    try:
        return (urlsplit(value if "//" in value else f"//{value}").hostname or "").lower()
    except ValueError:
        return ""


def is_loopback(name: str) -> bool:
    name = name.removesuffix(".")
    # A name such as app.localhost can come from the network, so it does not count.
    if name == "localhost":
        return True
    try:
        address = ip_address(name)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def own_address(connection: HTTPConnection) -> str:
    """The address that the person at this computer opens. Nexus can listen on only one."""
    host = getattr(connection.app.state, "bind_host", "127.0.0.1")
    port = (connection.scope.get("server") or (None, 8202))[1]
    return f"http://{reachable_host(host)}:{port}"


def local_address(connection: HTTPConnection) -> str | None:
    """Where ``from_this_computer`` can be true. ``None``: Nexus listens only on a network address."""
    address = own_address(connection)
    return address if is_loopback(host_name(address)) else None


def through_proxy(connection: HTTPConnection) -> bool:
    """A sign that another program passed this request on.

    Browsers and the programs that call Nexus use HTTP/1.1. nginx used 1.0 for the
    program behind it until 1.29.7, and with its defaults that is its only sign.
    """
    return (connection.scope.get("http_version") == "1.0"
            or any(name in _PROXY_HEADERS or name.startswith(_PROXY_PREFIXES)
                   for name in connection.headers.keys()))


def _names_this_computer(connection: HTTPConnection, by_name: bool, address: str | None = None) -> bool:
    hosts = connection.headers.getlist("host")
    if len(hosts) != 1:
        return False
    name = host_name(hosts[0])
    if is_loopback(name) or address is not None and name == address:
        return True
    if not by_name or not name:
        return False
    # These names come with the port of Nexus. The address of a proxy has another one.
    try:
        port = urlsplit(f"//{hosts[0]}").port or 80
    except ValueError:
        return False
    here = socket.gethostname().lower()
    first = here.partition(".")[0]
    names = {"0.0.0.0", "::"}
    if first and first != "localhost":
        # The own network of a computer knows it as first.local, also when its full name is another one.
        names |= {here, first, f"{first}.local"}
    return name.removesuffix(".") in names and port == (connection.scope.get("server") or (None, None))[1]


def from_this_computer(connection: HTTPConnection, *, by_name: bool = False) -> bool:
    """A direct call from a program or a browser on this computer.

    It does not say that a page of Nexus made the call. For a browser, the caller must
    also examine ``Origin``.

    ``by_name`` also accepts the name of the computer and ``0.0.0.0``, for the scripts that
    use them. Another page can sometimes make such a name lead here, so never use it for
    something with the power of a shell.
    """
    return bool(connection.client and is_loopback(connection.client.host)
                and _names_this_computer(connection, by_name) and not through_proxy(connection))


PHONE = "okto_nexus.phone"


@dataclass(frozen=True, eq=False)
class PhoneMark:
    """The person of this computer, by a phone that proved itself. Only the gate of the phone port makes one.

    A request is text and this is an object, so no header, address or body can become one.
    """

    #: Of ``application.phones``. Its end takes the right away, also from an open stream.
    session: Any


def by_phone(connection: HTTPConnection) -> str | None:
    """The phone that the person uses for this call."""
    mark = connection.scope.get(PHONE)
    return mark.session.phone_id if type(mark) is PhoneMark and not mark.session.ended else None


def loopback_address(connection: HTTPConnection) -> str | None:
    """``http://name:port`` as the browser of this computer sees it. Through an SSH tunnel, the port is the one of the tunnel."""
    if not from_this_computer(connection) or connection.url.scheme != "http":
        return None
    host = connection.headers["host"].lower()
    return f"http://{host}" if _OWN_HOST.fullmatch(host) else None


def at_this_computer(connection: HTTPConnection) -> bool:
    """Also a call to the network address of this computer that starts on it.

    Both ends then have the same address. This is not enough to skip the sign-in.
    """
    if from_this_computer(connection, by_name=True):
        return True
    address = (connection.scope.get("server") or (None,))[0]
    return bool(address and connection.client and connection.client.host == address
                and _names_this_computer(connection, True, address.lower()) and not through_proxy(connection))
