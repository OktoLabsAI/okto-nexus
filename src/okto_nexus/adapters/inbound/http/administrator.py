"""The chat between the person and the Administrator of Nexus.

It can change everything, so the access rule is the one of the terminals.
"""

from __future__ import annotations

import anyio
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from nexus_connector_core.console.harness import ONLY_NEXUS

from ....domain.administrator import MAX_ACTIONS, MAX_REQUEST
from ....errors import OktoNexusError
from .agent_console import _allowed, _authorize
from .routes import _map_error, _ok, _require_operator


class ChoiceBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    harness: str = Field(min_length=1, max_length=40)
    model: str | None = Field(default=None, max_length=128)


class RequestBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=1, max_length=MAX_REQUEST)


class DecisionBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action_ids: list[int] = Field(min_length=1, max_length=MAX_ACTIONS)
    allow: bool


def build_router() -> APIRouter:
    router = APIRouter()

    async def change(request: Request, work):
        try:
            await _authorize(request)
            await work(request.app.state.administrator)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({})

    @router.get("/administrator")
    async def read(request: Request):
        try:
            _require_operator()
            if not await _allowed(request):
                return _ok({"allowed": False, "harnesses": [], "administrator": None, "working": False, "messages": []})
            console = request.app.state.agent_console
            found = await anyio.to_thread.run_sync(request.app.state.administrator.describe)
            if not found["working"]:  # The page asks often while it works.
                console.look_up_versions()
            harnesses = await anyio.to_thread.run_sync(console.harnesses)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(found | {"allowed": True, "harnesses": [
            {name: item[name] for name in ("id", "label", "available")} | {"supported": item["id"] in ONLY_NEXUS} for item in harnesses]})

    @router.put("/administrator")
    async def choose(request: Request, body: ChoiceBody):
        return await change(request, lambda service: service.choose(**body.model_dump()))

    @router.post("/administrator/messages")
    async def send(request: Request, body: RequestBody):
        return await change(request, lambda service: service.send(body.text))

    @router.post("/administrator/stop")
    async def stop(request: Request):
        return await change(request, lambda service: service.stop())

    @router.post("/administrator/decisions")
    async def decide(request: Request, body: DecisionBody):
        return await change(request, lambda service: service.decide(body.action_ids, allow=body.allow))

    @router.post("/administrator/conversation")
    async def new_conversation(request: Request):
        return await change(request, lambda service: service.new_conversation())

    return router
