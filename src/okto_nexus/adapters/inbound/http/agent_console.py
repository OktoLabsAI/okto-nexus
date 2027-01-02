"""Persistent agents and their terminal in the dashboard.

A console has the power of a shell, so its access rule is narrower than the
rest of the dashboard: ``terminal_allowed``, or a connected phone of the person.
"""

from __future__ import annotations

import contextlib
import json
from functools import partial
from pathlib import PurePath

import anyio
from fastapi import APIRouter, Query, Request, WebSocket, WebSocketDisconnect
from nexus_connector_core.console.errors import ConsoleError
from nexus_connector_core.console.harness import validate_size
from pydantic import BaseModel, ConfigDict, Field
from starlette.requests import HTTPConnection

from ....application.list_groups import put_in_group
from ....domain.agent_console import MAX_INSTRUCTIONS, is_typed
from ....domain.list_groups import group_name
from ....domain.phones import is_fresh
from ....errors import ErrorCode, OktoNexusError
from .dashboard_access import terminal_allowed
from .local_request import by_phone
from .routes import (
    _AVATAR_PATTERN,
    _COLOR_PATTERN,
    _map_error,
    _ok,
    _require_operator,
    _resolve_permission_payload,
    _run,
)

_MAX_FRAME = 1024 * 1024
_IDENTITY = {"name", "color", "avatar", "group"}
_INPUT_TOO_OLD = 4408


class ProfileBody(BaseModel):
    harness: str = Field(min_length=1, max_length=40)
    project_root: str = Field(min_length=1, max_length=4096)
    model: str | None = Field(default=None, max_length=128)
    instructions: str | None = Field(default=None, max_length=MAX_INSTRUCTIONS)
    permission_mode: str | None = Field(default=None, max_length=40)
    answers_messages: bool = False
    accepts_calls: bool = False
    nexus_tools: bool = True
    creates_agents: bool = False
    #: Also in the folders of the other agents, not only in its own one.
    creates_elsewhere: bool = False
    thinking: str | None = Field(default=None, max_length=32)
    # Who the agent is on the screen. A field that is not sent does not change.
    name: str | None = Field(default=None, min_length=1, max_length=100)
    #: The computer that runs the harness. Without one it is the computer of Nexus.
    machine_id: str | None = Field(default=None, max_length=64)
    color: str | None = Field(default=None, pattern=_COLOR_PATTERN)
    avatar: str | None = Field(default=None, pattern=_AVATAR_PATTERN)
    #: Only for the lists of the person. Null or an empty text: no group.
    group: str | None = None


class ChangeBody(ProfileBody):
    #: Only with another harness: what it reads of the chat before its first answer, none, short, medium or long.
    history: str | None = Field(default=None, max_length=40)


class SessionBody(BaseModel):
    id: str = Field(min_length=8, max_length=128)
    #: Leave the original as it is, and continue with a copy of its history.
    copy_history: bool = Field(default=False, alias="copy")


class CreateBody(ProfileBody):
    name: str = Field(min_length=1, max_length=100)
    #: A new agent takes part at once. A change of an agent says what it wants.
    answers_messages: bool = True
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


class MachineBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=40)


async def _allowed(connection: HTTPConnection) -> bool:
    return by_phone(connection) is not None or await terminal_allowed(connection)


async def _authorize(request: Request) -> None:
    _require_operator()
    if not await _allowed(request):
        raise OktoNexusError(ErrorCode.PERMISSION_DENIED,
            "Consoles are available only on the Nexus machine. From another machine, open an SSH tunnel to it.", {})


def _same_origin(ws: WebSocket) -> bool:
    """Every browser sends ``Origin`` here, so a missing one is refused too."""
    scheme = "https" if ws.url.scheme == "wss" else "http"
    return ws.headers.getlist("origin") == [f"{scheme}://{ws.headers.get('host', '')}"]


async def _send_output(ws: WebSocket, viewer) -> None:
    """``start`` with ``replay`` repeats output. A terminal answers the questions that
    a harness prints, so the window must not answer the repeated ones. ``waiting`` and
    ``resumed`` are about the connection to another computer."""
    while True:
        item = await viewer.read()
        if isinstance(item, bytes):
            await ws.send_bytes(item)
            continue
        message = {name: item[name] for name in ("type", "replay", "code") if name in item}
        if message.get("code") is not None:
            message["exit"] = message["code"]  # The name that the app of the phone uses.
        await ws.send_text(json.dumps(message))
        if item["type"] in ("ended", "lagged", "gone"):
            return


