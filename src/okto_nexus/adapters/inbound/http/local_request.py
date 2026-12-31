"""Which requests come directly from the person at this computer.

Nexus opens the dashboard, the terminals and the Administrator without a sign-in for
that person. A proxy or a tunnel that runs here also connects from a loopback address,
and then its visitor would get the same access. So the address alone is not enough.

A proxy that hides every sign of itself cannot be told from a local program. For this
reason the guide says never to point one at Nexus.
"""
from __future__ import annotations

import socket
from ipaddress import ip_address
from urllib.parse import urlsplit

from starlette.requests import HTTPConnection

_PROXY_HEADERS = frozenset({"forwarded", "via", "x-real-ip", "x-client-ip", "x-cluster-client-ip",
    "true-client-ip", "cdn-loop"})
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
    if name == "localhost":
        return True
    try:
        address = ip_address(name)
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def through_proxy(connection: HTTPConnection) -> bool:
    """A sign that another program passed this request on.

    Browsers and the programs that call Nexus use HTTP/1.1. nginx used 1.0 for the
    program behind it until 1.29.7, and with its defaults that is its only sign.
    """
    return (connection.scope.get("http_version") == "1.0"
            or any(name in _PROXY_HEADERS or name.startswith(_PROXY_PREFIXES)
                   for name in connection.headers.keys()))


def _names_this_computer(connection: HTTPConnection, address: str | None = None) -> bool:
    hosts = connection.headers.getlist("host")
    if len(hosts) != 1:
        return False
    name = host_name(hosts[0])
    if is_loopback(name) or address is not None and name == address:
        return True
    # A program here can also use the name of the computer. It then names the port of
    # Nexus too, and the address of a proxy has another one.
    server = connection.scope.get("server") or (None, None)
    return name == socket.gethostname().lower() and hosts[0].endswith(f":{server[1]}")


def from_this_computer(connection: HTTPConnection) -> bool:
    """A direct call from a program or a browser on this computer.

    It does not say that a page of Nexus made the call. For a browser, the caller must
    also examine ``Origin``.
    """
    return bool(connection.client and is_loopback(connection.client.host)
                and _names_this_computer(connection) and not through_proxy(connection))


def at_this_computer(connection: HTTPConnection) -> bool:
    """Also a call to the network address of this computer that starts on it.

    Both ends then have the same address. This is not enough to skip the sign-in.
    """
    if from_this_computer(connection):
        return True
    address = (connection.scope.get("server") or (None,))[0]
    return bool(address and connection.client and connection.client.host == address
                and _names_this_computer(connection, address.lower()) and not through_proxy(connection))
