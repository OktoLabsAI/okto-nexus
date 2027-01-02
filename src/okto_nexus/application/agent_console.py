"""Create persistent agents and open them in the harness's own terminal.

The harness runs on the computer of Nexus, or on another one that is connected
to it. This service decides which conversation continues and keeps the record. It
never holds a database transaction while it waits for a computer.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import uuid
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from typing import Any

from nexus_connector_core.console.activity import (
    IDLE,
    OFF,
    OPEN,
    WORKING,
    first_line,
    typed_request,
)
from nexus_connector_core.console.harness import (
    HARNESS_LABELS,
    PERMISSION_MODES,
    TESTED_VERSIONS,
    WITH_COMPANION,
    Launch,
    validate_harness,
    validate_model,
    validate_permission_mode,
    validate_size,
    validate_thinking,
)

from ..domain.agent_activity import notice_handoff
from ..domain.agent_console import (
    MAX_TURNS_PER_WINDOW,
    TURN_WINDOW_SECONDS,
    ConsoleProfile,
    ConsoleTurn,
    agent_id_from_name,
    needs_answer,
    system_text,
    validate_instructions,
)
from ..domain.approvals import OPERATOR_AGENT_ID
from ..domain.base import iso_plus
from ..domain.handoff import work_text
from ..domain.harness_history import (
    MAX_MESSAGES,
    NO_HISTORY,
    NO_RECORD,
    Record,
    before_prompt,
    make_record,
    size_list,
    validate_history,
)
from ..domain.ids import resolve_workspace_id
from ..domain.machines import project_name
from ..errors import ErrorCode, OktoNexusError
from .agent_console_keys import ConsoleKeys
from .agent_options import agent_options, refuse_unknown
from .console_errors import console_errors, is_offline
from .list_groups import shown_groups
from .ports import AgentConsoleRepository, Clock, ConsoleMachine, ConsoleMachines

#: How long the first list after a start waits for the installed harnesses.
_FIRST_LOOK_SECONDS = 5.0
#: How long a change waits in all for a computer that the agent leaves. It can be away without a word. A harness that
#: reacts only to the last signal needs more than 6 seconds.
_LEAVE_SECONDS = 8
#: How often Nexus looks if a terminal still has the conversation that it began with. Antigravity names a new one only with
#: its first message, so the next look must come before the model reads the file.
_RECORD_SECONDS = 0.5


class Moved(Exception):
    """The agent has another computer now. The files of its message are on the one before."""


@dataclass(frozen=True)
class _Work:
    """One answer that runs without a terminal."""

    turn: ConsoleTurn
    task: asyncio.Task
    since: float


def _iso(epoch: float | None) -> str | None:
    return None if not epoch else datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _identity(turn: ConsoleTurn) -> str:
    """What another computer remembers of a turn. SQLite gives the number of a deleted turn again."""
    return f"{turn.turn_id}-{hashlib.sha256(turn.message_id.encode()).hexdigest()[:32]}"


#: The reminder of a message enters a terminal beside the message itself.
_REMINDER = "-answer"
_MOVES_SECONDS = 60.0


@dataclass
class Entry:
    """A message of the person that entered an open terminal, as a time of this computer and as one of Nexus."""

    turn: ConsoleTurn
    at: float
    since: str
    #: When the last message of anybody entered there.
    latest: float


def _identities(sessions) -> list[str]:
    return [item for session in sessions for item in (session.native_session_id, session.copied_from) if item]


def _kept(session, kept) -> bool:
    """The harness has the conversation, or can still copy it."""
    return session.native_session_id in kept or session.copied_from in kept


class AgentConsoleService:
    def __init__(self, *, factory, repository: AgentConsoleRepository, agents, workspaces, machines: ConsoleMachines,
                 keys: ConsoleKeys, clock: Clock) -> None:
        self._factory = factory
        self._repository = repository
        self._agents = agents
        self._workspaces = workspaces
        self._machines = machines
        self._keys = keys
        self._clock = clock
        self._free = lambda: None
        self._opening: dict[str, asyncio.Lock] = {}
        self._turns: dict[str, _Work] = {}
        #: The last message of the person in each open terminal, while Nexus can still ask the agent for its answer.
        self.unanswered: dict[str, Entry] = {}
        #: When the person last used the terminal of each agent.
        self._typed: dict[str, float] = {}
        #: The start that reads the file with the earlier conversation of its agent.
        self._records: dict[str, Launch] = {}
        # Separate sessions by turn. They never hold the conversation of the agent.
        self._calls: dict[int, _Work] = {}
        # What each computer told last. A computer that is away keeps it.
        self._installed: dict[str | None, dict[str, dict[str, Any]]] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._lookups: dict[str | None, asyncio.Task] = {}
        self._tasks: set[asyncio.Task] = set()
        # The computer of each agent. A computer does not speak for the agents of another one.
        with factory.unit_of_work(write=False) as uow:
            self._places = {profile.agent_id: profile.machine_id for profile, _ in repository.profiles(uow)}
        machines.on_change(self._machine_changed)

    def _start(self, work, name: str) -> asyncio.Task:
        task = asyncio.create_task(work, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # -- computers ---------------------------------------------------------

    def _machine_changed(self, machine_id: str | None) -> None:
        self._free()
        if machine_id is not None and machine_id in self._machines.online():
            self._start(self._end_strangers(machine_id), "agent-console-tidy")
            self.look_up_versions()

    async def _end_strangers(self, machine_id: str) -> None:
        """Nexus lost an agent while its computer was away. Its terminal has no window any more."""
        def known():
            with self._factory.unit_of_work(write=False) as uow:
                return {profile.agent_id for profile, _ in self._repository.profiles(uow)
                        if profile.machine_id == machine_id and self._agents.get(uow, profile.agent_id).is_active}

        try:
            machine = self._machines.get(machine_id)
            for agent_id in machine.running() - await asyncio.to_thread(known):
                await machine.close(agent_id)
        except OktoNexusError:
            pass  # It is away again. The next connection repeats this.

    def look_up_versions(self) -> None:
        """Ask the harnesses without a wait. The next list has the result."""
        async def read(machine_id, machine):
            try:
                found = await machine.harnesses()
            except OktoNexusError:
                return
            if found:
                self._installed[machine_id] = found

        for machine_id, machine in self._machines.all().items():
            lookup = self._lookups.get(machine_id)
            if lookup is None or lookup.done():
                self._lookups[machine_id] = asyncio.create_task(read(machine_id, machine), name="agent-console-versions")

    async def first_look(self) -> None:
        """After a start, the first list waits for the harnesses of this computer. Without it, none seems installed."""
        lookup = self._lookups.get(None)
        if None not in self._installed and lookup is not None:
            await asyncio.wait({lookup}, timeout=_FIRST_LOOK_SECONDS)

    def _confirmed(self) -> set[tuple[str, str]]:
        with self._factory.unit_of_work(write=False) as uow:
            return self._repository.confirmed_versions(uow)

    async def confirm(self, harness: str, machine_id: str | None = None) -> None:
        """This version did its work, so the page needs no note about it."""
        version = (await self._machines.get(machine_id).harnesses()).get(harness, {}).get("version")
        if version is None or version in TESTED_VERSIONS[harness]:
            return

        def write():
            if (harness, version) not in self._confirmed():
                with self._factory.unit_of_work() as uow:
                    self._repository.confirm_version(uow, harness=harness, version=version, now=self._clock.now_iso())

        await asyncio.to_thread(write)

    def harnesses(self, machine_id: str | None = None) -> list[dict[str, Any]]:
        """An empty list says that another computer did not tell yet."""
        if machine_id is not None and machine_id not in self._installed:
            return []
        installed, confirmed = self._installed.get(machine_id, {}), self._confirmed()
        result = []
        for harness, label in HARNESS_LABELS.items():
            found = installed.get(harness, {})
            version = found.get("version")
            result.append({"id": harness, "label": label, "available": found.get("available", False), "version": version,
                           "unconfirmed": bool(version) and version not in TESTED_VERSIONS[harness]
                           and (harness, version) not in confirmed,
                           "permission_modes": list(PERMISSION_MODES[harness])})
        return result

    async def models(self, harness: str, machine_id: str | None = None) -> dict[str, Any]:
        """What the installed harness offers now, for this person's account."""
        return await self._machines.get(machine_id).models(harness)

    async def folders(self, path: str | None, *, hidden: bool = False, machine_id: str | None = None) -> dict[str, Any]:
        return await self._machines.get(machine_id).folders(path, hidden=hidden)

    def places(self, uow) -> list[tuple[Any, str | None, str]]:
        """``(agent, computer, project folder)`` of every agent that can work."""
        return [(agent, profile.machine_id, folder) for profile, folder in self._repository.profiles(uow)
                if folder and (agent := self._agents.get(uow, profile.agent_id)) is not None and agent.is_active]

    async def options(self, places=None, **which) -> list[dict[str, Any]]:
        """What an agent can have now. Without ``places``: the folders of all agents."""
        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return self.places(uow)

        folders: dict[str | None, dict[str, list[str]]] = {}
        for agent, machine_id, folder in await asyncio.to_thread(read) if places is None else places:
            folders.setdefault(machine_id, {}).setdefault(folder, []).append(agent.agent_id)
        return await agent_options(self._machines, {machine_id: [{"project_root": folder, "agents": agents} for folder, agents in found.items()]
                                                    for machine_id, found in folders.items()}, **which)

    async def check_choice(self, harness: str, machine_id: str | None, *, model: str | None, thinking: str | None,
                           chosen: bool = True) -> None:
        """For a choice that nobody made in the form. The harness must be there and have the model."""
        machine = self._machines.get(machine_id)
        if not (await machine.harnesses()).get(harness, {}).get("available"):
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, f"{HARNESS_LABELS.get(harness, harness)} is not installed on {machine.name}, "
                                 "or that computer is not connected now. agent_options shows what is there.", {})
        if (model and chosen) or thinking:
            try:
                offered = await machine.models(harness)
            except OktoNexusError:
                return  # A harness that does not list its models can still have this one.
            refuse_unknown(harness, offered, model=model, thinking=thinking, chosen=chosen)

    # -- the list of agents ------------------------------------------------

    async def describe(self) -> list[dict[str, Any]]:
        rows = await asyncio.to_thread(self._read_agents)
        await self._look_at(rows)
        return await asyncio.to_thread(self._describe, rows)

    def _read_agents(self) -> list[tuple[ConsoleProfile, str, Any, list]]:
        with self._factory.unit_of_work(write=False) as uow:
            return [(profile, project, agent, self._repository.sessions(uow, profile.agent_id))
                    for profile, project in self._repository.profiles(uow)
                    if (agent := self._agents.get(uow, profile.agent_id)) is not None]

    async def _look_at(self, rows) -> None:
        """Ask every computer at the same time."""
        wanted: dict[str | None, dict[str, dict]] = {}
        for profile, project, _, sessions in rows:
            wanted.setdefault(profile.machine_id, {})[profile.agent_id] = {
                "harness": profile.harness, "folder": project, "conversations": _identities(sessions)}

        async def ask(machine_id, agents):
            try:
                self._states |= await self._machines.get(machine_id).overview(agents)
            except OktoNexusError as error:
                if not is_offline(error):
                    raise

        known = self._machines.all()
        await asyncio.gather(*(ask(*item) for item in wanted.items() if item[0] in known))

    def _describe(self, rows) -> list[dict[str, Any]]:
        result, machines = [], self._machines.all()
        with self._factory.unit_of_work(write=False) as uow:
            avatars, groups = self._agents.avatars(uow), shown_groups(self._agents.groups(uow))
            counts = self._repository.turn_counts(uow, since=iso_plus(self._clock.now_iso(), -TURN_WINDOW_SECONDS))
            for profile, project, agent, sessions in rows:
                agent_id, machine = profile.agent_id, machines.get(profile.machine_id)
                state = self._states.get(agent_id)
                waiting, recent = counts.get(agent_id, (0, 0))
                result.append(asdict(profile) | {
                    "name": (agent.metadata or {}).get("display_name") or agent_id,
                    "active": agent.is_active,
                    "color": agent.color,
                    "avatar": avatars.get(agent_id),
                    "group": groups.get(agent_id),
                    "harness_label": HARNESS_LABELS.get(profile.harness, profile.harness),
                    "project": project,
                    "machine": None if profile.machine_id is None else {
                        "id": profile.machine_id, "name": machine.name if machine else None,
                        "online": machine is not None and machine.online},
                    "conversations": [{"id": s.native_session_id, "created_at": s.created_at,
                                       "last_opened_at": s.last_opened_at} for s in sessions
                                      if state is None or _kept(s, state["kept"])],
                    "activity": self._activity(uow, agent_id, state),
                    "open_conversation": state["open"] if state else None,
                    "answering": agent_id in self._turns, "waiting_messages": waiting,
                    "calls": sum(work.turn.agent_id == agent_id for work in list(self._calls.values())),
                    "answers_paused": waiting > 0 and recent >= MAX_TURNS_PER_WINDOW,
                    "answer_pending": agent_id in self.unanswered})
        return result

    def _activity(self, uow, agent_id: str, found: dict[str, Any] | None) -> dict[str, Any]:
        """The state of the conversation, and what every session of the agent works on."""
        def task(turn, since, *, separate=False):
            handoff = notice_handoff(turn.body)
            text = work_text(self._repository.handoff_payload(uow, handoff), 2000) if handoff else turn.body
            return {"text": first_line(text), "from": turn.sender_id, "separate": separate, "since": _iso(since)}

        state, since, tasks = OFF, None, []
        work = self._turns.get(agent_id)
        if work is not None:
            state, since, tasks = WORKING, work.since, [task(work.turn, work.since)]
        elif found is not None and found["state"] != OFF:
            state, since, typed, entered = found["state"], found["since"], found["typed"], found["entered"]
            turn = self._entered(uow, agent_id, entered[0]) if entered else None
            if state in (IDLE, OPEN):
                pass
            elif turn is not None and (typed is None or entered[1] >= typed[1]):
                tasks = [task(turn, entered[1])]
            else:
                tasks = [{"text": typed_request(typed[0]) if typed else None, "from": OPERATOR_AGENT_ID,
                          "separate": False, "since": _iso(typed[1] if typed else since)}]
        tasks += [task(item.turn, item.since, separate=True) for item in list(self._calls.values())
                  if item.turn.agent_id == agent_id]
        return {"state": state, "since": _iso(since), "tasks": tasks}

    def _entered(self, uow, agent_id: str, identity: Any) -> ConsoleTurn | None:
        """The message that this agent works on, as its computer told."""
        identity = str(identity).removesuffix(_REMINDER)
        number = identity.partition("-")[0]
        turn = self._repository.turn(uow, int(number)) if number.isdecimal() and len(number) < 19 else None
        return turn if turn is not None and turn.agent_id == agent_id and _identity(turn) == identity else None

    def harness_names(self, uow) -> dict[str, str]:
        """The harness of every persistent agent, for the lists that show all agents."""
        return {profile.agent_id: profile.harness for profile, _ in self._repository.profiles(uow)}

    # -- definition --------------------------------------------------------

    def answering_workspace(self, agent_id: str, *, stateless: bool = False, work: bool = False) -> str:
        with self._factory.unit_of_work(write=False) as uow:
            profile = self._repository.profile(uow, agent_id)
        if profile is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent has no console.", {})
        if not (profile.answers_messages or stateless):
            raise OktoNexusError(ErrorCode.CONFLICT, "Let this agent answer messages before you ask it.", {})
        if work and not (profile.nexus_tools or stateless):
            raise OktoNexusError(ErrorCode.CONFLICT, "This agent works without the Nexus tools, so it can do recorded "
                                 "work only outside its conversation.", {})
        return profile.workspace_id

    def answer(self, agent_id: str, message_id: str) -> dict[str, Any]:
        with self._factory.unit_of_work(write=False) as uow:
            found = self._repository.answer(uow, agent_id=agent_id, message_id=message_id)
        if found is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent received no such message.", {})
        return {"state": found[0], "answer": found[1]}

    def available_id(self, uow, name) -> str:
        base = candidate = agent_id_from_name(name)
        number = 2
        while self._agents.get(uow, candidate) is not None or candidate == "operator":
            candidate = f"{base}-{number}"
            number += 1
        return candidate

    async def project(self, path: str | None, machine_id: str | None = None) -> str:
        """The folder that ``save`` takes, after its computer looked at it."""
        return await self._machines.get(machine_id).folder(path)

    def save(self, uow, *, agent_id, harness, project_root, model=None, instructions=None,
             permission_mode=None, answers_messages=False, nexus_tools=True, thinking=None,
             accepts_calls=False, machine_id=None, creates_agents=False, creates_elsewhere=False, created_by=None,
             history=None) -> ConsoleProfile:
        """Store the definition. The caller owns authorization and the transaction,
        and it got ``project_root`` from ``project``. ``history`` is for ``change``."""
        validate_history(history)
        with console_errors():
            harness = validate_harness(harness)
            fields = dict(model=validate_model(model), permission_mode=validate_permission_mode(harness, permission_mode),
                          thinking=validate_thinking(thinking))
        here = project_root if machine_id is None else self._machines.project(machine_id, project_root)
        name = None if machine_id is None else project_name(project_root, self._machines.get(machine_id).name)
        now = self._clock.now_iso()
        workspace = self._workspaces.upsert(uow, workspace_id=resolve_workspace_id(here), display_name=name,
                                            root_realpath=here, last_seen_at=now)
        profile = ConsoleProfile(agent_id=agent_id, workspace_id=workspace.workspace_id, harness=harness, **fields,
                                 instructions=validate_instructions(instructions), answers_messages=bool(answers_messages),
                                 nexus_tools=bool(nexus_tools), accepts_calls=bool(accepts_calls), machine_id=machine_id,
                                 folder=None if machine_id is None else project_root,
                                 creates_agents=bool(creates_agents), created_by=created_by,
                                 creates_elsewhere=bool(creates_agents and creates_elsewhere))
        before = self._repository.profile(uow, agent_id)
        self._repository.save_profile(uow, profile, now)
        if before is not None and before.harness == harness:
            # No conversation follows to another folder or computer. A history that still waits for its first answer does.
            last, there = (next(iter(self._own(uow, item)), None) for item in (before, profile))
            history = last.history if last is not None and (there is None or there.history is None) else None
        if history is not None:
            # The agent can have an older conversation in this harness. It stays, but it does not continue by itself.
            self._repository.add_session(uow, native_session_id=str(uuid.uuid4()), profile=profile, now=now,
                                         history=None if history == NO_HISTORY else history)
        uow.after_commit(lambda: self._places.update({agent_id: machine_id}))
        if not profile.answers_messages:
            self._repository.drop_waiting_turns(uow, agent_id)
        return profile

    async def change(self, agent_id: str, save, *, harness: str, machine_id: str | None, history: str | None):
        """``save`` stores another definition of this agent. What runs on a computer that it leaves ends. With a ``history``,
        another harness starts a new conversation, and the terminal of the earlier one ends: the next message would still go
        there. Without it, both stay."""
        validate_history(history)  # Before something ends.
        until = asyncio.get_running_loop().time() + _LEAVE_SECONDS
        if await asyncio.to_thread(self.on_another_machine, agent_id) != machine_id:
            await self.retire(agent_id, until=until)
        if history is None:
            return await save()
        async with self._opening.setdefault(agent_id, asyncio.Lock()):  # No message enters the terminal in between.
            leaves = await self._leave(agent_id, harness, until)
            saved = await save()
            if leaves:
                with contextlib.suppress(OktoNexusError, TimeoutError):  # It is saved, also when its computer is away.
                    await self._end_terminal(agent_id, until)
            return saved

    async def _leave(self, agent_id: str, harness: str, until: float) -> bool:
        """Whether the agent has another harness now. What the person started inside it stays a conversation of that one."""
        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return self._repository.profile(uow, agent_id)

        before = await asyncio.to_thread(read)
        if before is None or before.harness == harness:
            return False
        with contextlib.suppress(OktoNexusError, TimeoutError):
            profile, folder, sessions = await asyncio.to_thread(self._read_agent, agent_id)
            machine = self._machines.get(profile.machine_id)
            if machine.online:
                async with asyncio.timeout_at(until):
                    facts = await machine.inspect(agent_id, profile.harness, folder, _identities(sessions))

                def write():
                    with self._factory.unit_of_work() as uow:
                        self._note_report(uow, profile, facts)

                await asyncio.to_thread(write)
        return True

    def history_sizes(self, agent_id: str) -> list[dict[str, Any]]:
        """What another harness could take along now."""
        with self._factory.unit_of_work(write=False) as uow:
            if self._repository.profile(uow, agent_id) is None:
                raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent has no console.", {})
            return size_list(self._repository.history(uow, agent_id, limit=MAX_MESSAGES + 1))

    # -- sessions that Nexus did not start --------------------------------

    async def sessions(self, harness: str, machine_id: str | None = None) -> dict[str, Any]:
        """What the person can continue there. The conversations of the agents are not part of it."""
        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return set(self._repository.session_owners(uow))

        machine = self._machines.get(machine_id)
        found = await machine.sessions(harness)
        taken = await asyncio.to_thread(read) | {await machine.opened(agent_id) for agent_id in machine.running()}
        return {"more": found["more"], "sessions": [
            {"id": item["session_id"], "used_at": _iso(item["used_at"])}
            | {name: item[name] for name in ("folder", "name", "request", "model", "thinking", "permission_mode", "open")}
            for item in found["sessions"] if item["session_id"] not in taken]}

    async def session(self, harness: str, session_id: str, *, copy: bool, machine_id: str | None = None) -> dict[str, Any]:
        found = await self._machines.get(machine_id).session(harness, session_id)
        if found is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "That session is not available any more. Choose another one.", {})
        # Two terminals on one session would split its history.
        if not copy and found["open"]:
            raise OktoNexusError(ErrorCode.CONFLICT, "This session is open in another terminal. Close it there, or "
                                 "continue in a copy." + (" Codex also keeps a session for some time after its terminal "
                                                          "closed." if harness == "codex" else ""), {"open": True})
        return found

    def join(self, uow, profile: ConsoleProfile, session_id: str, *, copy: bool) -> None:
        """The first conversation of a new agent. The caller owns the transaction."""
        now = self._clock.now_iso()
        if copy:
            return self._repository.add_session(uow, native_session_id=str(uuid.uuid4()), profile=profile, now=now,
                                                copied_from=session_id)
        if session_id in self._repository.session_owners(uow):
            raise OktoNexusError(ErrorCode.CONFLICT, "Another agent already has this session. Open that agent, or "
                                 "continue in a copy.", {})
        self._repository.add_session(uow, native_session_id=session_id, profile=profile, now=now)

    # -- the conversation that starts ---------------------------------------

    def _read_agent(self, agent_id: str) -> tuple[ConsoleProfile, str, list]:
        """``(profile, folder, its conversations in this harness and folder)``"""
        with self._factory.unit_of_work(write=False) as uow:
            agent, profile = self._agents.get(uow, agent_id), self._repository.profile(uow, agent_id)
            if agent is None or profile is None:
                raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent has no console.", {})
            if not agent.is_active:
                raise OktoNexusError(ErrorCode.CONFLICT, "Activate the agent before you open its console.", {})
            folder = profile.folder or self._workspaces.get(uow, profile.workspace_id).root_realpath
            if not folder:
                raise OktoNexusError(ErrorCode.CONFLICT, "The project folder of this agent is unavailable.", {})
            return profile, folder, self._own(uow, profile)

    def _own(self, uow, profile: ConsoleProfile) -> list:
        """A conversation belongs to one harness and one folder."""
        return [s for s in self._repository.sessions(uow, profile.agent_id)
                if (s.harness, s.workspace_id) == (profile.harness, profile.workspace_id)]

    async def _prepare(self, agent_id: str, conversation: str | None, *, turn: bool = False, files: tuple[str, ...] = (),
                       place: str | None = None) -> tuple[Launch, Record | None, ConsoleMachine]:
        """``conversation=None`` is a request that the harness does not keep. The record of the earlier conversation
        belongs in front of the first message. A terminal has none yet, so it gets a file. ``place`` has the ``files`` of a turn."""
        profile, folder, sessions = await asyncio.to_thread(self._read_agent, agent_id)
        if turn and profile.machine_id != place:
            raise Moved
        machine = self._machines.get(profile.machine_id)
        facts = await machine.inspect(agent_id, profile.harness, folder, _identities(sessions))
        if not facts["folder"]:
            raise OktoNexusError(ErrorCode.CONFLICT, "The project folder of this agent is unavailable.", {})
        if not facts["program"]:
            raise OktoNexusError(ErrorCode.CONFLICT, f"{HARNESS_LABELS[profile.harness]} was not found on {machine.name}. "
                                 "Install it and try again.", {})
        chosen, size = ({}, None) if conversation is None else await asyncio.to_thread(self._choose, profile, conversation, facts)
        record, path = None if size is None else await asyncio.to_thread(self._record, agent_id, size), None
        if record is not None and (not turn or "resume" in chosen):  # Only the harness knows if it read the file before.
            path, record = await self._record_file(machine, agent_id, record), None
        elif conversation is not None:
            await self._drop_record(machine, agent_id)
        tools = profile.nexus_tools and (profile.machine_id is not None or self._keys.address is not None)
        # What the person attaches in this project, also while the terminal is open.
        shared = self._machines.readable(profile.machine_id, profile.workspace_id)
        shared["readable"] = (*shared.get("readable", ()), *files, *([path] if path else []))
        with console_errors():
            launch = Launch(agent_id=agent_id, harness=profile.harness, folder=folder, turn=turn, tools=tools,
                            model=profile.model, thinking=profile.thinking, permission_mode=profile.permission_mode,
                            system=system_text(profile, stateless=conversation is None, turn=turn, tools=tools, record=path),
                            **chosen, **shared)
        if path:
            self._records[agent_id] = launch
        return launch, record, machine

    def _record(self, agent_id: str, size: str) -> Record | None:
        with self._factory.unit_of_work(write=False) as uow:
            return make_record(self._repository.history(uow, agent_id, limit=MAX_MESSAGES + 1), size)

    async def _record_file(self, machine: ConsoleMachine, agent_id: str, record: Record) -> str:
        """The path on the computer of the agent. The other agents of the project cannot read that place."""
        here = self._machines.get(None)
        if machine is here:
            return await asyncio.to_thread(here.keep_record, agent_id, record.text)
        try:
            await self._send_record(machine, agent_id, NO_RECORD)  # That computer would keep a file of the same size.
            return await self._send_record(machine, agent_id, record.text)
        finally:
            await asyncio.to_thread(here.keep_record, agent_id, NO_RECORD)  # It says that there is a copy.

    async def _send_record(self, machine: ConsoleMachine, agent_id: str, text: str) -> str:
        path = await asyncio.to_thread(self._machines.get(None).keep_record, agent_id, text)
        return await machine.send_file(f"history-{hashlib.sha256(agent_id.encode()).hexdigest()[:32]}", "record", "history.md", path)

    async def _drop_record(self, machine: ConsoleMachine | None, agent_id: str, *, known: bool = False) -> None:
        """The messages stay in that file only while a harness needs them. ``known``: the one that runs still knows the path.
        The copy on a computer that is away goes at the next start there, or when its Connector removes old files."""
        self._records.pop(agent_id, None)
        here = self._machines.get(None)
        if not await asyncio.to_thread(here.drop_record, agent_id) or machine is None or (machine is here and not known):
            return
        await asyncio.to_thread(here.keep_record, agent_id, NO_RECORD)
        if machine is not here:
            if not machine.online:
                return
            try:
                async with asyncio.timeout(_LEAVE_SECONDS):
                    await self._send_record(machine, agent_id, NO_RECORD)
            except (OktoNexusError, OSError):  # Also a timeout.
                return
        if not known:
            await asyncio.to_thread(here.drop_record, agent_id)

    async def _watch_record(self, machine: ConsoleMachine, launch: Launch, conversation: str | None) -> None:
        """The file is for the conversation that this terminal began with. The person can start an empty one there."""
        agent_id, now = launch.agent_id, conversation
        while now is not None and now == conversation and self._records.get(agent_id) is launch:
            await asyncio.sleep(_RECORD_SECONDS)
            try:
                now = await machine.opened(agent_id)
            except OktoNexusError as error:
                now = conversation if is_offline(error) else None
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            if self._records.get(agent_id) is launch:
                await self._drop_record(machine, agent_id, known=now is not None)

    def _choose(self, profile: ConsoleProfile, conversation: str, facts: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """Which conversation continues, and how much of the chat its harness must read first. ``facts`` is what its
        computer knows about them."""
        now, kept = self._clock.now_iso(), facts["kept"]
        with self._factory.unit_of_work() as uow:
            self._note_report(uow, profile, facts)
            sessions = self._own(uow, profile)
            last = sessions[0] if sessions else None
            if conversation == "new":  # The last one is used when it is still empty.
                chosen = last if last is not None and not _kept(last, kept) else None
            elif conversation == "last":
                chosen = last
            else:
                chosen = next((s for s in sessions if s.native_session_id == conversation), None)
                if chosen is None:
                    raise OktoNexusError(ErrorCode.NOT_FOUND, "That conversation is not available for this agent.", {})
            if chosen is None:
                native = str(uuid.uuid4())
                self._repository.add_session(uow, native_session_id=native, profile=profile, now=now)
                return {"session": native}, None
            native, history = chosen.native_session_id, chosen.history
            self._repository.touch_session(uow, native, now)
            # A harness writes its history, and also a copy, only after the first message.
            if native in kept:
                return {"session": native, "resume": True}, history
            if conversation == "new" and history is not None:
                self._repository.drop_history(uow, native)
                history = None
            if native in facts["spent"]:
                # It wrote only a mark of its own. It can neither resume that nor start with this identity again.
                spent, native = native, str(uuid.uuid4())
                self._repository.renew_session(uow, spent, identity=native)
        return {"session": native, "copied_from": chosen.copied_from if chosen.copied_from in kept else None}, history

    def _note_report(self, uow, profile: ConsoleProfile, facts: dict[str, Any]) -> None:
        """The person may have started another conversation inside the harness."""
        if facts["report"] is not None:
            identity, at = facts["report"]
            opened = next(iter(self._repository.sessions(uow, profile.agent_id)), None)
            if opened is not None and opened.harness == profile.harness:
                self._adopt(uow, profile.harness, opened.native_session_id, identity, facts["kept"])
            self._repository.report_session(uow, native_session_id=identity, profile=profile, at=_iso(at))

    def _adopt(self, uow, harness: str, chosen: str | None, identity: str, kept) -> None:
        """Nexus names a new conversation before it starts. Some harnesses then give it their own name."""
        if harness in WITH_COMPANION and chosen != identity and chosen not in kept:
            owners = self._repository.session_owners(uow)
            if chosen in owners and identity not in owners:
                self._repository.renew_session(uow, chosen, identity=identity)

    async def _learn(self, machine: ConsoleMachine, agent_id: str, harness: str, folder: str, chosen: str, identity: str) -> None:
        """The harness gave this identity to the conversation that Nexus chose."""
        def write():
            with self._factory.unit_of_work() as uow:
                self._adopt(uow, harness, chosen, identity, facts["kept"])

        if harness in WITH_COMPANION and chosen != identity:
            facts = await machine.inspect(agent_id, harness, folder, [chosen])
            await asyncio.to_thread(write)

    def _machine_of(self, agent_id: str) -> ConsoleMachine:
        with self._factory.unit_of_work(write=False) as uow:
            profile = self._repository.profile(uow, agent_id)
        if profile is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent has no console.", {})
        return self._machines.get(profile.machine_id)

    # -- terminal --------------------------------------------------------

    async def open(self, agent_id: str, *, conversation: str = "last", columns: int = 100, rows: int = 30) -> str:
        """Start the terminal, or keep the one already running for this conversation."""
        with console_errors():
            columns, rows = validate_size(columns, rows)
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            machine = await asyncio.to_thread(self._machine_of, agent_id)
            running = await machine.opened(agent_id) if agent_id in machine.running() else None
            if running is not None and conversation in ("last", running):
                return running
            if agent_id in self._turns:
                raise OktoNexusError(ErrorCode.CONFLICT, "This agent is answering a message now.", {"answering": True})
            launch, _, machine = await self._prepare(agent_id, conversation)
            self.unanswered.pop(agent_id, None)
            try:
                await machine.open(launch, columns=columns, rows=rows)
            except OktoNexusError:
                await self._drop_record(machine, agent_id)
                raise
            self._start(self._confirm_terminal(machine, launch), "agent-console-check")
            return launch.session

    async def _confirm_terminal(self, machine: ConsoleMachine, launch: Launch) -> None:
        """A harness that reports its conversation accepted what Nexus gave it."""
        report = None
        try:
            report = await machine.reported(launch.agent_id, launch.session)
            if report is not None:
                if report[1] == launch.folder:
                    await self._learn(machine, launch.agent_id, launch.harness, launch.folder, launch.session, report[0])
                profile, _, _ = await asyncio.to_thread(self._read_agent, launch.agent_id)
                await self.confirm(launch.harness, profile.machine_id)
        except OktoNexusError:
            pass  # The next start reads the same report.
        await self._watch_record(machine, launch, report[0] if report is not None else None)

    async def close(self, agent_id: str, *, until: float | None = None) -> bool:
        work = [item for item in (*self._turns.values(), *self._calls.values()) if item.turn.agent_id == agent_id]
        for item in work:
            item.task.cancel()
        if work:
            await asyncio.wait({item.task for item in work})
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            ended = await self._end_terminal(agent_id, until)
            await self._drop_record(self._machines.all().get(self._places.get(agent_id)), agent_id)
            return ended or bool(work)

    async def _end_terminal(self, agent_id: str, until: float | None = None) -> bool:
        """The agent may be gone, or have had another computer before. One that is away ends the terminal when it returns, so
        only the person waits for it, and only for the computer of the agent. ``until`` never stops the end of a harness here:
        it can need the last signal."""
        async def end(machine_id, machine):
            if not machine.online and (until is not None or machine_id != self._places.get(agent_id)):
                return False
            async with asyncio.timeout_at(None if machine_id is None else until):
                return await machine.close(agent_id)

        ended = await asyncio.gather(*(end(*item) for item in self._machines.all().items() if agent_id in item[1].running()),
                                     return_exceptions=True)
        for problem in ended:
            if isinstance(problem, BaseException):
                raise problem
        return any(ended)

    async def retire(self, agent_id: str, *, erased: bool = False, until: float | None = None) -> None:
        """The agent ends now. A computer that is away ends its terminal when it returns."""
        now = asyncio.get_running_loop().time()
        until = now + _LEAVE_SECONDS if until is None else until

        async def end():
            with contextlib.suppress(OktoNexusError, TimeoutError):
                await self.close(agent_id, until=until)

        # It goes on after that time. Without the last signal, a harness could stay open without an end.
        await asyncio.wait({self._start(end(), "agent-console-retire")}, timeout=until - now)
        if erased:
            await asyncio.to_thread(self._machines.get(None).forget, agent_id)

    async def end_all(self, *, forget: bool) -> None:
        """Before a database reset: what runs now cannot go on in the new history."""
        def known():
            with self._factory.unit_of_work(write=False) as uow:
                return [profile.agent_id for profile, _ in self._repository.profiles(uow)]

        agents = {work.turn.agent_id for work in (*self._turns.values(), *self._calls.values())}
        agents.update(agent_id for machine in self._machines.all().values() for agent_id in machine.running())
        agents.update(await asyncio.to_thread(known))  # A file with messages can be left of any of them.
        await asyncio.gather(*(self.retire(agent_id, erased=forget) for agent_id in agents))

    async def attach(self, agent_id: str):
        return (await asyncio.to_thread(self._machine_of, agent_id)).attach(agent_id)

    # -- messages into an open terminal ----------------------------------

    def live(self) -> frozenset[str]:
        """Agents whose open terminal can receive a message. Safe from any thread."""
        return self._at_their_place("live")

    def reachable(self) -> frozenset[str]:
        """The other computers that are connected now."""
        return self._machines.online()

    async def deliver(self, turn: ConsoleTurn, text: str, *, reminder: bool = False) -> bool:
        """``False`` when the harness cannot receive now, for example while it starts."""
        async with self._opening.setdefault(turn.agent_id, asyncio.Lock()):
            machine = await asyncio.to_thread(self._machine_of, turn.agent_id)
            at, since = self._clock.now_epoch(), self._clock.now_iso()
            delivered = turn.agent_id in machine.live() and await machine.deliver(
                turn.agent_id, text, _identity(turn) + (_REMINDER if reminder else ""))
            # Only the computer of Nexus tells enough for `ended`. For another one, the chat alone says that no answer came.
            if delivered and not reminder and machine is self._machines.get(None):
                if needs_answer(turn):
                    self.unanswered[turn.agent_id] = Entry(turn, at, since, at)
                elif turn.agent_id in self.unanswered:
                    self.unanswered[turn.agent_id].latest = at
            return delivered

    def typed(self, agent_id: str) -> None:
        self._typed[agent_id] = self._clock.now_epoch()

    async def ended(self, entry: Entry, *, rest: float) -> bool | None:
        """Whether the harness said that its work ended, and for how long. ``None`` when Nexus must not ask: the terminal
        ended, or the person used it and so saw the answer or stopped the work."""
        agent_id, host = entry.turn.agent_id, self._machines.get(None)

        def read():
            return host.terminals.signals(agent_id), host.reports.state(agent_id)

        signals, told = await asyncio.to_thread(read)
        if signals is None or self._typed.get(agent_id, 0) >= entry.at:
            return None
        if told is None or told[0] != IDLE or told[1] <= entry.latest:
            return False
        # A hook of the person can send the harness back to work, and it says so only after its next step. Until then, its
        # terminal shows the work. One that never rests, for example with a clock, does not hold the reminder for long.
        last = max(told[1], min(signals[0], told[1] + _MOVES_SECONDS))
        return self._clock.now_epoch() - last >= rest

    async def place(self, agent_id: str, workspace_id: str, files) -> tuple[list, str | None]:
        """The same files, with the paths that the harness can read, and the computer that has them."""
        machine_id = await asyncio.to_thread(self.on_another_machine, agent_id)
        machine = self._machines.get(machine_id)
        return [replace(item, path=await machine.send_file(workspace_id, item.artifact_id, item.name, item.path))
                for item in files], machine_id

    # -- answers without a terminal --------------------------------------

    def terminals(self) -> frozenset[str]:
        """Agents with an open terminal."""
        return self._at_their_place("running")

    def _at_their_place(self, which: str) -> frozenset[str]:
        return frozenset(agent_id for machine_id, machine in self._machines.all().items()
                         for agent_id in getattr(machine, which)() if self._places.get(agent_id) == machine_id)

    def on_free(self, callback) -> None:
        self._free = callback

    async def answer_turn(self, turn: ConsoleTurn, prompt: str, *, place: str | None = None, files: tuple[str, ...] = (),
                          again: bool = False) -> dict[str, Any] | None:
        """What the harness answered: ``session``, and an ``answer`` or an ``error``.

        ``None`` when a terminal took the conversation first. ``place`` is the computer that has the ``files``. Raises
        ``Moved`` when the agent has another one now. ``again``: an earlier Nexus process may have started this turn there.
        """
        agent_id, machine, key = turn.agent_id, self._machines.get(place), _identity(turn)
        work = _Work(turn, asyncio.current_task(), self._clock.now_epoch())
        running, name = (self._calls, turn.turn_id) if turn.stateless else (self._turns, agent_id)
        result = chosen = None
        try:
            if again:
                running[name] = work
                profile, folder, _ = await asyncio.to_thread(self._read_agent, agent_id)
                try:
                    result = await machine.turn(key, None, "")
                    began = None if turn.stateless else await asyncio.to_thread(self._began, turn)
                    chosen, harness = (began.native_session_id, began.harness) if began else (None, profile.harness)
                except OktoNexusError as error:
                    if error.code != ErrorCode.NOT_FOUND:
                        raise
            if result is None:
                async with self._opening.setdefault(agent_id, asyncio.Lock()):
                    if not turn.stateless and agent_id in machine.running():
                        return None
                    launch, record, machine = await self._prepare(agent_id, None if turn.stateless else "last", turn=True,
                                                                  files=files, place=place)
                    running[name] = work
                # The harness can be another one since the wait for the conversation.
                chosen, folder, harness = launch.session, launch.folder, launch.harness
                result = await machine.turn(key, launch, prompt if record is None else before_prompt(record, prompt))
        finally:
            # A harness on another computer goes on when Nexus stops, and it can still read the file.
            if chosen is not None and (place is None or not work.task.cancelling()):
                await self._drop_record(machine, agent_id)
            running.pop(name, None)
        if chosen is not None and "error" not in result:
            await asyncio.to_thread(self._drop_history, chosen)
        if chosen is not None and result["session"] is not None:
            await self._learn(machine, agent_id, harness, folder, chosen, result["session"])
        if "error" not in result:
            await self.confirm(harness, place)
        return result

    def _began(self, turn: ConsoleTurn) -> Any:
        """The conversation of a turn that started before. Its start opened it, and every later one is newer. The agent can
        have another harness by now."""
        with self._factory.unit_of_work(write=False) as uow:
            sessions = self._repository.sessions(uow, turn.agent_id)
        return next((item for item in reversed(sessions) if item.last_opened_at >= (turn.started_at or "")), None)

    def _drop_history(self, conversation: str) -> None:
        """An answer came with it, so the harness has it."""
        with self._factory.unit_of_work() as uow:
            self._repository.drop_history(uow, conversation)

    async def end_turn(self, turn: ConsoleTurn, *, stop: bool = False) -> None:
        """Nexus recorded the end of this turn. Its computer does not have to keep the answer."""
        async def tell(machine, key):
            try:
                if stop:
                    await machine.turn_stop(key)
                await machine.turn_taken(key)
            except OktoNexusError:
                pass  # The Connector removes old answers by itself.

        with self._factory.unit_of_work(write=False) as uow:
            profile = self._repository.profile(uow, turn.agent_id)
        if profile is not None and profile.machine_id is not None and profile.machine_id in self._machines.all():
            self._start(tell(self._machines.get(profile.machine_id), _identity(turn)), "agent-console-taken")

    async def returned(self, turn: ConsoleTurn) -> None:
        """Wait until the computer of this agent is connected."""
        profile, _, _ = await asyncio.to_thread(self._read_agent, turn.agent_id)
        await self._machines.returned(profile.machine_id)

    def on_another_machine(self, agent_id: str) -> str | None:
        with self._factory.unit_of_work(write=False) as uow:
            profile = self._repository.profile(uow, agent_id)
        return profile.machine_id if profile is not None else None

    async def shutdown(self) -> None:
        tasks = [*self._tasks, *self._lookups.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
