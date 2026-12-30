"""The computers that run harnesses: the one of Nexus, and others that connect to it."""

from __future__ import annotations

import asyncio
import hashlib
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

from nexus_connector_core.console.errors import ConsoleError
from nexus_connector_core.console.link import PROTOCOL, Wire
from nexus_connector_core.console.pairing import (
    CLOSED,
    DENIED,
    NAME_TAKEN,
    OLD_VERSION,
    REMOVED,
    Refused,
    digest,
    new_secret,
    pairing_code,
    valid_name,
)
from nexus_connector_core.console.remote import RemoteHost

from ..domain.machines import Machine, project_name, random_name
from ..errors import ErrorCode, OktoNexusError
from .console_errors import InNexusWords
from .ports import Clock, ConsoleMachine, ConsoleMachineRepository

#: How long Nexus expects a new computer after the person asked for one.
WINDOW_SECONDS = 600.0
_MAX_PENDING = 8
#: Each start of the pairing shows the code to the other side, but not yet to the person. Somebody
#: between the two computers could repeat it until two codes are equal: once in 2^30.
_MAX_TRIES = 30


@dataclass(eq=False)
class Pending:
    """A computer that waits for the person."""

    machine: Machine
    key_hash: str
    code: str
    address: str
    decision: asyncio.Future = field(default_factory=lambda: asyncio.get_running_loop().create_future())
    pending_id: str = field(default_factory=lambda: uuid.uuid4().hex)


