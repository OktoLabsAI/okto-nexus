"""FastAPI application factory for `okto-nexus serve` (spec S1, C3/C4).

One process, three surfaces (decision D1):

* ``/mcp``      - 43 MCP tools by default (46 with memory) over
  streamable-http (same ``register``
  functions as stdio: parity by construction), gated by per-agent API keys.
* ``/api/v1``   - REST: observability read-model + agent/key management.
* ``/``         - the dashboard SPA (static; spec S2) + health/info.

Authentication (decision D5): every non-public route requires an API key
resolved to an ACTIVE agent. Extraction order matches the Pulse middleware:
query ``api_key`` -> header ``x-api-key`` -> ``Authorization: Bearer``. A
failed resolve is a uniform 401 with no side effects (AC2); a successful one
binds the agent into :mod:`identity_ctx` for the request.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import anyio.to_thread
from fastapi import FastAPI, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ....application.auth import AgentKeyAuthService
from ....application.health import HealthService
from ....application.observability import ObservabilityService
from ....application.search import MessageSearchService
from ....application.settings import SettingsService, detect_pinned_fields
from ....application.telemetry.schema import EVENT_HTTP, EVENT_LIFECYCLE
from ....application.workspace_analytics import WorkspaceAnalyticsService
from ....application.workspace_overview import WorkspaceListService
from ....domain.approvals import OPERATOR_AGENT_ID
from ....domain.keys import CONSOLE_KEY_PREFIX
from ....domain.observation_tokens import (
    OBSERVATION_TOKEN_PREFIX,
    is_well_formed_observation_token,
)
from ....domain.poll_tokens import POLL_TOKEN_PREFIX, is_well_formed_poll_token
from ....errors import ErrorCode, OktoNexusError
from ...outbound.embedding import resolve_embedding_provider
from ...outbound.execution.core_inventory import MANAGEMENT_REVISION
from ...outbound.sqlite.embeddings_repo import SqliteMessageVectorStore
from ...outbound.sqlite.observability_repo import SqliteObservabilityQueries
from ...outbound.tokenizer import resolve_tokenizer
from okto_nexus.bootstrap.dependencies import Deps
from okto_nexus.bootstrap.runtime_host import EmbeddedRuntimeHost
from ..mcp.registration import (
    SERVER_INSTRUCTIONS,
    _load_fastmcp,
    register_meta_tools,
    register_resources,
    register_tools,
)
from . import routes, stream
from .identity_ctx import console_credential, current_agent
from .local_request import by_phone, from_this_computer, host_name, is_loopback, own_address, through_proxy
from .lock import HEARTBEAT_INTERVAL_SECONDS, ServeLock
from .mcp_contacts import McpContacts, client_name, local_mcp_url

#: Paths reachable WITHOUT an API key. Everything else is key-gated.
#: The SPA shell and its bundles are public by design - they contain no
#: data; every byte of data still rides the key-gated /api/v1 surface.
PUBLIC_PATHS = frozenset(
    {"/", "/healthz", "/api/v1/info", "/api/v1/license",
     "/v1/connections/protocol", "/v1/reach", "/favicon.ico",
     "/api/v1/operator-auth/status", "/api/v1/operator-auth/login",
     "/api/v1/operator-auth/logout", "/api/v1/operator-auth/account",
     "/phones/signed-in"}  # It has its own rules.
)
PUBLIC_PREFIXES = ("/assets/", "/logos/")

# EPT data-plane endpoints. A well-formed ``nxsept_`` bearer skips permanent
# API-key auth here and is validated inside the route against the poll-token
# table. Everywhere else EPTs fail as ordinary unknown credentials.
EPT_DATA_PATHS = frozenset(
    {
        "/api/v1/events",
        "/api/v1/events/cursor",
        "/api/v1/inbox/count",
        "/api/v1/inbox/peek",
    }
)


def ok(data: Any) -> JSONResponse:
    return JSONResponse({"ok": True, "data": data})


def err(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        {"ok": False, "error": {"code": code, "message": message}}, status_code=status
    )


def v1_err(status: int, code: str, message: str, *,
           stage: str = "authentication") -> JSONResponse:
    """R4 direct error representation; no legacy ok/data envelope."""
    return JSONResponse(
        {"error": {"code": code, "stage": stage, "message": message,
                   "possible_effect": False, "retry_safe": False,
                   "operation_id": None, "action": ""}},
        status_code=status,
    )


def extract_api_key(request: Request) -> str | None:
    """Pulse-order credential extraction: query -> x-api-key -> Bearer."""
    key = request.query_params.get("api_key")
    if key:
        return key
    key = request.headers.get("x-api-key")
    if key:
        return key
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def extract_bearer(request: Request) -> str | None:
    authorization = request.headers.get("authorization", "")
    if authorization.lower().startswith("bearer "):
        return authorization[7:].strip() or None
    return None


def _loopback_trust_ok(request: Request) -> bool:
    """CSRF / DNS-rebinding guard for the keyless same-machine trust path.

    The loopback convenience must not become a browser-driven operator hijack:
    a cross-site page (``fetch`` to 127.0.0.1) or a DNS-rebound domain would
    otherwise inherit keyless-operator authority. Non-browser callers (curl,
    agents, the test client) send neither ``Origin`` nor ``Sec-Fetch-Site`` and
    pass this guard. ``from_this_computer`` has already refused a proxy.

    * ``Origin``, when present, must be a loopback origin - browsers tag every
      state-changing request with it, so this alone blocks cross-site CSRF and
      any *mutating* DNS-rebinding attack.
    * When ``Sec-Fetch-Site`` is present (Fetch-Metadata: a browser made the
      request), the ``Host`` authority must be a loopback name too - this
      closes *read-only* DNS-rebinding, where the browser omits ``Origin`` on a
      same-origin GET yet still sends the attacker's domain as ``Host``. The
      header is browser-controlled and cannot be stripped by an attacker page.

    Residual (accepted): a browser predating Fetch-Metadata (Safari < 16.4,
    2023) omits ``Sec-Fetch-Site``, so a same-origin GET under active
    DNS-rebinding there still reads through. *Mutating* attacks stay blocked on
    every browser by the ``Origin`` check, and the whole path assumes a
    same-machine actor who already owns ``nexus.db`` - so this is a low-severity
    read-only gap, not a privilege boundary.
    """
    origin = request.headers.get("origin")
    if origin and not is_loopback(host_name(origin)):
        return False
    if request.headers.get("sec-fetch-site") is not None:
        if not is_loopback(host_name(request.headers.get("host", ""))):
            return False
    return True


class ApiKeyAuthMiddleware(BaseHTTPMiddleware):
    """Resolve the inbound key to an agent or fail uniformly with 401.

    Runs for EVERY route - including the mounted MCP sub-app - except the
    public allowlist. The resolved agent is parked in ``identity_ctx`` so
    handlers and tools can read the caller identity. Passive transport/discovery
    and explicitly passive canonical reads authenticate freshly without the
    ordinary activity stamp (``last_seen_at`` touch).

    Operator convenience (same-machine trust, the stdio rationale): when the
    serve is bound to loopback (``app.state.local_open``) AND the request
    comes directly from this computer (``from_this_computer``, never through a
    proxy), the REST/dashboard surfaces open WITHOUT a key - whoever sits on
    this machine already owns nexus.db on disk. The ``/mcp`` surface is exempt
    from this rule: an MCP connection IS an agent identity (D5), so it requires
    a key on every transport, always. The same-machine opening is still fenced
    off from BROWSERS by ``_loopback_trust_ok`` - a cross-origin or DNS-rebound
    page cannot ride it.
    """

    @staticmethod
    async def _passive_authentication(request: Request, *, path: str, is_mcp: bool) -> bool:
        """Classify exact read contracts, never a caller-controlled bypass header."""
        if request.method == 'GET' and path == '/v1/connections/participant':
            return True
        if request.method == 'GET' and re.fullmatch(
            r'(?:/v1|/api/v1/runtime-management)/runtime/sessions/[^/]+/conversation', path
        ):
            return True
        if request.method == 'POST' and path in {
                prefix + '/connections/remote-setup:' + action
                for prefix in ('/v1', '/api/v1/runtime-management')
                for action in ('review', 'bootstrap', 'recover', 'materialization')}:
            # Current operator authority is revalidated inside the setup UoW.
            return True
        if path == '/api/v1/observations' or path.startswith('/api/v1/observations/'):
            # Management commands revalidate the current canonical principal
            # in their own transaction; authentication itself records no activity.
            return True
        if not is_mcp:
            return False
        if request.method in ('GET', 'DELETE'):
            return True
        if request.method != 'POST':
            return False
        try:
            rpc = await request.json()
        except (ValueError, UnicodeError):
            return False
        if type(rpc) is not dict or rpc.get('jsonrpc') != '2.0':
            return False
        method = rpc.get('method')
        if type(method) is not str:
            return False
        if method in {
                'initialize', 'notifications/initialized', 'tools/list', 'resources/list',
                'resources/read', 'resources/templates/list', 'ping'}:
            return True
        params = rpc.get('params')
        if method != 'tools/call' or type(params) is not dict:
            return False
        name = params.get('name')
        if name in ('nexus_info', 'coordination_request_get'):
            return True
        arguments = params.get('arguments')
        if name == 'message_status':
            return type(arguments) is dict and arguments.get('include_replies') is True
        return (name in ('event_get', 'event_cursor', 'event_wait', 'handoff_get')
                and type(arguments) is dict and arguments.get('passive') is True)

    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path.rstrip("/") or "/"
        is_v1 = path == "/v1" or path.startswith("/v1/")
        observation_credentials = [
            *request.query_params.getlist('api_key'),
            *request.headers.getlist('x-api-key'),
            *(value[7:].strip() for value in request.headers.getlist('authorization')
              if value.lower().startswith('bearer ')),
        ]
        if request.method == 'POST' and request.url.path == '/v1/observations/activity':
            if (len(request.headers.getlist('authorization')) != 1 or
                    not is_well_formed_observation_token(extract_bearer(request)) or
                    'api_key' in request.query_params or 'x-api-key' in request.headers):
                return v1_err(401, 'AUTH_FAILED',
                    'Use only an observation publish-token bearer on this endpoint.')
            # Shape only: the route authenticates the stored digest, current
            # source/instance generations and permissions atomically with admission.
            # Never resolve a canonical agent or inherit local/operator authority.
            return await call_next(request)
        if any(value.startswith(OBSERVATION_TOKEN_PREFIX) for value in observation_credentials):
            return (v1_err if is_v1 else err)(401, 'AUTH_FAILED',
                'Observation tokens are accepted only on their publish endpoint.')
        if is_v1 and (request.query_params.get("api_key") or
                      request.headers.get("x-api-key")):
            return v1_err(401, "AUTH_FAILED", "Use only the Authorization bearer header on /v1.")
        if (
            path in PUBLIC_PATHS
            or request.url.path.startswith(PUBLIC_PREFIXES)
            or request.method == "OPTIONS"
        ):
            return await call_next(request)

        if request.method == "POST" and path == "/v1/runtime/native-actions":
            # This route authenticates only its own session audience, including
            # on loopback. It never inherits canonical-key/operator authority.
            return await call_next(request)
        if ((request.method == "PUT" and re.fullmatch(
                 r"/v1/runtime/executors/[^/]{1,160}/inventory", path)) or
                 (request.method == "POST" and re.fullmatch(
                  r"/v1/runtime/executors/[^/]{1,160}/inventory:claim-refresh", path)) or
                 (request.method == "POST" and re.fullmatch(
                  r"/v1/runtime/operations/[^/]{1,160}/receipts", path)) or
                  (request.method == "POST" and re.fullmatch(
                  r"/v1/runtime/executors/[^/]{1,160}/realizations", path)
                  and (extract_bearer(request) or "").startswith("nxt4_"))):
            # This route has its own ticket audience and scope check. A
            # canonical agent key does not substitute for that ticket.
            return await call_next(request)
        if (request.method == "GET" and re.fullmatch(
                r"/v1/runtime/operations/[^/]{1,160}", path) and
                (extract_bearer(request) or "").startswith("nxt4_") and
                not request.query_params.get("api_key") and
                not request.headers.get("x-api-key")):
            # A history ticket is accepted only by this operation reader.
            # Every scope and canonical ownership check stays in the route.
            return await call_next(request)
        from ..administration.server import ADDRESS as ADMINISTRATION
        if path == ADMINISTRATION or path.startswith(ADMINISTRATION + "/"):
            # Only the harness that does the present turn of the Administrator, on this
            # machine. No agent key, no operator and no same-machine trust opens it.
            keys = getattr(request.app.state, "administrator_keys", None)
            # A program here that calls the address of this machine has that same address.
            here = (request.scope.get("server") or (None,))[0]
            if (keys is None or request.client is None or
                    not (is_loopback(request.client.host) or request.client.host == here) or
                    request.query_params or request.headers.get("authorization") or
                    len(request.headers.getlist("x-api-key")) != 1 or not keys.valid(request.headers["x-api-key"])):
                return err(401, "AUTH_FAILED", "Only the Administrator of Nexus can use this address.")
            return await call_next(request)
        is_mcp = path == "/mcp" or path.startswith("/mcp/")
        bearer = extract_bearer(request)
        supplied = extract_api_key(request)
        if (bearer or '').startswith('nxc4_') or (supplied or '').startswith('nxc4_'):
            if (not is_mcp or not bearer or supplied != bearer or
                    request.query_params.get('api_key') or request.headers.get('x-api-key')):
                return (v1_err if is_v1 else err)(401, 'AUTH_FAILED',
                    'Use the session capability bearer only on its supported audience endpoint.')
            from ....application.execution_capabilities import ExecutionCapabilityService
            from ....bootstrap.execution_authority import build_execution_access
            from ....domain.execution_principal import current_execution_principal
            deps = request.app.state.deps
            service = ExecutionCapabilityService(factory=deps.connection_factory,
                                                 access=build_execution_access(deps))
            opening_handshake = False
            if request.method == 'POST':
                try:
                    rpc = await request.json()
                    opening_handshake = (type(rpc) is dict and rpc.get('jsonrpc') == '2.0' and
                        rpc.get('method') in ('initialize', 'notifications/initialized', 'tools/list', 'ping'))
                except (ValueError, UnicodeError):
                    pass

            def resolve_capability():
                principal = service.authenticate_transport(token=bearer, audience='nexus-mcp-session',
                                                           opening_handshake=opening_handshake)
                with deps.connection_factory.unit_of_work(write=False) as uow:
                    agent = deps.repos.agents.get(uow, principal.scope['agent_id'])
                if agent is None:
                    raise OktoNexusError(ErrorCode.PERMISSION_DENIED,
                                         'The session identity is unavailable.', {})
                # Never let a legacy context builder turn this derived identity
                # into canonical-key authority using a database key hash.
                return principal, replace(agent, api_key_hash=None)

            try:
                principal, agent = await anyio.to_thread.run_sync(resolve_capability)
            except OktoNexusError:
                return err(401, 'AUTH_FAILED', 'The session capability is invalid or inactive.')
            principal_token = current_execution_principal.set(principal)
            agent_token = current_agent.set(agent)
            try:
                return await call_next(request)
            finally:
                current_agent.reset(agent_token)
                current_execution_principal.reset(principal_token)
        bearer_is_poll_token = bool(bearer and bearer.startswith(POLL_TOKEN_PREFIX))
        bearer_is_allowed_poll = (
            request.method == "GET"
            and path in EPT_DATA_PATHS
            and bearer
            and is_well_formed_poll_token(bearer)
            and not request.query_params.get("api_key")
            and not request.headers.get("x-api-key")
        )
        if bearer_is_poll_token and not bearer_is_allowed_poll:
            return err(
                401,
                "AUTH_FAILED",
                "Ephemeral poll tokens are read-only and are accepted only on "
                "the monitor data-plane endpoints.",
            )

        from .operator_auth import COOKIE, same_origin_request
        human = None
        if path.startswith('/api/v1/') and not supplied:
            human = await anyio.to_thread.run_sync(
                request.app.state.operator_auth.resolve, request.cookies.get(COOKIE))
            if human and not same_origin_request(request):
                return err(403, 'CROSS_ORIGIN_BLOCKED', 'Use the Nexus dashboard for operator requests.')
        if request.headers.get('x-nexus-operator-session-required') == '1' and not human:
            return err(401, 'AUTH_FAILED', 'An active human operator session is required.')
        phone = by_phone(request)
        if (
            not is_mcp
            and not is_v1
            and not extract_api_key(request)
            and (human or phone or (getattr(request.app.state, "local_open", False)
            and request.client is not None
            and is_loopback(request.client.host)
            and not through_proxy(request)))
        ):
            # Same-machine trust, but never for a request that names another host,
            # nor for a cross-origin / DNS-rebound BROWSER request that merely
            # rides the loopback socket (CSRF).
            if not human and not phone and not (from_this_computer(request, by_name=True) and _loopback_trust_ok(request)):
                return err(
                    403,
                    "CROSS_ORIGIN_BLOCKED",
                    "Refused a request from another page or for another host name. On this computer, use "
                    f"{own_address(request)}. A program can also "
                    "authenticate with an api_key.",
                )
            from .identity_ctx import administrator_call, trusted_local_operator, current_operator
            local_token = trusted_local_operator.set(True)
            human_token = current_operator.set(human)
            request.state.operator_session = bool(human)
            dashboard_token = None
            try:
                if path.startswith('/api/v1/runtime-management/'):
                    # Dashboard management uses the existing loopback operator
                    # authority. Public /v1 and MCP still require their bearers.
                    deps = request.app.state.deps
                    def local_actor():
                        with deps.connection_factory.unit_of_work(write=False) as uow:
                            return deps.repos.agents.get(uow, 'operator')
                    actor = await anyio.to_thread.run_sync(local_actor)
                    if actor is None or not actor.is_active:
                        return v1_err(403, 'PERMISSION_DENIED', 'The local operator is unavailable.')
                    dashboard_token = current_agent.set(actor)
                response = await call_next(request)
                if request.method not in ('GET', 'HEAD', 'OPTIONS'):
                    await anyio.to_thread.run_sync(request.app.state.operator_auth.audit,
                        'administrator' if administrator_call.get() else human or (f'phone {phone}' if phone else 'local'),
                        request.method, path, response.status_code)
                return response
            finally:
                if dashboard_token is not None:
                    current_agent.reset(dashboard_token)
                trusted_local_operator.reset(local_token)
                current_operator.reset(human_token)

        if bearer_is_allowed_poll:
            return await call_next(request)

        auth: AgentKeyAuthService = request.app.state.auth
        deps: Deps = request.app.state.deps
        api_key = extract_bearer(request) if is_v1 else extract_api_key(request)
        passive = await self._passive_authentication(request, path=path, is_mcp=is_mcp)

        console_key = request.headers.get("x-api-key", "") if is_mcp else ""

        def _resolve():
            with deps.connection_factory.unit_of_work(write=not passive) as uow:
                if console_key.startswith(CONSOLE_KEY_PREFIX):
                    # One running harness acts as its agent on /mcp only. Without
                    # the key hash it cannot gain administration authority. The
                    # coordination tools read the hash from console_credential.
                    agent_id = request.app.state.console_keys.resolve(console_key)
                    found = deps.repos.agents.get(uow, agent_id) if agent_id else None
                    if found is None or not found.is_active:
                        return None, None
                    if not passive:
                        deps.repos.agents.touch(uow, agent_id=agent_id)
                    return replace(found, api_key_hash=None), found.api_key_hash
                return (auth.resolve_readonly(uow, api_key) if passive else auth.resolve(uow, api_key)), None

        try:
            agent, console_binding = await anyio.to_thread.run_sync(_resolve)
        except OktoNexusError as exc:
            if is_v1:
                return v1_err(503, exc.code, exc.message)
            return err(503, exc.code, exc.message)
        if agent is None:
            if is_v1:
                return v1_err(401, "AUTH_FAILED", "Authentication failed: unknown or inactive bearer.")
            if not api_key and request.client and is_loopback(request.client.host) and through_proxy(request):
                return err(401, "AUTH_FAILED", "This call came through a proxy or with HTTP/1.0, so Nexus does not take "
                                               "it for a call from its own computer. Use HTTP/1.1 or an api_key.")
            return err(401, "AUTH_FAILED", "Authentication failed: unknown or inactive api_key")

        if is_mcp:
            from ....application.connection_policy import method_enabled
            with deps.connection_factory.unit_of_work(write=False) as uow:
                if not method_enabled(uow, agent.agent_id, "mcp"):
                    return err(403, "PERMISSION_DENIED", "MCP is disabled for this agent.")
            rpc = None
            if request.method == "POST":
                try:
                    rpc = await request.json()
                except (ValueError, UnicodeError):
                    pass
            request.app.state.mcp_contacts.record(agent.agent_id, deps.clock.now_iso(), client_name(rpc))
        token = current_agent.set(agent)
        console_token = console_credential.set(console_binding)
        try:
            return await call_next(request)
        finally:
            console_credential.reset(console_token)
            current_agent.reset(token)


class V1RevisionMiddleware(BaseHTTPMiddleware):
    """Advertise the exact management contract on every /v1 response."""

    async def dispatch(self, request: Request, call_next) -> Response:
        response = await call_next(request)
        if request.url.path == "/v1" or request.url.path.startswith("/v1/"):
            response.headers["X-Nexus-Connections-Revision"] = MANAGEMENT_REVISION
        return response


class TelemetryMiddleware(BaseHTTPMiddleware):
    """Record bounded HTTP/MCP request metadata when telemetry is enabled."""

    async def dispatch(self, request: Request, call_next) -> Response:
        telemetry = getattr(getattr(request.app.state, "deps", None), "telemetry", None)
        if telemetry is None:
            return await call_next(request)
        path = request.url.path
        if not (path.startswith("/api/v1") or path.startswith("/mcp")):
            return await call_next(request)
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:
            telemetry.record_event(
                EVENT_HTTP,
                {
                    "method": request.method,
                    "route_template": _route_template(request),
                    "status_code": 500,
                    "error_class": type(exc).__name__,
                    "duration_ms": int((time.perf_counter() - started) * 1000),
                },
            )
            raise
        telemetry.record_event(
            EVENT_HTTP,
            {
                "method": request.method,
                "route_template": _route_template(request),
                "status_code": response.status_code,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            },
        )
        return response


def _route_template(request: Request) -> str:
    if request.url.path.startswith("/mcp"):
        return "/mcp"
    route = request.scope.get("route")
    template = getattr(route, "path", None)
    if isinstance(template, str) and template:
        return template
    return request.url.path


def create_http_mcp_server(deps: Deps, *, host: str = "127.0.0.1", port: int | None = None) -> Any:
    """A FastMCP instance serving the SAME tool AND resource surface over
    streamable-http.

    Parity by construction: the exact ``register_tools`` /
    ``register_meta_tools`` / ``register_resources`` used by the stdio server run
    against this instance - there is no second table to drift (rule br_167701f9;
    verified by the parity test). ``register_resources`` is essential here: an
    agent connects over THIS HTTP transport, and the inline instructions point it
    at ``okto-nexus://reference/*`` docs (monitoring, preflight, target-grammar,
    tool-docs/*) that must therefore resolve on a ``resources/read``.
    """
    FastMCP = _load_fastmcp()  # lazy: SDK only needed at serve time
    from .mcp_security import mcp_transport_security
    server = FastMCP(
        "okto-nexus",
        instructions=SERVER_INSTRUCTIONS,
        streamable_http_path="/",
        stateless_http=True,
        transport_security=mcp_transport_security(host, port),
    )
    register_tools(server, deps)
    register_meta_tools(server, deps)
    register_resources(server)
    # A persistent agent is already set up by Nexus, so it reads much less.
    from ..mcp.console_surface import tailor
    tailor(server, lambda: console_credential.get() is not None)
    return server


def ensure_operator_key(
    deps: Deps, auth: AgentKeyAuthService
) -> tuple[str, str] | None:
    """Cold-start bootstrap: guarantee at least one key exists.

    When NO agent holds a key yet (fresh install or a V1 store before
    `admin issue-keys`), register the ``operator`` agent and issue its key,
    returning ``(agent_id, plaintext)`` for the CLI to print ONCE. Returns
    ``None`` when any key already exists - never reissues silently (BR7).
    """
    with deps.connection_factory.unit_of_work() as uow:
        agents = deps.repos.agents
        if any(a.api_key_hash for a in agents.list(uow)):
            return None
        agents.upsert(uow, agent_id=OPERATOR_AGENT_ID, role="operator")
        plaintext = auth.issue_key(uow, agent_id=OPERATOR_AGENT_ID)
        return OPERATOR_AGENT_ID, plaintext


def build_app(deps: Deps, *, lock: ServeLock | None = None, runtime_owner_api_url: str | None = None, bind_host: str = "127.0.0.1", bind_port: int | None = None, release_lock: bool = True) -> FastAPI:
    """Assemble the serve application (REST + SSE + MCP mount + static)."""
    deps.runtime_owner_api_url = runtime_owner_api_url
    auth = AgentKeyAuthService(deps.repos.agents, deps.clock)
    observability = ObservabilityService(
        SqliteObservabilityQueries(), deps.clock, deps.config
    )
    # Runtime settings FIRST: stored (dashboard-managed) overrides must land on
    # deps.config BEFORE anything reads it - critically embedding_mode, which
    # bootstrap resolved from the un-overridden config. Without this ordering a
    # dashboard-set embedding_mode stayed inert across restarts (the capability
    # was resolved before its override was applied).
    policy_owner_generation = lock.generation if lock is not None else None
    def owns_effective_policy():
        return bool(lock is not None and lock.owned and policy_owner_generation
            and lock.generation == policy_owner_generation
            and lock.home_dir == deps.config.home_dir.resolve()
            and lock.db_path == deps.config.db_path.resolve())
    settings_service = SettingsService(
        deps.config, deps.clock, detect_pinned_fields(deps.config),
        effective_policy_owner=owns_effective_policy if lock is not None else None,
    )
    with deps.connection_factory.unit_of_work() as uow:
        settings_service.apply_overrides(uow)
    # Binding approval and Finish validate the same effective policy/pins.
    from ....application.execution_binding_approvals import BINDING_APPROVAL_ACTION, ExecutionBindingApprovals
    from ....bootstrap.execution_authority import build_execution_access
    binding_decisions = ExecutionBindingApprovals(access=build_execution_access(deps), settings=settings_service)
    deps.approvals.register_transactional_decision(
        BINDING_APPROVAL_ACTION, binding_decisions.decide, detail=binding_decisions.detail)
    # Re-resolve the embedding capability from the NOW-effective mode so a
    # stored embedding_mode (off/stub/local) actually takes effect. Cheap: the
    # real model is lazy-loaded (serve warms it separately). Skip when the
    # bootstrap-resolved mode already matches (keeps any test-injected value).
    if deps.embedding is None or deps.embedding.mode != deps.config.embedding_mode:
        deps.embedding = resolve_embedding_provider(deps.config.embedding_mode)
    embedding = deps.embedding
    # Semantic search (Frente 3): the resolved embedding capability gates both
    # the query provider and whether search answers at all. The vector store is
    # always present (built in bootstrap; constructed here defensively).
    if deps.repos.message_vectors is None:
        deps.repos.message_vectors = SqliteMessageVectorStore(deps.clock)
    search_service = MessageSearchService(
        connection_factory=deps.connection_factory,
        provider=embedding.provider,
        vectors=deps.repos.message_vectors,
        messages=deps.repos.messages,
        search_enabled=bool(embedding.search_enabled),
    )
    # Workspace overview + message analytics (serve-only). The tokenizer is the
    # real tiktoken o200k_base on a full serve build (resolve_tokenizer probes
    # it lazily; the encoding loads from the vendored blob on first count) and
    # the dependency-free heuristic only if tiktoken is somehow absent.
    observability_queries = SqliteObservabilityQueries()
    workspace_analytics = WorkspaceAnalyticsService(
        connection_factory=deps.connection_factory,
        queries=observability_queries,
        tokenizer=resolve_tokenizer().tokenizer,
        clock=deps.clock,
    )
    workspace_list = WorkspaceListService(
        connection_factory=deps.connection_factory,
        queries=observability_queries,
        workspaces=deps.repos.workspaces,
        observability=observability,
        clock=deps.clock,
        config=deps.config,
    )
    # Coordination health (I7): the SAME service class the MCP tool builds,
    # with the same collaborators - tool/REST payload parity by construction.
    workspace_health = HealthService(
        connection_factory=deps.connection_factory,
        queries=observability_queries,
        workspaces=deps.repos.workspaces,
        agents=deps.repos.agents,
        observability=observability,
        clock=deps.clock,
        config=deps.config,
    )

    mcp_server = create_http_mcp_server(deps, host=bind_host, port=bind_port)
    mcp_app = mcp_server.streamable_http_app()

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        # Incidental bootstrap/build_app/MCP construction never advances an
        # episode. Only this resolved Server, holding both OS locks, publishes.
        with deps.connection_factory.unit_of_work() as uow:
            settings_service.start_server_policy(uow)
        from ....application.execution_revocation import repair_revoked_sessions
        from ....bootstrap.remote_connection_recovery import fence_remote_connections_after_restart
        await anyio.to_thread.run_sync(
            fence_remote_connections_after_restart, deps.connection_factory)
        with deps.connection_factory.unit_of_work() as uow:
            repair_revoked_sessions(uow.connection, now=deps.clock.now_iso())
        # Quiet a benign Windows ProactorEventLoop teardown race: when a client
        # RSTs a connection, asyncio's _call_connection_lost calls sock.shutdown
        # on the already-reset socket and the resulting ConnectionResetError
        # (WinError 10054) is logged at ERROR by the loop's default handler -
        # pure noise (the connection is already gone). Filter exactly that at
        # the loop level; everything else keeps default handling.
        loop = asyncio.get_running_loop()
        _prev_handler = loop.get_exception_handler()

        def _filter_conn_reset(active_loop, context):
            if isinstance(context.get("exception"), ConnectionResetError):
                return
            if _prev_handler is not None:
                _prev_handler(active_loop, context)
            else:
                active_loop.default_exception_handler(context)

        loop.set_exception_handler(_filter_conn_reset)

        # The mounted MCP sub-app's own lifespan never runs under a parent
        # FastAPI, so its session manager is driven from here (SDK-documented
        # mounting pattern). The heartbeat is diagnostic; OS locks govern ownership.
        heartbeat_task: asyncio.Task | None = None
        metrics_task: asyncio.Task | None = None
        embedded_core_host: EmbeddedRuntimeHost | None = None
        embedded_inventory = None
        embedded_dispatch = None
        shutdown_coordinator = None
        if lock is not None:

            async def _beat() -> None:
                while True:
                    await asyncio.sleep(HEARTBEAT_INTERVAL_SECONDS / 2)
                    await lock.heartbeat_async()

            heartbeat_task = asyncio.create_task(_beat())
        telemetry = getattr(deps, "telemetry", None)
        if telemetry is not None:
            telemetry.record_event(
                EVENT_LIFECYCLE, {"action": "serve_start", "status": "ok"}
            )
        if (
            telemetry is not None
            and getattr(deps.config, "metrics_mode", "") == "anonymous_beacon"
        ):

            async def _publish_metrics() -> None:
                while True:
                    await asyncio.sleep(deps.config.metrics_publish_interval_seconds)
                    await anyio.to_thread.run_sync(telemetry.publish_pending)

            metrics_task = asyncio.create_task(_publish_metrics())
        try:
            from ....bootstrap.server_runtime import start_runtime_services
            embedded_core_host, embedded_inventory, embedded_dispatch, shutdown_coordinator = await start_runtime_services(app)
            await deps.console_answers.start()
            await app.state.administrator.start()
            async with mcp_server.session_manager.run(), administration_sessions.run():
                await app.state.console_port.start()  # Its computers use the tools at once.
                try:
                    await app.state.phones.apply()
                    yield
                finally:
                    try:
                        await app.state.phones.shutdown()
                    finally:
                        await app.state.console_port.shutdown()
        finally:
            # A database reset may have replaced the serve-owned services.
            reset_task = getattr(app.state, 'database_reset_task', None)
            if reset_task is not None and not reset_task.done():
                with contextlib.suppress(Exception):
                    await asyncio.shield(reset_task)
            runtime_supervisor = getattr(app.state, 'embedded_runtime_supervisor', None)
            deps.runtime_admission_fence.close()
            if runtime_supervisor is not None:
                await runtime_supervisor.aclose()
            embedded_core_host = getattr(app.state, 'embedded_core_host', embedded_core_host)
            embedded_inventory = getattr(app.state, 'embedded_inventory_owner', embedded_inventory)
            embedded_dispatch = getattr(app.state, 'embedded_dispatch_owner', embedded_dispatch)
            shutdown_coordinator = getattr(app.state, 'runtime_shutdown', shutdown_coordinator)
            with contextlib.suppress(Exception):
                await app.state.administrator.shutdown()
            with contextlib.suppress(Exception):
                await deps.console_answers.shutdown()
            with contextlib.suppress(Exception):
                await app.state.agent_console.shutdown()
            with contextlib.suppress(Exception):
                await app.state.console_machines.shutdown()
            deps.runtime_admission_fence.close()
            runtime_boot = getattr(app.state, 'runtime_boot_owner', None)
            if runtime_boot is not None:
                runtime_boot.begin_shutdown()
            handoff_runtime = getattr(app.state, 'handoff_runtime_service', None)
            if handoff_runtime is not None:
                handoff_runtime.begin_shutdown()
            notice_maintenance = getattr(app.state, 'handoff_notice_maintenance', None)
            if notice_maintenance is not None:
                notice_maintenance.begin_shutdown()
            if getattr(app.state, 'connection_tests', None) is not None:
                await app.state.connection_tests.shutdown()
            if shutdown_coordinator is not None:
                await shutdown_coordinator.request_safety_shutdown()
                await shutdown_coordinator.wait()
            embedded_shutdown_error: Exception | None = None
            if embedded_dispatch is not None:
                try:
                    report = await embedded_dispatch.request_shutdown()
                    app.state.embedded_shutdown_report = report
                    # A bounded pending answer cannot authorize disposal of
                    # this loop, the stores or the serve lock.
                    await embedded_dispatch.wait_shutdown()
                    app.state.embedded_shutdown_report = embedded_dispatch.shutdown_status()
                except Exception as exc:
                    embedded_shutdown_error = exc
            if embedded_inventory is not None:
                try:
                    await embedded_inventory.close()
                except Exception as exc:
                    embedded_shutdown_error = exc
            if embedded_core_host is not None:
                try:
                    deps.embedded_core_shutdown_status = await embedded_core_host.shutdown()
                except Exception as exc:
                    embedded_shutdown_error = exc
            if notice_maintenance is not None:
                # Partial startup/reset can leave an older coordinator in
                # app.state. Contain native resources first, then join the
                # actual current writer before releasing the database owner.
                await notice_maintenance.aclose()
            if handoff_runtime is not None:
                await handoff_runtime.aclose()
            if runtime_boot is not None:
                await runtime_boot.aclose()
            dispatcher = getattr(deps, "runtime_dispatcher", None)
            supervisor = getattr(deps, "harness_supervisor", None)
            if (dispatcher and dispatcher.epoch is not None and supervisor
                    and not dispatcher._shutdown_finished.is_set()):
                from ....application.runtime_shutdown import shutdown_runtime
                deps.runtime_shutdown_status = await anyio.to_thread.run_sync(
                    shutdown_runtime, dispatcher, supervisor)
            if telemetry is not None:
                telemetry.record_event(
                    EVENT_LIFECYCLE, {"action": "serve_stop", "status": "ok"}
                )
            if metrics_task is not None:
                metrics_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await metrics_task
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat_task
            if deps.native_decisions is not None:
                deps.native_decisions.inputs.close()
            # Close the reusable connections, so SQLite checkpoints the WAL.
            close_connections = getattr(deps.connection_factory, "close", None)
            if close_connections is not None:
                close_connections()
            settings_service.stop_server_policy()
            if lock is not None and release_lock:
                lock.release()
            if embedded_shutdown_error is not None:
                raise embedded_shutdown_error

    app = FastAPI(
        title="Okto Nexus",
        version="2.0",
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/v1/docs",
    )

    # Safety net: NO unhandled exception may leave the API as a plain-text
    # 500 ("Internal Server Error" breaks every JSON client). Everything
    # becomes the documented envelope.
    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request, exc: RequestValidationError):
        if request.url.path == '/api/v1/attention' or request.url.path.startswith('/api/v1/attention/'):
            response = err(422, 'VALIDATION_ERROR', 'The request does not match the attention contract.')
            response.headers['Cache-Control'] = 'no-store'
            return response
        if request.url.path.startswith('/api/v1/operator-auth/'):
            return err(422, 'VALIDATION_ERROR',
                       'Enter a username (1–80 characters) and a password. New passwords require 12–1024 characters.')
        if re.fullmatch(r'/api/v1/runtime-management/runtime/sessions/[^/]+/'
                        r'(?:inputs(?:/queue-state|/[^/]+/(?:cancel|promote))?|interrupt|steer|commands:execute)/?', request.url.path):
            response = v1_err(422, 'VALIDATION_ERROR', 'The request does not match the session interaction contract.',
                              stage='validation')
            response.headers['Cache-Control'] = 'no-store'
            return response
        if re.fullmatch(r"/v1/runtime/sessions/[^/]+/capability/?", request.url.path):
            response = v1_err(422, "VALIDATION_ERROR",
                              "The capability request does not match the R4 contract.",
                              stage="validation")
            response.headers['Cache-Control'] = 'no-store'
            return response
        if request.url.path == "/v1" or request.url.path.startswith("/v1/"):
            return v1_err(400, "VALIDATION_ERROR",
                          "The request does not match the R4 contract.",
                          stage="validation")
        return await request_validation_exception_handler(request, exc)

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request, exc: Exception):
        if request.url.path == "/v1" or request.url.path.startswith("/v1/"):
            if isinstance(exc, OktoNexusError):
                status = {"VALIDATION_ERROR": 400, "CONFLICT": 409,
                          "PERMISSION_DENIED": 403, "NOT_FOUND": 404}.get(
                              exc.code, 500)
                return v1_err(status, exc.code if status < 500 else "INTERNAL",
                              exc.message if status < 500 else
                              "An internal server error occurred.",
                              stage="admission" if status < 500 else "internal")
            return v1_err(500, "INTERNAL", "An internal server error occurred.",
                          stage="internal")
        return JSONResponse(
            {
                "ok": False,
                "error": {
                    "code": "INTERNAL",
                    "message": f"{type(exc).__name__}: {exc}",
                },
            },
            status_code=500,
        )

    app.state.deps = deps
    app.state.service_lock = lock
    app.state.inventory_fresh_publications = deps.execution_fresh_publications
    app.state.auth = auth
    app.state.mcp_contacts = McpContacts()
    from .operator_auth import OperatorAuth, router as operator_auth_router
    app.state.operator_auth = OperatorAuth(deps.config.home_dir)
    from ....application.remote_codex_presentation import RemoteCodexPresentation
    from ....application.remote_claude_presentation import RemoteClaudePresentation
    from ....application.remote_pi_presentation import RemotePiPresentation
    app.state.remote_codex_presentation = RemoteCodexPresentation(
        deps.connection_factory, authority_fence=app.state.operator_auth.authority_fence, clock=deps.clock)
    app.state.remote_pi_presentation = RemotePiPresentation(
        deps.connection_factory, authority_fence=app.state.operator_auth.authority_fence, clock=deps.clock,
        links=app.state.remote_codex_presentation.links)
    app.state.remote_claude_presentation = RemoteClaudePresentation(
        deps.connection_factory, authority_fence=app.state.operator_auth.authority_fence, clock=deps.clock,
        links=app.state.remote_codex_presentation.links)
    app.include_router(operator_auth_router())
    app.state.observability = observability
    app.state.search = search_service
    app.state.settings_service = settings_service
    from ..mcp.tools.messages import build_service as build_messages
    from ....application.attention import AttentionService
    from ...outbound.sqlite.attention import SqliteAttentionQueries
    from ....bootstrap.execution_authority import build_execution_access
    app.state.attention = AttentionService(
        factory=deps.connection_factory, access=build_execution_access(deps),
        queries=SqliteAttentionQueries(decision_registry=deps.approvals.attention_decision_actions),
        clock=deps.clock, config=deps.config, messages=build_messages(deps, register_approval_executor=False))
    from ....application.observations import ObservationService
    from ...outbound.sqlite import observation_correlation_projection
    app.state.observations = ObservationService(deps=deps, access=build_execution_access(deps),
        correlations=observation_correlation_projection)
    from ....application.observation_correlation_service import ObservationCorrelationService
    from ...outbound.sqlite.observation_correlation_facts import SqliteObservationCorrelationFacts
    from ....bootstrap.observation_correlation_proof import NativeObservationCorrelationProof
    app.state.observation_correlations = ObservationCorrelationService(observations=app.state.observations,
        repository=deps.repos.observation_correlations, facts=SqliteObservationCorrelationFacts())
    app.state.observation_correlation_proof = NativeObservationCorrelationProof(app.state)
    from ....application.home import HomeOverviewService
    from ...outbound.sqlite.home import SqliteHomeQueries
    app.state.home = HomeOverviewService(factory=deps.connection_factory,
        access=build_execution_access(deps), queries=SqliteHomeQueries(),
        attention=app.state.attention, observations=app.state.observations,
        clock=deps.clock, config=deps.config)
    from ....application.agent_console import AgentConsoleService
    from ....application.agent_console_keys import ConsoleKeys
    from ....application.console_machines import ConsoleMachineService
    from ...outbound.local_machine import LocalMachine
    from ...outbound.sqlite.agent_console import SqliteAgentConsoleRepository
    from ...outbound.sqlite.console_machines import SqliteConsoleMachineRepository
    from ..machines.listener import MachineListener
    from ..machines.tool_calls import McpToolCalls
    app.state.bind_host = bind_host
    app.state.console_keys = ConsoleKeys(local_mcp_url(bind_host, bind_port))
    app.state.console_machines = ConsoleMachineService(factory=deps.connection_factory,
        repository=SqliteConsoleMachineRepository(), workspaces=deps.repos.workspaces, local=LocalMachine(deps.config.home_dir, tools=app.state.console_keys),
        home=deps.config.home_dir, clock=deps.clock, port=deps.config.machine_port,
        uploads=lambda workspace_id: deps.repos.artifact_store.folder(workspace_id=workspace_id, agent_id="operator"),
        tools=McpToolCalls(app, factory=deps.connection_factory, repository=SqliteAgentConsoleRepository(),
                           machines=lambda: app.state.console_machines, keys=app.state.console_keys))
    app.state.console_port = MachineListener(app.state.console_machines, home=deps.config.home_dir,
                                             host=deps.config.machine_host)
    from ....bootstrap.dependencies import _package_version
    from ..phones.switch import PhoneSwitch
    app.state.phones = PhoneSwitch(app, config=deps.config, factory=deps.connection_factory, clock=deps.clock,
                                   version=_package_version())
    app.state.agent_console = AgentConsoleService(factory=deps.connection_factory,
        repository=SqliteAgentConsoleRepository(), agents=deps.repos.agents, workspaces=deps.repos.workspaces,
        machines=app.state.console_machines, keys=app.state.console_keys, clock=deps.clock)
    from ..mcp.agent_creation import register as register_agent_creation
    register_agent_creation(mcp_server, deps, auth=auth, console=app.state.agent_console, repository=SqliteAgentConsoleRepository())
    from ....application.administrator import AdministratorService
    from ....application.agent_console_keys import AdministratorKeys
    from ...outbound.sqlite.administrator import SqliteAdministratorRepository
    from .mcp_security import mcp_transport_security
    from ..administration import server as administration
    from ..administration.operations import NexusAdministration
    from ..administration.rest import Rest
    address = local_mcp_url(bind_host, bind_port)
    app.state.administrator_keys = AdministratorKeys(address and address.removesuffix("/mcp/") + administration.ADDRESS + "/")
    # Its harness starts in an empty folder of its own, with nothing to read.
    administrator_home = deps.config.home_dir / "administrator"
    (administrator_home / "empty").mkdir(mode=0o700, parents=True, exist_ok=True)
    app.state.administrator = AdministratorService(factory=deps.connection_factory,
        repository=SqliteAdministratorRepository(), clock=deps.clock, keys=app.state.administrator_keys,
        machine=LocalMachine(administrator_home, tools=app.state.administrator_keys),
        administration=NexusAdministration(Rest(app)), folder=str((administrator_home / "empty").resolve()))
    administration_app, administration_sessions = administration.create_administration_server(
        app.state.administrator.call, security=mcp_transport_security(bind_host, bind_port))
    from ....application.agent_console_answers import AgentConsoleAnswers
    from ..mcp.tools.artifacts import build_service as build_artifacts
    from ..mcp.tools.handoff import build_service as build_handoffs
    from ..mcp.tools.inbox import build_service as build_inbox
    deps.console_answers = AgentConsoleAnswers(factory=deps.connection_factory,
        repository=SqliteAgentConsoleRepository(), console=app.state.agent_console,
        messages=build_messages(deps, register_approval_executor=False),
        handoffs=build_handoffs(deps, register_approval_executor=False), inbox=build_inbox(deps),
        artifacts=build_artifacts(deps), agents=deps.repos.agents, clock=deps.clock, config=deps.config)
    app.state.workspace_analytics = workspace_analytics
    app.state.workspace_list = workspace_list
    app.state.workspace_health = workspace_health
    app.state.sse_poll_seconds = 1.0  # TR7 fallback cadence (tests shrink it)
    app.state.sse_ping_seconds = 15.0
    # Direct loopback peers retain keyless UI access even on a LAN bind.
    # Agent transports never inherit this trust or human session cookies.
    app.state.local_open = True

    from .service_lifecycle import build_router as service_lifecycle_router
    app.include_router(service_lifecycle_router(lock), prefix='/api/v1')

    app.add_middleware(TelemetryMiddleware)
    app.add_middleware(ApiKeyAuthMiddleware)
    app.add_middleware(V1RevisionMiddleware)
    from .dashboard_access import DashboardAccessMiddleware
    app.add_middleware(DashboardAccessMiddleware)
    from .transport_security import TransportSecurityMiddleware
    app.add_middleware(TransportSecurityMiddleware, config=deps.config)

    @app.get("/healthz")
    async def healthz() -> JSONResponse:  # public liveness probe
        return ok({"status": "alive"})

    # Dashboard SPA (spec S2): the frontend build ships INSIDE the package
    # (frontend/ -> static/, the Pulse pattern) so installing okto-nexus
    # never requires Node. Falls back to a JSON index when no build exists
    # (e.g. a source checkout before `npm run build`).
    static_dir = Path(__file__).parent / "static"
    index_html = static_dir / "index.html"

    if index_html.is_file():
        from fastapi.staticfiles import StaticFiles

        assets_dir = static_dir / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
        logos_dir = static_dir / "logos"
        if logos_dir.is_dir():
            app.mount("/logos", StaticFiles(directory=logos_dir), name="logos")

        @app.get("/")
        async def index() -> FileResponse:
            # Ask each time: an update or ``dashboard_local_only`` can change the answer.
            # No other page may show this one in a frame and lead a click to one of its buttons.
            return FileResponse(index_html, headers={"Cache-Control": "no-cache",
                                                     "Content-Security-Policy": "frame-ancestors 'none'"})

    else:

        @app.get("/")
        async def index() -> JSONResponse:
            return ok(
                {
                    "service": "okto-nexus",
                    "note": "dashboard build not present in this checkout",
                    "surfaces": {
                        "mcp": "/mcp",
                        "api": "/api/v1",
                        "docs": "/api/v1/docs",
                    },
                }
            )

    from .connections import build_router as connection_router
    from .connections_v1 import build_router as connection_v1_router
    from .runtime_v1 import build_router as runtime_v1_router
    from .executor_link import build_router as executor_link_router
    app.include_router(connection_router(), prefix="/api/v1")
    app.include_router(connection_v1_router(), prefix="/v1")
    app.include_router(runtime_v1_router(), prefix="/v1")
    # Only UI management routes are shared. Connector registration, tickets,
    # capability issuance and executor publication are not dashboard surfaces.
    from .dashboard_runtime import build_router as dashboard_runtime_router
    app.include_router(dashboard_runtime_router(), prefix="/api/v1/runtime-management")
    from .connection_catalog import build_router as connection_catalog_router
    app.include_router(connection_catalog_router(), prefix="/api/v1/runtime-management")
    from .native_actions_v1 import build_router as native_actions_router
    app.include_router(native_actions_router(), prefix="/v1")
    app.include_router(executor_link_router(), prefix="/v1")
    app.include_router(routes.build_router(), prefix="/api/v1")
    from .attention import build_router as attention_router
    app.include_router(attention_router(), prefix="/api/v1")
    from .home import build_router as home_router
    app.include_router(home_router(), prefix="/api/v1")
    from ....bootstrap.home_entries import install_home_entries
    install_home_entries(app, app.state.home)
    from .observations import management_router as observation_management_router, publish_router as observation_publish_router
    app.include_router(observation_management_router(), prefix="/api/v1")
    app.include_router(observation_publish_router(), prefix="/v1")
    from .agent_console import build_router as agent_console_router
    app.include_router(agent_console_router(), prefix="/api/v1")
    from .list_groups import build_router as list_groups_router
    app.include_router(list_groups_router(), prefix="/api/v1")
    from .phones import build_return_router, build_router as phones_router
    app.include_router(phones_router(), prefix="/api/v1")
    app.include_router(build_return_router())
    from .administrator import build_router as administrator_router
    app.include_router(administrator_router(), prefix="/api/v1")
    app.include_router(stream.build_router(), prefix="/api/v1")
    app.mount("/mcp", mcp_app)
    app.mount(administration.ADDRESS, administration_app)
    return app
