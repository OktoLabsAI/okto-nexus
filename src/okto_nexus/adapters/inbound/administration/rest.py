"""Calls of the dashboard API inside this process, for the Administrator.

The same routes, checks and rules apply as when the person uses the dashboard.
The harness never gets this access: it can only name an operation.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from ....errors import ERROR_CODES, ErrorCode, OktoNexusError
from ..http.identity_ctx import administrator_call

_NAME = re.compile(r"\{(\w+)\}")


def part(value: Any) -> str:
    """One part of a path. A value can never change which address is called."""
    text = str(value)
    if text in ("", ".", ".."):
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "An identity is missing or not valid.", {})
    return quote(text, safe="").replace("{", "%7B").replace("}", "%7D")


class Rest:
    def __init__(self, app) -> None:
        self._app = app
        self._client = None

    async def __call__(self, method: str, path: str, body: Any = None, *, query: dict[str, str] | None = None) -> Any:
        import httpx

        if self._client is None:
            transport = httpx.ASGITransport(app=self._app, raise_app_exceptions=False, client=("127.0.0.1", 1))
            self._client = httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1", timeout=None)
        token = administrator_call.set(True)
        try:
            answer = await self._client.request(method, "/api/v1" + path, json=body, params=query)
        finally:
            administrator_call.reset(token)
        try:
            found = answer.json()
        except ValueError:
            found = None
        if isinstance(found, dict) and found.get("ok") and answer.status_code < 400:
            return found.get("data")
        raise self._refusal(found)

    async def run(self, calls) -> Any:
        """Several calls in order. ``{policy_id}`` in a path is a value of an earlier answer."""
        known: dict[str, Any] = {}
        answer = None
        for method, path, body in calls:
            answer = await self(method, _NAME.sub(lambda name: part(known[name.group(1)]), path), body)
            known |= answer if isinstance(answer, dict) else {}
        return answer

    @staticmethod
    def _refusal(found: Any) -> OktoNexusError:
        error = found.get("error") if isinstance(found, dict) else None
        if isinstance(error, dict):
            code = error.get("code")
            return OktoNexusError(code if code in ERROR_CODES else ErrorCode.CONFLICT,
                                  str(error.get("message") or "Nexus refused this."), error.get("details") or {})
        problems = found.get("detail") if isinstance(found, dict) else None
        if isinstance(problems, list):
            words = "; ".join(f"{'.'.join(str(item) for item in problem.get('loc', ())[1:])}: {problem.get('msg')}"
                              for problem in problems if isinstance(problem, dict))
            return OktoNexusError(ErrorCode.VALIDATION_ERROR, words or "The values are not valid.", {})
        return OktoNexusError(ErrorCode.CONFLICT, "Nexus could not do this.", {})
