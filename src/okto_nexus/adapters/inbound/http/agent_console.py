"""Persistent agents and their terminal in the dashboard.

A console has the power of a shell, so its access rule is narrower than the
rest of the dashboard: a direct request from this machine, or a signed-in
operator over HTTPS when remote consoles are enabled.
"""

from __future__ import annotations

import contextlib
import json
from functools import partial
from pathlib import PurePath
from urllib.parse import urlsplit

import anyio
from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from ....application.folder_choice import list_folders
from ....domain.agent_console import MAX_INSTRUCTIONS, validate_size
from ....errors import ErrorCode, OktoNexusError
from .operator_auth import COOKIE
from .routes import (
    _AVATAR_PATTERN,
    _COLOR_PATTERN,
    _map_error,
    _ok,
    _require_operator,
    _resolve_permission_payload,
    _run,
)

_LOOPBACK = frozenset({"127.0.0.1", "::1", "localhost"})
_PROXY_HEADERS = ("forwarded", "x-forwarded-for", "x-forwarded-host", "x-real-ip", "via")
_RECHECK_SECONDS = 15.0
_MAX_FRAME = 1024 * 1024
_IDENTITY = {"name", "color", "avatar"}


class ProfileBody(BaseModel):
    harness: str = Field(min_length=1, max_length=40)
    project_root: str = Field(min_length=1, max_length=4096)
    model: str | None = Field(default=None, max_length=128)
    instructions: str | None = Field(default=None, max_length=MAX_INSTRUCTIONS)
    permission_mode: str | None = Field(default=None, max_length=40)
    answers_messages: bool = False
    accepts_calls: bool = False
    nexus_tools: bool = True
    thinking: str | None = Field(default=None, max_length=32)
    # Who the agent is on the screen. A field that is not sent does not change.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    color: str | None = Field(default=None, pattern=_COLOR_PATTERN)
    avatar: str | None = Field(default=None, pattern=_AVATAR_PATTERN)


class SessionBody(BaseModel):
    id: str = Field(min_length=8, max_length=128)
    #: Leave the original as it is, and continue with a copy of its history.
    copy_history: bool = Field(default=False, alias="copy")


class CreateBody(ProfileBody):
    name: str = Field(min_length=1, max_length=100)
    preset_id: str | None = None
    #: A session of the harness that becomes the first conversation. It brings its own folder.
    session: SessionBody | None = None


class AskBody(BaseModel):
    text: str = Field(min_length=1, max_length=200_000)
    stateless: bool = False
    #: Record it as a handoff, with a state and a result.
    work: bool = False
    #: Files of the project of this agent, which were uploaded before.
    artifact_ids: list[str] = Field(default_factory=list)


class OpenBody(BaseModel):
    conversation: str = Field(default="last", min_length=1, max_length=64)
    columns: int = Field(default=100, ge=1, le=10_000)
    rows: int = Field(default=30, ge=1, le=10_000)


def _from_this_machine(connection: HTTPConnection) -> bool:
    """A direct loopback peer that also addressed this machine by a loopback name.

    A proxy on this machine would make every remote person look local, and a
    rebound domain would carry its own name in ``Host``.
    """
    if not getattr(connection.app.state, "local_open", False) or connection.client is None:
        return False
    host = (urlsplit("//" + connection.headers.get("host", "")).hostname or "").lower()
    return (connection.client.host in _LOOPBACK and host in _LOOPBACK
            and not any(name in connection.headers for name in _PROXY_HEADERS))


def _signed_in(connection: HTTPConnection) -> bool:
    return bool(connection.app.state.operator_auth.resolve(connection.cookies.get(COOKIE)))


async def _allowed(connection: HTTPConnection) -> bool:
    if _from_this_machine(connection):
        return True
    return (connection.app.state.deps.config.console_remote_enabled
            and connection.url.scheme in ("https", "wss")
            and await anyio.to_thread.run_sync(_signed_in, connection))


async def _authorize(request: Request) -> None:
    _require_operator()
    if not await _allowed(request):
        raise OktoNexusError(ErrorCode.PERMISSION_DENIED,
            "Consoles are available only on the Nexus machine. To use them from another machine, enable remote "
            "consoles on the Server, use HTTPS and sign in.", {})


