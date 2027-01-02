"""Which computers can open the dashboard.

With ``dashboard_local_only``, only the computer of Nexus gets the page and can use the
operator account. An agent has a key and no operator session, so nothing changes for it.
"""
from __future__ import annotations

import anyio.to_thread
from starlette.requests import HTTPConnection
from starlette.responses import HTMLResponse, JSONResponse

from .local_request import at_this_computer, from_this_computer, own_address
from .operator_auth import COOKIE

_PAGES = ("/assets/", "/logos/")
_SIGN_IN = "/api/v1/operator-auth/"
LOCAL_ONLY = "DASHBOARD_LOCAL_ONLY"
LOCAL_ONLY_REASON = "This Nexus opens only on its own computer."
_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Okto Nexus</title>
<style>:root{color-scheme:light dark}body{margin:0;min-height:100vh;display:grid;place-items:center;
font:16px/1.5 system-ui,sans-serif}main{max-width:34rem;padding:1.5rem}h1{font-size:1.25rem}
code{overflow-wrap:anywhere}</style></head><body><main><h1>This Nexus opens only on its own computer</h1>
<p>Are you at that computer? Open <code>%s</code>. If Nexus runs in a container or a virtual
machine there, start it with <code>--dashboard-local-only false</code>.</p>
<p>To open it from here, clear <strong>Open Nexus only on this computer</strong> there, in
<strong>Advanced &rarr; System settings</strong>. You can also use an SSH tunnel.</p></main></body></html>"""


def dashboard_allowed(connection: HTTPConnection) -> bool:
    return not connection.app.state.deps.config.dashboard_local_only or at_this_computer(connection)


def signed_in_operator(connection: HTTPConnection) -> str | None:
    """The person of this operator session, while the computer can use the dashboard.

    An open stream asks again, so it ends soon after somebody turns the setting on.
    """
    if not dashboard_allowed(connection):
        return None
    return connection.app.state.operator_auth.resolve(connection.cookies.get(COOKIE))


async def terminal_allowed(connection: HTTPConnection) -> bool:
    """For everything with the power of a shell: a direct request from this machine that uses a loopback
    name, or a signed-in operator over HTTPS when remote consoles are enabled."""
    if getattr(connection.app.state, "local_open", False) and from_this_computer(connection):
        return True
    return (connection.app.state.deps.config.console_remote_enabled
            and connection.url.scheme in ("https", "wss")
            and bool(await anyio.to_thread.run_sync(signed_in_operator, connection)))


def _for_a_person(connection: HTTPConnection) -> bool:
    path = connection.scope["path"]
    return path == "/" or path.startswith((*_PAGES, _SIGN_IN)) or COOKIE in connection.cookies


class DashboardAccessMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            connection = HTTPConnection(scope)
            if _for_a_person(connection) and not dashboard_allowed(connection):
                if scope["type"] == "websocket":
                    await send({"type": "websocket.close", "code": 4403, "reason": LOCAL_ONLY_REASON})
                    return
                if scope["path"] == "/":
                    response = HTMLResponse(_PAGE % own_address(connection), status_code=403)
                else:
                    response = JSONResponse({"ok": False, "error": {"code": LOCAL_ONLY, "message": LOCAL_ONLY_REASON}},
                                            status_code=403)
                response.headers["Cache-Control"] = "no-store"
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