class ConsoleMachineService:
    """``tools`` runs a call of the Nexus tools for an agent of another computer: ``(machine_id, **call)``."""

    def __init__(self, *, factory, repository: ConsoleMachineRepository, workspaces, local: ConsoleMachine, home: Path, clock: Clock,
                 uploads: Callable[[str], str], tools: Callable[..., Awaitable[dict[str, Any]]], port: int) -> None:
        self._factory = factory
        self._repository = repository
        self._workspaces = workspaces
        self._local = InNexusWords(local)
        self._home = Path(home) / "machines"
        self._clock = clock
        self._uploads = uploads
        self._tools = tools
        self.port = port
        #: Why the port could not open.
        self.problem: str | None = None
        #: Set when somebody must look at ``wants_port`` again.
        self.changed = asyncio.Event()
        self._hosts: dict[str, RemoteHost] = {}
        self._known: dict[str, Machine] = {}
        self._pending: dict[str, Pending] = {}
        self._window = 0.0
        self._tries = 0
        self._callback: Callable[[str | None], None] = lambda machine_id: None
        local.on_change(lambda: self._callback(None))
        self._read()

    # -- ConsoleMachines ---------------------------------------------------

    def get(self, machine_id: str | None) -> ConsoleMachine:
        if machine_id is None:
            return self._local
        if machine_id not in self._hosts:
            raise OktoNexusError(ErrorCode.CONFLICT, "The computer of this agent was removed from Nexus. Connect it again, "
                                 "or choose another one in the settings of the agent.", {})
        return InNexusWords(self._hosts[machine_id])

    def all(self) -> dict[str | None, ConsoleMachine]:
        return {None: self._local, **{machine_id: InNexusWords(host) for machine_id, host in list(self._hosts.items())}}

    def online(self) -> frozenset[str]:
        return frozenset(machine_id for machine_id, host in list(self._hosts.items()) if host.online)

    def on_change(self, callback: Callable[[str | None], None]) -> None:
        self._callback = callback

    async def returned(self, machine_id: str | None) -> None:
        while not self.get(machine_id).online:
            await asyncio.sleep(0.2)

    def project(self, machine_id: str, folder: str) -> str:
        """An empty folder here gives the project its own identity: the same path on two
        computers is not the same project. Every tool that wants a project folder can use
        it, and none of them finds a file of this computer in it."""
        place = self._home / machine_id / hashlib.sha256(folder.encode()).hexdigest()[:16] / (PurePosixPath(folder).name or "root")
        place.mkdir(mode=0o700, parents=True, exist_ok=True)
        return str(place.resolve())

    def readable(self, machine_id: str | None, workspace_id: str) -> dict[str, Any]:
        return {"readable": (self._uploads(workspace_id),)} if machine_id is None else {"received": workspace_id}

    # -- what the person sees ------------------------------------------------

    def _read(self) -> None:
        with self._factory.unit_of_work(write=False) as uow:
            self._known = {machine.machine_id: machine for machine in self._repository.all(uow)}
        for machine in self._known.values():
            if machine.removed_at is None:
                self._host(machine)

    def _host(self, machine: Machine) -> RemoteHost:
        host = self._hosts.get(machine.machine_id)
        if host is None:
            async def serve(op: str, given: dict) -> Any:
                if op != "tools":
                    raise ConsoleError("CONFLICT", "Nexus cannot do that yet. Update it.")
                return await self._tools(machine.machine_id, **given)

            host = self._hosts[machine.machine_id] = RemoteHost(machine.name, serve)
            host.on_change(lambda: self._callback(machine.machine_id))
        host.peer.name = machine.name
        return host

    def describe(self) -> dict[str, Any]:
        with self._factory.unit_of_work(write=False) as uow:
            agents = self._repository.agents(uow)
        now = time.monotonic()
        return {
            "machines": [{"id": machine.machine_id, "name": machine.name, "host_name": machine.host_name,
                          "platform": machine.platform, "connector_version": machine.connector_version,
                          "last_seen_at": machine.last_seen_at, "removed": machine.removed_at is not None,
                          "online": machine.machine_id in self.online(), "agents": agents.get(machine.machine_id, 0)}
                         for machine in self._known.values()
                         if machine.removed_at is None or agents.get(machine.machine_id)],
            "pending": [{"id": item.pending_id, "name": item.machine.name, "host_name": item.machine.host_name,
                         "platform": item.machine.platform, "code": item.code, "address": item.address}
                        for item in self._pending.values()],
            "expects_seconds": max(0, round(self._window - now)), "port": self.port,
            "problem": self.problem or (None if self._tries < _MAX_TRIES else
                                        "Something in the network tried to connect many times, so Nexus stopped waiting.")}

    def expect(self) -> None:
        """The person wants to connect a computer now."""
        self._window, self._tries = time.monotonic() + WINDOW_SECONDS, 0
        self.changed.set()

    def wants_port(self) -> bool:
        return bool(self._hosts) or bool(self._pending) or self.expecting

    @property
    def expecting(self) -> bool:
        return time.monotonic() < self._window

    def _item(self, pending_id: str) -> Pending:
        item = self._pending.get(pending_id)
        if item is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "This computer does not wait any more. Start the command there again.", {})
        return item

    async def allow(self, pending_id: str) -> str:
        item = self._item(pending_id)
        now = self._clock.now_iso()

        def write() -> Machine:
            with self._factory.unit_of_work() as uow:
                known = self._repository.by_key(uow, item.key_hash)
                self._free_name(uow, item.machine.name, known)
                machine = replace(item.machine, last_seen_at=now)
                if known is None:
                    self._repository.add(uow, machine, key_hash=item.key_hash)
                else:
                    machine = replace(machine, machine_id=known.machine_id, created_at=known.created_at)
                    self._repository.seen(uow, machine)
                return machine

        machine = await asyncio.to_thread(write)
        self._known[machine.machine_id] = machine
        self._host(machine)
        self._window = 0.0
        self._pending.pop(pending_id, None)
        if not item.decision.done():
            item.decision.set_result(machine)
        self._callback(machine.machine_id)
        return machine.machine_id

    def deny(self, pending_id: str) -> None:
        item = self._item(pending_id)
        del self._pending[pending_id]
        if not item.decision.done():
            item.decision.set_exception(Refused(DENIED, "Nexus did not allow this computer."))

    async def rename(self, machine_id: str, name: str) -> None:
        def write() -> Machine:
            with self._factory.unit_of_work() as uow:
                machine = next((item for item in self._repository.all(uow) if item.machine_id == machine_id), None)
                if machine is None:
                    raise OktoNexusError(ErrorCode.NOT_FOUND, "Nexus does not know this computer.", {})
                self._free_name(uow, name, machine)
                machine = replace(machine, name=name)
                self._repository.seen(uow, machine)
                self._name_projects(uow, machine)
                return machine

        self._remember(await asyncio.to_thread(write))
        if machine_id in self._hosts:
            self._hosts[machine_id].peer.name = name

    async def remove(self, machine_id: str) -> None:
        """Its agents stay, but they cannot run until the person allows the computer again."""
        def write() -> None:
            with self._factory.unit_of_work() as uow:
                self._repository.remove(uow, machine_id, now=self._clock.now_iso())

        if machine_id not in self._known:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "Nexus does not know this computer.", {})
        await asyncio.to_thread(write)
        host = self._hosts.pop(machine_id, None)
        if host is not None:
            await host.peer.tell_now({"removed": True})
            host.peer.forget()
        await asyncio.to_thread(self._read)
        self.changed.set()
        self._callback(machine_id)

    async def forget_all(self) -> None:
        """The database has no computer any more."""
        for machine_id in list(self._hosts):
            host = self._hosts.pop(machine_id)
            await host.peer.tell_now({"removed": True})
            host.peer.forget()
        self._known.clear()
        self.changed.set()

    # -- a computer that connects ----------------------------------------------

    def _free_name(self, uow, name: str, machine: Machine | None) -> None:
        """Only a removed computer without agents gives its name back."""
        if not valid_name(name):
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "A name has up to 40 letters, numbers, dots, hyphens or "
                                 "underscores, and starts with a letter or a number.", {})
        for other in self._repository.all(uow):
            if other.name.lower() == name.lower() and (machine is None or other.machine_id != machine.machine_id):
                if other.removed_at and not self._repository.agents(uow).get(other.machine_id):
                    self._repository.remove(uow, other.machine_id, now="")
                    continue
                raise OktoNexusError(ErrorCode.CONFLICT, f"Another computer already has the name {other.name}."
                                     + (" Nexus still keeps it for the agents of that computer, which was removed."
                                        if other.removed_at else " Choose another one."), {"name_taken": True})

    @staticmethod
    def _told(hello: dict[str, Any]) -> dict[str, str | None]:
        def text(name: str) -> str | None:
            value = hello.get(name)
            return " ".join(value.split())[:80] if isinstance(value, str) else None

        return {"host_name": text("host"), "platform": text("platform"), "connector_version": text("version")}

    @staticmethod
    def check(hello: dict[str, Any]) -> None:
        if hello.get("hello") != PROTOCOL:
            raise Refused(OLD_VERSION, "Nexus and the Connector have versions that do not work together. Update both.")

    async def recognize(self, hello: dict[str, Any]) -> Machine:
        """A computer that has a token of this Nexus."""
        self.check(hello)
        wanted = hello.get("name")

        def write() -> Machine:
            with self._factory.unit_of_work() as uow:
                machine = self._repository.by_key(uow, digest(str(hello.get("token"))))
                if machine is None or machine.removed_at is not None:
                    raise Refused(REMOVED, "This computer is not connected to Nexus any more.")
                if wanted is not None and wanted != machine.name:
                    self._refuse_name(uow, wanted, machine)
                machine = replace(machine, name=wanted or machine.name, last_seen_at=self._clock.now_iso(), **self._told(hello))
                self._repository.seen(uow, machine)
                self._name_projects(uow, machine)
                return machine

        machine = await asyncio.to_thread(write)
        self._remember(machine)
        return machine

    def _remember(self, machine: Machine) -> None:
        if machine.machine_id in self._hosts:  # The person can remove it at the same moment.
            self._known[machine.machine_id] = machine

    def _name_projects(self, uow, machine: Machine) -> None:
        for workspace_id, folder in self._repository.projects(uow, machine.machine_id):
            self._workspaces.upsert(uow, workspace_id=workspace_id, display_name=project_name(folder, machine.name))

    def _refuse_name(self, uow, name: str, machine: Machine | None) -> None:
        try:
            self._free_name(uow, name, machine)
        except OktoNexusError as error:
            raise Refused(NAME_TAKEN, error.message) from error

    async def propose(self, hello: dict[str, Any], *, certificate: str, address: str, number: Callable[[str], Awaitable[str]]) -> Pending:
        """A new computer. ``number`` sends the number of Nexus and returns the one of the computer."""
        self.check(hello)
        if not self.expecting:
            raise Refused(CLOSED, "Nexus does not expect a new computer. Choose Connect a computer in Nexus, under Agents.")
        if len(self._pending) >= _MAX_PENDING:
            raise Refused(CLOSED, "Too many computers wait for an answer in Nexus.")
        key_hash, wanted = str(hello.get("pair")), hello.get("name")

        def read() -> Machine:
            with self._factory.unit_of_work() as uow:
                known = self._repository.by_key(uow, key_hash)
                if wanted is not None:
                    self._refuse_name(uow, wanted, known)
                taken = {item.name.lower() for item in self._repository.all(uow)}
                name = wanted or (known.name if known else random_name(taken | {item.machine.name.lower() for item in self._pending.values()}))
                return Machine(known.machine_id if known else uuid.uuid4().hex, name, created_at=self._clock.now_iso(), **self._told(hello))

        machine = await asyncio.to_thread(read)
        if any(item.machine.name.lower() == machine.name.lower() and item.key_hash != key_hash for item in self._pending.values()):
            raise Refused(NAME_TAKEN, f"Another computer that waits now already has the name {machine.name}. Choose another one.")
        self._tries += 1
        if self._tries >= _MAX_TRIES:
            self._window = 0.0
        mine = new_secret()
        theirs = await number(mine)
        if digest(theirs) != hello.get("promise"):
            raise Refused(DENIED, "The computer did not keep its number.")
        item = Pending(machine, key_hash, pairing_code(certificate=certificate, token_hash=key_hash, computer=theirs, nexus=mine), address)
        for old in [old for old in self._pending.values() if old.key_hash == key_hash]:  # The same computer tried again.
            self.withdraw(old)
        self._pending[item.pending_id] = item
        return item

    def withdraw(self, item: Pending) -> None:
        """The computer left before the person decided."""
        self._pending.pop(item.pending_id, None)
        item.decision.cancel()

    def boot(self, machine: Machine) -> str:
        """The identity of this Nexus process for the other side."""
        if machine.machine_id not in self._hosts:
            raise Refused(REMOVED, "This computer is not connected to Nexus any more.")
        return self._hosts[machine.machine_id].peer.boot

    async def run(self, machine: Machine, wire: Wire, boot: str) -> None:
        """Use this connection until it ends."""
        host = self._hosts.get(machine.machine_id)
        if host is not None:
            host.peer.name = machine.name
            await host.run(wire, boot)
            await asyncio.to_thread(self._left, machine.machine_id)

    def _left(self, machine_id: str) -> None:
        with self._factory.unit_of_work() as uow:
            machine = next((item for item in self._repository.all(uow) if item.machine_id == machine_id), None)
            if machine is not None:
                machine = replace(machine, last_seen_at=self._clock.now_iso())
                self._repository.seen(uow, machine)
                self._remember(machine)

    async def shutdown(self) -> None:
        """Terminals and answers of the other computers continue there."""
        for host in self._hosts.values():
            host.peer.drop()
        await self._local.shutdown()
