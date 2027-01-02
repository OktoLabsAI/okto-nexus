"""One call for the groups of the page Agents: make one, rename it, move agents, dissolve it."""

from __future__ import annotations

from functools import partial

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ....application.list_groups import put_in_group
from ....errors import OktoNexusError
from .routes import _map_error, _ok, _require_operator, _run


class GroupBody(BaseModel):
    agents: list[str] = Field(min_length=1, max_length=200)
    #: Without a default: somebody who forgets it must not dissolve a group.
    group: str | None


def build_router() -> APIRouter:
    router = APIRouter()

    @router.put("/agents/group")
    async def set_group(request: Request, body: GroupBody):
        """A name on the screen, like the color. So it needs no more than a change of one agent, also from another machine."""
        agents = request.app.state.deps.repos.agents
        try:
            _require_operator()
            name = await _run(request, partial(put_in_group, agents, agent_ids=body.agents, name=body.group))
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agents": list(dict.fromkeys(body.agents)), "group": name})

    return router
