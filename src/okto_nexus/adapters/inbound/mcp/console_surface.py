"""What a persistent agent sees of this Server.

Nexus starts the harness of a persistent agent, delivers its messages and tells
it who it is. The tools and the instructions for clients that connect by
themselves (sessions, listeners, poll tokens) would only fill its context, so
its list leaves them out. This is not a permission: every tool stays callable,
and each call is authorized in the same way.
"""
from __future__ import annotations

from typing import Any

CONSOLE_TOOLS = frozenset({
    "agent_whoami", "agent_list", "agent_get", "capability_list",
    "message_create", "message_status",
    "inbox_count", "inbox_pull", "inbox_ack", "inbox_history",
    "handoff_create", "handoff_list_available", "handoff_claim", "handoff_complete",
    "handoff_verify", "handoff_reject", "handoff_cancel", "handoff_get",
    "artifact_put", "artifact_get",
    # Registered only when a person enables the shared memory.
    "memory_put", "memory_get", "memory_search",
})

CONSOLE_INSTRUCTIONS = """Okto Nexus connects you with the person and with the other agents. This connection is your identity: agent_whoami shows it, with your role and your permissions. You need no session, no listener and no other setup.

Use message_create to ask, to answer and to inform. Use handoff_create when another agent must do work with a recorded result. Use artifact_put to share a file. agent_list shows the agents that you can reach and, in you_can, what you can do with each one.

A role and a communication style in agent_whoami tell you how to work. What the person asks in this conversation comes first. A blocked call answers PERMISSION_DENIED: do not retry it, and tell the person which permission is missing. An error with retryable true is temporary: repeat the same call after a moment. Details are in the resources okto-nexus://reference/..."""


def tailor(server: Any, for_console) -> None:
    """Answer ``initialize`` and ``tools/list`` of a persistent agent with this
    smaller surface. ``for_console()`` tells who makes the current request."""
    from mcp import types

    protocol = server._mcp_server
    options, handler = protocol.create_initialization_options, protocol.request_handlers[types.ListToolsRequest]

    def create_initialization_options(*args, **kwargs):
        value = options(*args, **kwargs)
        return value.model_copy(update={"instructions": CONSOLE_INSTRUCTIONS}) if for_console() else value

    async def list_tools(request):
        # The library keeps the complete list for its own checks of each call.
        result = await handler(request)
        if not for_console():
            return result
        return types.ServerResult(types.ListToolsResult(
            tools=[tool for tool in result.root.tools if tool.name in CONSOLE_TOOLS]))

    protocol.create_initialization_options = create_initialization_options
    protocol.request_handlers[types.ListToolsRequest] = list_tools