def _same_origin(ws: WebSocket) -> bool:
    """Every browser sends ``Origin`` here, so a missing one is refused too."""
    scheme = "https" if ws.url.scheme == "wss" else "http"
    return ws.headers.getlist("origin") == [f"{scheme}://{ws.headers.get('host', '')}"]


async def _send_output(ws: WebSocket, viewer) -> None:
    # A terminal answers the questions that a harness prints. The window must
    # not answer the repeated ones, or the harness reads them as typed text.
    await ws.send_text(json.dumps({"type": "start", "replay": viewer.replay}))
    while (data := await viewer.read()) is not None:
        await ws.send_bytes(data)
    event = {"type": "lagged"} if viewer.lagged else {"type": "ended", "code": viewer.terminal.exit_code}
    await ws.send_text(json.dumps(event))


async def _receive_input(ws: WebSocket, viewer) -> None:
    while True:
        text = await ws.receive_text()
        if len(text) > _MAX_FRAME:
            raise ValueError("The terminal input frame is too large.")
        message = json.loads(text)
        if message["type"] == "input":
            viewer.terminal.write(message["data"].encode("utf-8", "surrogatepass"))
        elif message["type"] == "resize":
            viewer.terminal.resize(*validate_size(message["columns"], message["rows"]))


async def _watch_access(ws: WebSocket, _viewer) -> None:
    while await _allowed(ws):
        await anyio.sleep(_RECHECK_SECONDS)


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/consoles")
    async def list_consoles(request: Request):
        try:
            _require_operator()
            allowed = await _allowed(request)
            service = request.app.state.agent_console
            service.look_up_versions()
            items = await anyio.to_thread.run_sync(service.describe)
            harnesses = await anyio.to_thread.run_sync(service.harnesses)
        except OktoNexusError as error:
            return _map_error(error)
        if not allowed:
            # Another machine sees which agents exist, not where they work.
            for item in items:
                item["project"] = PurePath(item["project"]).name
                item["instructions"] = None
                item["activity"]["tasks"] = [task | {"text": None} for task in item["activity"]["tasks"]]
        return _ok({"allowed": allowed, "harnesses": harnesses, "items": items})

    @router.get("/consoles/folders")
    async def choose_folder(request: Request, path: str | None = Query(default=None, max_length=4096),
                            hidden: bool = False):
        """The names of folders only. The terminal on this machine already shows more."""
        try:
            await _authorize(request)
            result = await anyio.to_thread.run_sync(partial(list_folders, path, hidden=hidden))
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.get("/consoles/harnesses/{harness}/models")
    async def list_models(request: Request, harness: str):
        try:
            await _authorize(request)
            result = await request.app.state.agent_console.models(harness)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.get("/consoles/harnesses/{harness}/sessions")
    async def list_sessions(request: Request, harness: str):
        """What the harness keeps on this machine. Its terminal shows the same list."""
        try:
            await _authorize(request)
            result = await anyio.to_thread.run_sync(request.app.state.agent_console.sessions, harness)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.post("/consoles")
    async def create_persistent_agent(request: Request, body: CreateBody):
        from ....application.agent_creation import create_agent_in_uow
        deps, service = request.app.state.deps, request.app.state.agent_console

        def create(uow, session):
            flags, preset_id = _resolve_permission_payload(deps, uow, preset_id=body.preset_id, permissions=None)
            agent_id = service.available_id(uow, body.name)
            # The key is not shown: this agent works here, without a client to configure.
            create_agent_in_uow(deps, uow, request.app.state.auth, agent_id=agent_id,
                                metadata={"display_name": body.name.strip()}, color=body.color, avatar=body.avatar,
                                permissions=flags, preset_id=preset_id)
            definition = body.model_dump(exclude={*_IDENTITY, "preset_id", "session"})
            if session is not None:
                definition["project_root"] = session.folder
            profile = service.save(uow, agent_id=agent_id, **definition)
            if session is not None:
                service.join(uow, profile, session, copy=body.session.copy_history)
            return agent_id

        try:
            await _authorize(request)
            session = None if body.session is None else await anyio.to_thread.run_sync(
                partial(service.session, body.harness, body.session.id, copy=body.session.copy_history))
            agent_id = await _run(request, partial(create, session=session))
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id})

    @router.put("/consoles/{agent_id}/profile")
    async def save_profile(request: Request, agent_id: str, body: ProfileBody):
        from ....application.agent_guard_carry import agent_edit
        deps, service = request.app.state.deps, request.app.state.agent_console

        def save(uow):
            agents = deps.repos.agents
            existing = agents.get(uow, agent_id)
            if agent_id == "operator" or existing is None:
                raise OktoNexusError(ErrorCode.NOT_FOUND, "agent not found", {})
            sent = body.model_fields_set
            with agent_edit(uow, agent_id):
                if body.name is not None:
                    agents.upsert(uow, agent_id=agent_id, metadata={**existing.metadata, "display_name": body.name.strip()})
                if "color" in sent:
                    agents.set_color(uow, agent_id=agent_id, color=body.color)
                if "avatar" in sent:
                    agents.set_avatar(uow, agent_id=agent_id, avatar=body.avatar)
            service.save(uow, agent_id=agent_id, **body.model_dump(exclude=_IDENTITY))

        try:
            await _authorize(request)
            await _run(request, save)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id})

    @router.post("/consoles/{agent_id}/open")
    async def open_console(request: Request, agent_id: str, body: OpenBody):
        try:
            await _authorize(request)
            conversation = await request.app.state.agent_console.open(
                agent_id, conversation=body.conversation, columns=body.columns, rows=body.rows)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id, "conversation": conversation})

    @router.post("/consoles/{agent_id}/ask")
    async def ask_agent(request: Request, agent_id: str, body: AskBody):
        """Send one message from the operator. The answer arrives in Conversations."""
        from ....domain.message_files import person_request
        from .routes import _attached_files, _build_handoff_service, _build_message_service
        deps, service = request.app.state.deps, request.app.state.agent_console

        def ask():
            workspace_id = service.answering_workspace(agent_id, stateless=body.stateless, work=body.work)
            files = _attached_files(deps, workspace_id, body.artifact_ids)
            if body.work:
                return _build_handoff_service(deps).handoff_create(
                    workspace_id=workspace_id, from_agent_id="operator", visibility="private",
                    payload=person_request(body.text, files),
                    target={"strategy": "direct", "agent_id": agent_id}, stateless=body.stateless)
            return _build_message_service(deps).create_message(
                workspace_id=workspace_id, from_agent_id="operator", body=body.text, artifacts=files,
                target={"strategy": "direct", "agent_id": agent_id}, stateless=body.stateless)

        try:
            await _authorize(request)
            result = await anyio.to_thread.run_sync(ask)
        except OktoNexusError as error:
            return _map_error(error)
        sent = result.get("message_id"), result.get("handoff_id")
        return _ok({"message_id": sent[0], "handoff_id": sent[1], "approval_required": not any(sent)})

    @router.get("/consoles/{agent_id}/answers/{message_id}")
    async def read_answer(request: Request, agent_id: str, message_id: str):
        try:
            await _authorize(request)
            result = await anyio.to_thread.run_sync(
                request.app.state.agent_console.answer, agent_id, message_id)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.post("/consoles/{agent_id}/end")
    async def end_console(request: Request, agent_id: str):
        try:
            await _authorize(request)
            ended = await request.app.state.agent_console.close(agent_id)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id, "ended": ended})

    @router.websocket("/consoles/{agent_id}/stream")
    async def console_stream(ws: WebSocket, agent_id: str):
        # The HTTP authentication middleware does not see WebSockets.
        if not _same_origin(ws) or not await _allowed(ws):
            await ws.close(code=4403)
            return
        viewer = ws.app.state.agent_console.attach(agent_id)
        if viewer is None:
            await ws.close(code=4404)
            return
        await ws.accept()
        close_code = 1000

        async def run(job, code):
            nonlocal close_code
            try:
                await job(ws, viewer)
                close_code = code
            except (WebSocketDisconnect, RuntimeError):
                close_code = None  # The window is gone. The harness keeps running.
            except (ValueError, KeyError, TypeError, AttributeError, OktoNexusError):
                close_code = 1008
            group.cancel_scope.cancel()

        try:
            async with anyio.create_task_group() as group:
                group.start_soon(run, _send_output, 1000)
                group.start_soon(run, _receive_input, 1000)
                group.start_soon(run, _watch_access, 4403)
            if close_code is not None:
                with contextlib.suppress(RuntimeError):
                    await ws.close(code=close_code)
        finally:
            viewer.detach()

    return router
