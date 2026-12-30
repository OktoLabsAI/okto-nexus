"""Run a call of the Nexus tools that came from an agent on another computer.

It goes through ``/mcp`` of this Server with a key for this one call, so the same
rules apply as for every other agent.
"""

from __future__ import annotations

import json
from typing import Any

from ....application.agent_console_keys import ConsoleKeys

_MCP_VERSION = "mcp-protocol-version"


class McpToolCalls:
    def __init__(self, app, *, factory, repository, machines, keys: ConsoleKeys) -> None:
        self._app = app
        self._factory = factory
        self._repository = repository
        self._machines = machines
        self._keys = keys
        self._client = None

    async def __call__(self, machine_id: str, *, agent_id: str, body: str, version: str | None = None) -> dict[str, Any]:
        """``{status, type, body}``"""
        import anyio
        import httpx

        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return self._repository.profile(uow, agent_id)

        profile = await anyio.to_thread.run_sync(read)
        if profile is None or profile.machine_id != machine_id or not profile.nexus_tools:
            return {"status": 403, "type": "application/json", "body": '{"error": "This agent does not run on this computer."}'}
        here = self._here(body, self._machines().project(machine_id, profile.folder))
        if here is None:
            return {"status": 400, "type": "application/json", "body": '{"error": "This call is not valid."}'}
        if self._client is None:
            self._client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self._app, raise_app_exceptions=False),
                                             base_url="http://127.0.0.1", timeout=None)
        address, key = self._keys.issue(agent_id)
        try:
            answer = await self._client.post(
                address or "/mcp/", content=here.encode(),
                headers={"x-api-key": key, "content-type": "application/json", "accept": "application/json, text/event-stream"}
                | ({_MCP_VERSION: version} if version else {}))
        finally:
            self._keys.revoke(key)
        return {"status": answer.status_code, "type": answer.headers.get("content-type", ""), "body": answer.text}

    @staticmethod
    def _here(body: str, project: str) -> str | None:
        """A folder of the other computer means nothing here. The project has its own one.

        The tools read only what this function understood and wrote again. With the text that
        came, another reader could find a folder of this computer in it. ``None`` refuses it."""
        try:
            call = json.loads(body)
        except (ValueError, RecursionError):
            return None
        if not isinstance(call, dict):
            return None
        given = call.get("params")
        given = given.get("arguments") if isinstance(given, dict) else None
        if isinstance(given, dict) and "project_root" in given:
            given["project_root"] = project
        return json.dumps(call)
