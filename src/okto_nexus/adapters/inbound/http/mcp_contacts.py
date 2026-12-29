"""When each harness last used ``/mcp``, and what it calls itself.

The start of an MCP session and its tool list are passive reads: they do not
write to the database and do not count as agent activity. The dashboard still
has to show that the harness is connected, so this fact stays in memory.
"""

from __future__ import annotations

_NAME_LIMIT = 80


def local_mcp_url(host: str, port: int | None) -> str | None:
    """The address that a harness on this machine uses to reach this Server."""
    if port is None:
        return None
    if host in ("0.0.0.0", "::", "localhost"):
        host = "127.0.0.1"
    host = host.strip("[]")
    return f"http://{f'[{host}]' if ':' in host else host}:{port}/mcp/"


class McpContacts:
    """Only authenticated agents are recorded, so their number is the limit."""

    def __init__(self) -> None:
        self._contacts: dict[str, dict[str, str | None]] = {}

    def record(self, agent_id: str, at: str, client: str | None = None) -> None:
        known = self._contacts.get(agent_id)
        name = client or (known["client"] if known else None)
        self._contacts[agent_id] = {"at": at, "client": name}

    def get(self, agent_id: str) -> dict[str, str | None] | None:
        contact = self._contacts.get(agent_id)
        return dict(contact) if contact else None


def client_name(rpc: object) -> str | None:
    """Read the client name from an ``initialize`` request; it is text to display."""
    if type(rpc) is not dict or rpc.get("method") != "initialize":
        return None
    params = rpc.get("params")
    info = params.get("clientInfo") if type(params) is dict else None
    if type(info) is not dict:
        return None
    for key in ("title", "name"):
        value = info.get(key)
        if type(value) is str:
            text = "".join(char for char in value if char.isprintable()).strip()
            if text:
                return text[:_NAME_LIMIT]
    return None
