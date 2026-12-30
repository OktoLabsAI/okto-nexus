"""The MCP address of the Administrator.

It is another server at another address, not a part of ``/mcp``. The middleware
lets only the key of the present turn pass, so no agent can list or call these
tools, whatever permissions it has.
"""

from __future__ import annotations

import json
from typing import Any

from ....errors import OktoNexusError
from .operations import OPERATIONS

ADDRESS = "/administration/mcp"


def create_administration_server(call, *, security) -> tuple[Any, Any]:
    """``(asgi app, session manager)``. ``call(name, arguments)`` is the service."""
    from mcp import types
    from mcp.server.lowlevel import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

    server = Server("okto-nexus-administration")

    @server.list_tools()
    async def list_tools():
        return [types.Tool(name=item.name, description=item.description, inputSchema=item.schema,
                           annotations=types.ToolAnnotations(readOnlyHint=item.reads)) for item in OPERATIONS.values()]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any]):
        # The library checked the arguments against the schema before.
        try:
            answer = await call(name, arguments)
        except OktoNexusError as error:
            return types.CallToolResult(isError=True, content=[types.TextContent(
                type="text", text=json.dumps({"code": error.code, "message": error.message, "details": error.details}, ensure_ascii=False, default=str))])
        return [types.TextContent(type="text", text=json.dumps(answer, ensure_ascii=False, default=str))]

    manager = StreamableHTTPSessionManager(app=server, json_response=True, stateless=True, security_settings=security)

    async def app(scope, receive, send):
        await manager.handle_request(scope, receive, send)

    return app, manager
