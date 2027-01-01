"""The page "Phones" of the dashboard. A phone gets a terminal, so these routes have the rule of terminals: no agent
with its key, also not from this computer.

No route is for a phone: the gate of its port does not have them, and ``terminal_allowed`` says no to a phone.

``SIGNED_IN`` is not below ``/api/v1``. The browser comes there from the login page, so it is a call from another site.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import PlainTextResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field

from ....errors import ErrorCode, OktoNexusError
from .dashboard_access import terminal_allowed
from .local_request import loopback_address
from .operator_auth import same_origin_request
from .routes import _err, _map_error, _ok, _require_operator


SIGNED_IN = "/phones/signed-in"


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

    @router.post("/phones/sign-in")
    async def sign_in(request: Request):
        async def work(phones):
            here = loopback_address(request)
            if here is None:
                raise OktoNexusError(ErrorCode.CONFLICT, "Sign in on the computer that runs Nexus. Open Nexus there with "
                                     "http://127.0.0.1 and its port.", {})
            # Without an address, the list of the phones has the reason.
            return {"address": await phones.sign_in(here + SIGNED_IN)}
        return await answer(request, work)

    @router.post("/phones/sign-out")
    async def sign_out(request: Request):
        return await answer(request, lambda phones: phones.sign_out())

    @router.patch("/phones/{phone_id}")
    async def rename_phone(request: Request, phone_id: str, body: NameBody):
        return await answer(request, lambda phones: phones.rename(phone_id, body.name))

    @router.delete("/phones/{phone_id}")
    async def remove_phone(request: Request, phone_id: str):
        return await answer(request, lambda phones: phones.remove(phone_id))

    return router


def _without_query(record: logging.LogRecord) -> bool:
    """The address of ``SIGNED_IN`` has a one-time code. The web server writes it at ``info``, and once more at ``trace``."""
    def clean(value: Any) -> Any:
        if isinstance(value, str) and value.startswith(SIGNED_IN):
            return value.partition("?")[0]
        if isinstance(value, dict) and str(value.get("path", "")).startswith(SIGNED_IN):
            return {**value, "query_string": b""}
        return value

    if isinstance(record.args, tuple):
        record.args = tuple(map(clean, record.args))
    return True


def build_return_router() -> APIRouter:
    for name in ("uvicorn.access", "uvicorn.asgi"):
        logging.getLogger(name).addFilter(_without_query)
    router = APIRouter()

    @router.get(SIGNED_IN, include_in_schema=False)
    async def signed_in(request: Request):
        """Anybody can send the browser here with any text, so each call ends on the page Phones, without this text."""
        if loopback_address(request) is None:
            response = PlainTextResponse("Sign in on the computer that runs Nexus.", status_code=403)
        else:
            await request.app.state.phones.signed_in(dict(request.query_params))
            response = RedirectResponse("/#phones", status_code=303)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    return router
