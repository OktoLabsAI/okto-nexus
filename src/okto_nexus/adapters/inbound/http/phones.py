"""The page "Phones" of the dashboard. A phone gets a terminal, so these routes have the rule of terminals: no agent
with its key, also not from this computer.

No route is for a phone: the gate of its port does not have them, and ``terminal_allowed`` says no to a phone.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from ....errors import ErrorCode, OktoNexusError
from .dashboard_access import terminal_allowed
from .operator_auth import same_origin_request
from .routes import _err, _map_error, _ok, _require_operator


class NameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)


def build_router() -> APIRouter:
    router = APIRouter()

    async def answer(request: Request, work: Callable[[Any], Awaitable[Any]]):
        if not await terminal_allowed(request):
            response = _err(403, ErrorCode.PERMISSION_DENIED, "Phones are managed on the computer that runs Nexus.")
        elif not same_origin_request(request):  # Another page could else open the port, or allow a phone.
            response = _err(403, "CROSS_ORIGIN_BLOCKED", "Use the Nexus dashboard for this.")
        else:
            try:
                _require_operator()
                response = _ok(await work(request.app.state.phones))
            except OktoNexusError as error:
                response = _map_error(error)
        response.headers["Cache-Control"] = "no-store"
        return response

    @router.get("/phones")
    async def list_phones(request: Request):
        async def work(phones):
            return phones.describe()
        return await answer(request, work)

    @router.post("/phones/connect")
    async def connect_phone(request: Request):
        async def work(phones):
            return {"qr": await phones.invite()}
        return await answer(request, work)

    @router.post("/phones/pending/{pending_id}/allow")
    async def allow_phone(request: Request, pending_id: str):
        async def work(phones):
            return {"id": await phones.allow(pending_id)}
        return await answer(request, work)

    @router.post("/phones/pending/{pending_id}/refuse")
    async def refuse_phone(request: Request, pending_id: str):
        async def work(phones):
            phones.refuse(pending_id)
        return await answer(request, work)

    @router.post("/phones/server/retry")
    async def retry_server(request: Request):
        async def work(phones):
            phones.retry()
        return await answer(request, work)

    @router.patch("/phones/{phone_id}")
    async def rename_phone(request: Request, phone_id: str, body: NameBody):
        return await answer(request, lambda phones: phones.rename(phone_id, body.name))

    @router.delete("/phones/{phone_id}")
    async def remove_phone(request: Request, phone_id: str):
        return await answer(request, lambda phones: phones.remove(phone_id))

    return router
