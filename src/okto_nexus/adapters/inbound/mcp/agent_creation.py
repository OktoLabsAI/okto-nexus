"""The tools of an agent that the person lets create other agents.

They are not among the discovered ``tools/``: only an agent with this option sees
them in its list, and only such an agent can call them. They have nothing to do with
the tools of the Administrator.
"""

from __future__ import annotations

from typing import Annotated, Any

from nexus_connector_core.console.harness import HARNESS_LABELS
from pydantic import Field

from okto_nexus.envelope import async_tool_envelope

NAMES = frozenset({"agent_options", "agent_create", "agent_update", "agent_group_set"})
MAX_GROUPED = 50
_HARNESS = f"One of {', '.join(HARNESS_LABELS)}, when agent_options shows it."
_GROUP = "The name of a group from agent_options, or a new one with up to 40 characters."
_FOLDER = "The full path of its project folder: one that agent_options shows, or a folder inside it."


def register(server: Any, deps: Any, *, auth: Any, console: Any, repository: Any) -> None:
    import anyio
    from mcp import types

    from okto_nexus.adapters.inbound.http.identity_ctx import get_authenticated_agent
    from okto_nexus.application.agent_creation import AgentCreation
    from okto_nexus.domain.execution_principal import current_execution_principal

    creation = AgentCreation(deps, auth=auth, console=console, repository=repository)

    def caller() -> str | None:
        """A managed session has a narrower identity than its agent, so it does not count."""
        agent = get_authenticated_agent()
        return agent.agent_id if agent is not None and current_execution_principal.get() is None else None

    @server.tool(name="agent_options")
    @async_tool_envelope
    async def agent_options(
        harness: Annotated[str | None, Field(description="Only this harness, with all its models.")] = None,
    ) -> dict[str, Any]:
        """Read what you can choose now for an agent that you create or change: computers, folders, installed harnesses, models and thinking levels. It also shows the agents that you created, and the groups in which the person sees the agents that you know."""
        return await creation.options(caller(), harness=harness)

    @server.tool(name="agent_create")
    @async_tool_envelope
    async def agent_create(
        name: Annotated[str, Field(description="The name that everybody sees.", min_length=1, max_length=100)],
        instructions: Annotated[str, Field(description="What the agent is for, how it works and when its work is finished.", min_length=1)],
        harness: Annotated[str | None, Field(description=_HARNESS + " Without it: your own harness.")] = None,
        model: Annotated[str | None, Field(description="The id of a model from agent_options. Without it: yours, or the default of another harness.")] = None,
        thinking: Annotated[str | None, Field(description="A thinking level of that model from agent_options.")] = None,
        project_root: Annotated[str | None, Field(description=_FOLDER + " Without it: your own folder.")] = None,
        computer_id: Annotated[str | None, Field(description="From agent_options. Without it: your own computer.")] = None,
        group: Annotated[str | None, Field(description=_GROUP + " Without it: your own group. An empty text: no group.")] = None,
    ) -> dict[str, Any]:
        """Create another agent with the same access as you. Read agent_options first. The agent stays until the person deletes it, and it answers messages at once."""
        made = await creation.create(caller(), name=name, instructions=instructions, harness=harness, model=model, thinking=thinking,
                                     project_root=project_root, computer_id=computer_id, group=group)
        return made | {"next_step": "Write to it with message_create. It does not know your conversation."}

    @server.tool(name="agent_update")
    @async_tool_envelope
    async def agent_update(
        agent_id: Annotated[str, Field(description="An agent from you_created in agent_options.")],
        name: Annotated[str | None, Field(description="The name that everybody sees.", min_length=1, max_length=100)] = None,
        instructions: Annotated[str | None, Field(description="All its instructions, not only the new part.", min_length=1)] = None,
        harness: Annotated[str | None, Field(description=_HARNESS + " Another harness starts a new conversation and ends the open terminal.")] = None,
        model: Annotated[str | None, Field(description="The id of a model from agent_options. An empty text: the default.")] = None,
        thinking: Annotated[str | None, Field(description="A thinking level of that model. An empty text: the default.")] = None,
        project_root: Annotated[str | None, Field(description=_FOLDER)] = None,
        computer_id: Annotated[str | None, Field(description="From agent_options, together with project_root.")] = None,
        history: Annotated[str | None, Field(description="Only with another harness: what it reads of the messages of this agent before its "
                                             "first answer. none: nothing, so it knows only its instructions. short, medium, long: the last "
                                             "20, 100 or 500 messages. Without it: none.")] = None,
        group: Annotated[str | None, Field(description=_GROUP + " An empty text: no group.")] = None,
    ) -> dict[str, Any]:
        """Change an agent that you created. Send only what changes. You cannot change other agents or the access of an agent."""
        changes = {"name": name, "instructions": instructions, "harness": harness, "model": model, "thinking": thinking,
                   "project_root": project_root, "computer_id": computer_id}
        saved = await creation.change(caller(), agent_id, history=history, group=group, **changes)
        return saved | ({"next_step": "It works in this way from its next start. An open terminal of the same harness keeps the earlier definition until then."}
                        if any(value is not None for value in changes.values()) else {})

    @server.tool(name="agent_group_set")
    @async_tool_envelope
    async def agent_group_set(
        agent_ids: Annotated[list[str], Field(description="You, agents that you created, and agents that agent_list shows.",
                                              min_length=1, max_length=MAX_GROUPED)],
        group: Annotated[str | None, Field(description=_GROUP + " An empty text: no group.")],
    ) -> dict[str, Any]:
        """Put agents in one group of the lists that the person sees, all of them or none. With a new name they become a new group. Send all agents of a group with another name to rename it, or with an empty text to dissolve it. A group is only a name: it changes nothing else."""
        return await anyio.to_thread.run_sync(creation.put, caller(), agent_ids, group)

    handlers = server._mcp_server.request_handlers
    earlier = handlers[types.ListToolsRequest]

    async def list_tools(request):
        listed = [tool for tool in (await earlier(request)).root.tools if tool.name not in NAMES]
        if await anyio.to_thread.run_sync(creation.allowed, caller()):
            listed += [tool for tool in await server.list_tools() if tool.name in NAMES]
        return types.ServerResult(types.ListToolsResult(tools=listed))

    handlers[types.ListToolsRequest] = list_tools
