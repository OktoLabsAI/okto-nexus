"""Keys that let one running harness use ``/mcp`` as its agent.

A key lives in memory for as long as its process. It is not the agent's
permanent key, it opens no other address and it never authorizes administration.
"""

from __future__ import annotations

from ..domain.keys import hash_api_key, new_administrator_key, new_console_key


class ConsoleKeys:
    def __init__(self, address: str | None = None) -> None:
        #: Where a harness on this computer finds ``/mcp``. ``None``: it cannot reach it.
        self.address = address
        self._agents: dict[str, str] = {}

    def issue(self, agent_id: str) -> tuple[str, str]:
        key = new_console_key()
        self._agents[hash_api_key(key)] = agent_id
        return self.address or "", key

    def resolve(self, key: str) -> str | None:
        return self._agents.get(hash_api_key(key))

    def revoke(self, key: str | None) -> None:
        if key is not None:
            self._agents.pop(hash_api_key(key), None)


class AdministratorKeys:
    """The key of the turn that the Administrator does now. No other key opens its tools,
    and this one opens nothing else."""

    def __init__(self, address: str | None = None) -> None:
        self.address = address
        self._valid: set[str] = set()

    def issue(self, _agent_id: str) -> tuple[str, str]:
        key = new_administrator_key()
        self._valid.add(hash_api_key(key))
        return self.address or "", key

    def valid(self, key: str) -> bool:
        return hash_api_key(key) in self._valid

    def revoke(self, key: str | None) -> None:
        if key is not None:
            self._valid.discard(hash_api_key(key))