class _TooOld(Exception):
    """Somebody on the way held an input back. Without this check, a "yes" could arrive for another question."""


async def _receive_input(ws: WebSocket, viewer) -> None:
    phone = by_phone(ws) is not None
    while True:
        text = await ws.receive_text()
        if len(text) > _MAX_FRAME:
            raise ValueError("The terminal input frame is too large.")
        message = json.loads(text)
        if message["type"] == "input":
            if phone and not is_fresh(message.get("time"), now=ws.app.state.deps.clock.now_epoch()):
                raise _TooOld
            viewer.write(message["data"].encode("utf-8", "surrogatepass"))
            if is_typed(message["data"]):
                ws.app.state.agent_console.typed(ws.path_params["agent_id"])
        elif message["type"] == "resize":
            viewer.resize(*validate_size(message["columns"], message["rows"]))


async def _watch_access(ws: WebSocket, _viewer) -> None:
    """End as fast as the other streams of the dashboard."""
    while await _allowed(ws):
        await anyio.sleep(ws.app.state.sse_poll_seconds)


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/consoles")
    async def list_consoles(request: Request):
        try:
            _require_operator()
            allowed = await _allowed(request)
            service = request.app.state.agent_console
            service.look_up_versions()
            items = await service.describe()
            await service.first_look()
            harnesses = await anyio.to_thread.run_sync(service.harnesses)
        except OktoNexusError as error:
            return _map_error(error)
        if not allowed:
            # Another machine sees which agents exist, not where they work.
            for item in items:
                item["project"] = PurePath(item["project"]).name
                item["instructions"] = None
                item["activity"]["tasks"] = [task | {"text": None} for task in item["activity"]["tasks"]]
        return _ok({"allowed": allowed, "harnesses": harnesses, "items": items,
                    "message_choice": request.app.state.deps.config.console_message_choice})

    @router.get("/consoles/options")
    async def list_options(request: Request, harness: str | None = None, machine: str | None = None):
        """Everything that an agent can have now, in one answer. ``machine=nexus`` is the computer of Nexus."""
        from ....application.agent_creation import NEXUS_COMPUTER
        try:
            await _authorize(request)
            only = None if machine is None else frozenset({None if machine == NEXUS_COMPUTER else machine})
            result = await request.app.state.agent_console.options(harness=harness, only=only)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"computers": result})

    @router.get("/consoles/folders")
    async def choose_folder(request: Request, path: str | None = Query(default=None, max_length=4096),
                            hidden: bool = False, machine: str | None = None):
        """The names of folders only. The terminal on that computer already shows more."""
        try:
            await _authorize(request)
            result = await request.app.state.agent_console.folders(path, hidden=hidden, machine_id=machine)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.get("/consoles/harnesses/{harness}/models")
    async def list_models(request: Request, harness: str, machine: str | None = None):
        try:
            await _authorize(request)
            result = await request.app.state.agent_console.models(harness, machine)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.get("/consoles/harnesses/{harness}/sessions")
    async def list_sessions(request: Request, harness: str, machine: str | None = None):
        """What the harness keeps on that computer. Its terminal shows the same list."""
        try:
            await _authorize(request)
            result = await request.app.state.agent_console.sessions(harness, machine)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(result)

    @router.get("/consoles/machines")
    async def list_machines(request: Request):
        """The other computers, and the ones that wait for the person."""
        try:
            await _authorize(request)
            state, service = request.app.state, request.app.state.agent_console
            service.look_up_versions()
            found = await anyio.to_thread.run_sync(state.console_machines.describe)
            for item in found["machines"]:
                item["harnesses"] = await anyio.to_thread.run_sync(service.harnesses, item["id"])
        except OktoNexusError as error:
            return _map_error(error)
        return _ok(found | {"address": state.console_port.address()})

    async def _change_machine(request: Request, change):
        try:
            await _authorize(request)
            return _ok(await change(request.app.state.console_machines))
        except OktoNexusError as error:
            return _map_error(error)

    @router.post("/consoles/machines/connect")
    async def expect_machine(request: Request):
        """Open the port and accept a new computer for some minutes."""
        async def change(machines):
            machines.expect()
            await request.app.state.console_port.open()
        return await _change_machine(request, change)

    @router.post("/consoles/machines/pending/{pending_id}/allow")
    async def allow_machine(request: Request, pending_id: str):
        async def change(machines):
            return {"id": await machines.allow(pending_id)}
        return await _change_machine(request, change)

    @router.post("/consoles/machines/pending/{pending_id}/refuse")
    async def refuse_machine(request: Request, pending_id: str):
        async def change(machines):
            machines.deny(pending_id)
        return await _change_machine(request, change)

    @router.patch("/consoles/machines/{machine_id}")
    async def rename_machine(request: Request, machine_id: str, body: MachineBody):
        return await _change_machine(request, lambda machines: machines.rename(machine_id, body.name))

    @router.delete("/consoles/machines/{machine_id}")
    async def remove_machine(request: Request, machine_id: str):
        return await _change_machine(request, lambda machines: machines.remove(machine_id))

    @router.post("/consoles")
    async def create_persistent_agent(request: Request, body: CreateBody):
        from ....application.agent_creation import create_agent_in_uow
        deps, service = request.app.state.deps, request.app.state.agent_console

        def create(uow, folder, session):
            flags, preset_id = _resolve_permission_payload(deps, uow, preset_id=body.preset_id, permissions=None)
            agent_id = service.available_id(uow, body.name)
            # The key is not shown: this agent works here, without a client to configure.
            create_agent_in_uow(deps, uow, request.app.state.auth, agent_id=agent_id,
                                metadata={"display_name": body.name.strip()}, color=body.color, avatar=body.avatar,
                                group=body.group, permissions=flags, preset_id=preset_id)
            definition = body.model_dump(exclude={*_IDENTITY, "preset_id", "session"})
            profile = service.save(uow, agent_id=agent_id, **definition | {"project_root": folder})
            if session is not None:
                service.join(uow, profile, session["session_id"], copy=body.session.copy_history)
            return agent_id

        try:
            await _authorize(request)
            session = None if body.session is None else await service.session(
                body.harness, body.session.id, copy=body.session.copy_history, machine_id=body.machine_id)
            folder = await service.project(session["folder"] if session else body.project_root, body.machine_id)
            agent_id = await _run(request, partial(create, folder=folder, session=session))
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id})

    @router.put("/consoles/{agent_id}/profile")
    async def save_profile(request: Request, agent_id: str, body: ChangeBody):
        from ....application.agent_guard_carry import agent_edit
        deps, service = request.app.state.deps, request.app.state.agent_console

        def save(uow, folder):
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
                if "group" in sent:
                    put_in_group(agents, uow, [agent_id], body.group)
            service.save(uow, agent_id=agent_id, **body.model_dump(exclude=_IDENTITY) | {"project_root": folder})

        try:
            await _authorize(request)
            group_name(body.group)  # A wrong name must not end a terminal first.
            folder = await service.project(body.project_root, body.machine_id)
            await service.change(agent_id, lambda: _run(request, partial(save, folder=folder)), harness=body.harness,
                                 machine_id=body.machine_id, history=body.history)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"agent_id": agent_id})

    @router.get("/consoles/{agent_id}/history")
    async def list_history_sizes(request: Request, agent_id: str):
        """What another harness can take along of the chat of this agent."""
        try:
            await _authorize(request)
            sizes = await anyio.to_thread.run_sync(request.app.state.agent_console.history_sizes, agent_id)
        except OktoNexusError as error:
            return _map_error(error)
        return _ok({"sizes": sizes})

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
        # A phone is no browser, so it has no page that could be the wrong one.
        if not (by_phone(ws) or _same_origin(ws)) or not await _allowed(ws):
            await ws.close(code=4403)
            return
        try:
            viewer = await ws.app.state.agent_console.attach(agent_id)
        except OktoNexusError:
            viewer = None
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
            except _TooOld:
                close_code = _INPUT_TOO_OLD
            except (ValueError, KeyError, TypeError, AttributeError, ConsoleError):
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
