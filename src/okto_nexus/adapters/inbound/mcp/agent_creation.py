"""The one tool of an agent that the person lets create other agents.

It is not among the discovered ``tools/``: only an agent with this option sees it
in its list, and only such an agent can call it. It has nothing to do with the
tools of the Administrator.
"""

from __future__ import annotations

from typing import Annotated, Any

from nexus_connector_core.console.harness import HARNESS_LABELS
from pydantic import Field

from okto_nexus.envelope import tool_envelope
from okto_nexus.errors import ErrorCode, OktoNexusError

NAME = "agent_create"


def register(server: Any, deps: Any, *, auth: Any, console: Any, repository: Any) -> None:
    import anyio
    from mcp import types

    from okto_nexus.adapters.inbound.http.identity_ctx import get_authenticated_agent
    from okto_nexus.application.agent_creation import create_by_agent
    from okto_nexus.domain.execution_principal import current_execution_principal

    def caller() -> str | None:
        """A managed session has a narrower identity than its agent, so it does not count."""
        agent = get_authenticated_agent()
        return agent.agent_id if agent is not None and current_execution_principal.get() is None else None

    @server.tool(name=NAME)
    @tool_envelope
    def agent_create(
        name: Annotated[str, Field(description="The name that everybody sees.", min_length=1, max_length=100)],
        instructions: Annotated[str, Field(description="What the agent is for, how it works and when its work is finished.", min_length=1)],
        harness: Annotated[str | None, Field(description=f"One of {', '.join(HARNESS_LABELS)}. Without it: your own harness.")] = None,
        model: Annotated[str | None, Field(description="A model of that harness. Without it: yours, or the default of another harness.")] = None,
        thinking: Annotated[str | None, Field(description="A thinking level of that harness.")] = None,
    ) -> dict[str, Any]:
        """Create another agent that works in your project folder with the same access as you. It stays until the person deletes it, and it answers messages at once."""
        creator = caller()
        if creator is None:
            raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "The person did not let this agent create other agents.", {})
        with deps.connection_factory.unit_of_work() as uow:
            agent_id = create_by_agent(deps, uow, auth, console, repository, creator_id=creator, name=name, instructions=instructions,
                                       harness=harness, model=model, thinking=thinking)
        return {"agent_id": agent_id, "next_step": "Write to it with message_create. It does not know your conversation."}

    def allowed() -> bool:
        creator = caller()
        if creator is None:
            return False
        with deps.connection_factory.unit_of_work(write=False) as uow:
            profile = repository.profile(uow, creator)
        return profile is not None and profile.creates_agents

    handlers = server._mcp_server.request_handlers
    earlier = handlers[types.ListToolsRequest]

    async def list_tools(request):
        listed = [tool for tool in (await earlier(request)).root.tools if tool.name != NAME]
        if await anyio.to_thread.run_sync(allowed):
            listed += [tool for tool in await server.list_tools() if tool.name == NAME]
        return types.ServerResult(types.ListToolsResult(tools=listed))

    handlers[types.ListToolsRequest] = list_tools
