"""Create persistent agents and open them in the harness's own terminal."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from ..domain.agent_activity import (
    IDLE,
    OFF,
    OPEN,
    WORKING,
    first_line,
    notice_handoff,
    terminal_state,
    typed_request,
)
from ..domain.agent_console import (
    HARNESS_LABELS,
    MAX_TURNS_PER_WINDOW,
    PERMISSION_MODES,
    TESTED_VERSIONS,
    TURN_WINDOW_SECONDS,
    WITH_COMPANION,
    ConsoleProfile,
    ConsoleTurn,
    agent_id_from_name,
    harness_arguments,
    harness_models,
    model_questions,
    validate_harness,
    validate_instructions,
    validate_model,
    validate_permission_mode,
    validate_size,
    validate_thinking,
)
from ..domain.approvals import OPERATOR_AGENT_ID
from ..domain.base import iso_plus
from ..domain.handoff import work_text
from ..domain.harness_sessions import HarnessSession
from ..domain.ids import resolve_realpath, resolve_workspace_id
from ..errors import ErrorCode, OktoNexusError
from .agent_console_keys import ConsoleKeys
from .ports import (
    AgentConsoleRepository,
    Clock,
    ConsoleInboxes,
    ConsoleReports,
    ConsoleTerminals,
    HarnessLocator,
    HarnessQuestions,
    HarnessSessions,
)

_CHECK_SECONDS = 1.0


@dataclass(frozen=True)
class ConsoleLaunch:
    agent_id: str
    native_session_id: str | None
    command: tuple[str, ...]
    directory: str
    harness: str
    environment: dict[str, str]
    key: str | None = None


@dataclass(frozen=True)
class _Work:
    """One answer that runs without a terminal."""

    turn: ConsoleTurn
    task: asyncio.Task
    since: float


def _iso(epoch: float | None) -> str | None:
    return None if not epoch else datetime.fromtimestamp(epoch, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class AgentConsoleService:
    def __init__(self, *, factory, repository: AgentConsoleRepository, agents, workspaces,
                 harnesses: HarnessLocator, terminals: ConsoleTerminals, reports: ConsoleReports,
                 inboxes: ConsoleInboxes, questions: HarnessQuestions, stored: HarnessSessions, keys: ConsoleKeys,
                 mcp_url: str | None, clock: Clock, uploads: Callable[[str], str]) -> None:
        self._factory = factory
        self._repository = repository
        self._agents = agents
        self._workspaces = workspaces
        self._harnesses = harnesses
        self._terminals = terminals
        self._reports = reports
        self._inboxes = inboxes
        self._questions = questions
        self._stored = stored
        self._keys = keys
        self._mcp_url = mcp_url
        self._uploads = uploads
        self._clock = clock
        self._free = lambda: None
        self._opening: dict[str, asyncio.Lock] = {}
        self._turns: dict[str, _Work] = {}
        # Separate sessions by turn. They never hold the conversation of the agent.
        self._calls: dict[int, _Work] = {}
        # The last message that entered each open terminal, and when.
        self._entered: dict[str, tuple[ConsoleTurn, float]] = {}
        # Open terminals that can receive a message. Other threads read it.
        self._live: frozenset[str] = frozenset()
        self._versions: dict[str, str | None] = {}
        self._lookup: asyncio.Task | None = None
        self._checks: set[asyncio.Task] = set()

    # -- configuration ---------------------------------------------------

    def look_up_versions(self) -> None:
        """Ask the harnesses without a wait. The next list has the result."""
        def read():
            self._versions = {harness: self._harnesses.version(harness) for harness in HARNESS_LABELS}

        if self._lookup is None or self._lookup.done():
            self._lookup = asyncio.create_task(asyncio.to_thread(read), name="agent-console-versions")

    def _unconfirmed(self, harness: str, version: str | None) -> bool:
        if version is None or version in TESTED_VERSIONS[harness]:
            return False
        with self._factory.unit_of_work(write=False) as uow:
            return (harness, version) not in self._repository.confirmed_versions(uow)

    async def confirm(self, harness: str) -> None:
        """This version did its work here, so the page needs no note about it."""
        def write():
            version = self._harnesses.version(harness)
            if self._unconfirmed(harness, version):
                with self._factory.unit_of_work() as uow:
                    self._repository.confirm_version(uow, harness=harness, version=version, now=self._clock.now_iso())

        await asyncio.to_thread(write)

    async def _confirm_terminal(self, launch: ConsoleLaunch) -> None:
        """A harness that reports its conversation accepted what Nexus gave it."""
        while self._terminals.current(launch.agent_id) == launch.native_session_id:
            report = self._reports.read(launch.agent_id)
            if report is not None:
                if os.path.realpath(report[1]) == launch.directory:
                    await asyncio.to_thread(self._learn, launch, report[0])
                return await self.confirm(launch.harness)
            await asyncio.sleep(_CHECK_SECONDS)

    async def learned(self, launch: ConsoleLaunch, identity: str | None) -> None:
        """The harness gave this identity to the conversation of an answer."""
        if identity is not None and launch.native_session_id is not None:
            await asyncio.to_thread(self._learn, launch, identity)

    def _learn(self, launch: ConsoleLaunch, identity: str) -> None:
        with self._factory.unit_of_work() as uow:
            self._adopt(uow, launch.harness, launch.native_session_id, identity)

    def _adopt(self, uow, harness: str, chosen: str | None, identity: str) -> None:
        """Nexus names a new conversation before it starts. Some harnesses then give it their own name."""
        if harness in WITH_COMPANION and chosen != identity:
            owners = self._repository.session_owners(uow)
            if chosen in owners and identity not in owners and not self._harnesses.has_history(harness, chosen, ""):
                self._repository.renew_session(uow, chosen, identity=identity, now=self._clock.now_iso())

    def harnesses(self) -> list[dict[str, Any]]:
        return [{"id": harness, "label": label,
                 "available": self._harnesses.executable(harness) is not None,
                 "version": self._versions.get(harness),
                 "unconfirmed": self._unconfirmed(harness, self._versions.get(harness)),
                 "permission_modes": list(PERMISSION_MODES[harness])}
                for harness, label in HARNESS_LABELS.items()]

    async def models(self, harness: str) -> dict[str, Any]:
        """What the installed harness offers now, for this person's account."""
        harness = validate_harness(harness)
        executable = await asyncio.to_thread(self._harnesses.executable, harness)
        if executable is None:
            raise OktoNexusError(ErrorCode.CONFLICT, f"{HARNESS_LABELS[harness]} was not found on this machine.", {})
        arguments, requests = model_questions(harness)
        # The companion is only for an agent. A question goes to the program itself.
        answers = await self._questions.ask(command=(executable, *arguments), requests=requests)
        try:
            return harness_models(harness, answers)
        except (KeyError, TypeError, AttributeError) as error:
            raise OktoNexusError(ErrorCode.CONFLICT, f"{HARNESS_LABELS[harness]} did not list its models.", {}) from error

    def describe(self) -> list[dict[str, Any]]:
        with self._factory.unit_of_work(write=False) as uow:
            result, avatars = [], self._agents.avatars(uow)
            for profile, project in self._repository.profiles(uow):
                agent = self._agents.get(uow, profile.agent_id)
                if agent is None:
                    continue
                sessions = self._repository.sessions(uow, profile.agent_id)
                result.append(asdict(profile) | {
                    "name": (agent.metadata or {}).get("display_name") or agent.agent_id,
                    "active": agent.is_active,
                    "color": agent.color,
                    "avatar": avatars.get(agent.agent_id),
                    "harness_label": HARNESS_LABELS.get(profile.harness, profile.harness),
                    "project": project,
                    "conversations": [{"id": s.native_session_id, "created_at": s.created_at,
                                       "last_opened_at": s.last_opened_at} for s in sessions
                                      if self._kept(s, project)],
                })
            counts = self._repository.turn_counts(uow, since=iso_plus(self._clock.now_iso(), -TURN_WINDOW_SECONDS))
            for item in result:
                item["activity"] = self._activity(uow, item["agent_id"])
        for item in result:
            waiting, recent = counts.get(item["agent_id"], (0, 0))
            item.update(open_conversation=self._current(item["agent_id"]),
                        answering=item["agent_id"] in self._turns, waiting_messages=waiting,
                        calls=sum(work.turn.agent_id == item["agent_id"] for work in list(self._calls.values())),
                        answers_paused=waiting > 0 and recent >= MAX_TURNS_PER_WINDOW)
        return result

    def _activity(self, uow, agent_id: str) -> dict[str, Any]:
        """The state of the conversation, and what every session of the agent works on."""
        def task(turn, since, *, separate=False):
            handoff = notice_handoff(turn.body)
            text = work_text(self._repository.handoff_payload(uow, handoff), 2000) if handoff else turn.body
            return {"text": first_line(text), "from": turn.sender_id, "separate": separate, "since": _iso(since)}

        state, since, tasks = OFF, None, []
        work, signals = self._turns.get(agent_id), self._terminals.signals(agent_id)
        if work is not None:
            state, since, tasks = WORKING, work.since, [task(work.turn, work.since)]
        elif signals is not None:
            entered, told = self._entered.get(agent_id), self._reports.state(agent_id)
            reports = ([told] if told else []) + ([(WORKING, entered[1])] if entered else [])
            state, since = terminal_state(reports, output_at=signals[0], input_at=signals[1], now=self._clock.now_epoch())
            typed = self._reports.request(agent_id)
            if state in (IDLE, OPEN):
                pass
            elif entered and (typed is None or entered[1] >= typed[1]):
                tasks = [task(*entered)]
            else:
                tasks = [{"text": typed_request(typed[0]) if typed else None, "from": OPERATOR_AGENT_ID,
                          "separate": False, "since": _iso(typed[1] if typed else since)}]
        tasks += [task(item.turn, item.since, separate=True) for item in list(self._calls.values())
                  if item.turn.agent_id == agent_id]
        return {"state": state, "since": _iso(since), "tasks": tasks}

    def harness_names(self, uow) -> dict[str, str]:
        """The harness of every persistent agent, for the lists that show all agents."""
        return {profile.agent_id: profile.harness for profile, _ in self._repository.profiles(uow)}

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

    def save(self, uow, *, agent_id, harness, project_root, model=None, instructions=None,
             permission_mode=None, answers_messages=False, nexus_tools=True, thinking=None,
             accepts_calls=False) -> ConsoleProfile:
        """Store the definition. The caller owns authorization and the transaction."""
        harness = validate_harness(harness)
        profile_fields = dict(model=validate_model(model), instructions=validate_instructions(instructions),
                              permission_mode=validate_permission_mode(harness, permission_mode),
                              thinking=validate_thinking(thinking),
                              answers_messages=bool(answers_messages), nexus_tools=bool(nexus_tools),
                              accepts_calls=bool(accepts_calls))
        folder = os.path.expanduser(str(project_root or "").strip())
        if not os.path.isabs(folder):
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Enter the full path of the project folder.", {})
        if not os.path.isdir(folder):
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "The project folder does not exist.", {})
        folder = resolve_realpath(folder)
        now = self._clock.now_iso()
        workspace = self._workspaces.upsert(uow, workspace_id=resolve_workspace_id(folder), display_name=None,
                                            root_realpath=folder, last_seen_at=now)
        profile = ConsoleProfile(agent_id=agent_id, workspace_id=workspace.workspace_id, harness=harness,
                                 **profile_fields)
        self._repository.save_profile(uow, profile, now)
        if not profile.answers_messages:
            self._repository.drop_waiting_turns(uow, agent_id)
        return profile

    # -- sessions that Nexus did not start --------------------------------

    def sessions(self, harness: str) -> dict[str, Any]:
        """What the person can continue here. The conversations of the agents are not part of it."""
        harness = validate_harness(harness)
        with self._factory.unit_of_work(write=False) as uow:
            taken = set(self._repository.session_owners(uow))
        taken |= {self._current(agent_id) for agent_id in self._terminals.running()}
        found, more = self._stored.recent(harness)
        opened = self._stored.open_now(harness)
        return {"more": more, "sessions": [
            {"id": session.session_id, "folder": session.folder, "name": session.name, "request": session.request,
             "model": session.model, "thinking": session.thinking, "permission_mode": session.permission_mode,
             "used_at": used, "open": None if opened is None else session.session_id in opened}
            for session, used in found if session.session_id not in taken]}

    def session(self, harness: str, session_id: str, *, copy: bool) -> HarnessSession:
        harness = validate_harness(harness)
        found = self._stored.find(harness, session_id)
        if found is None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "That session is not available any more. Choose another one.", {})
        # Two terminals on one session would split its history.
        if not copy and found.session_id in (self._stored.open_now(harness) or ()):
            raise OktoNexusError(ErrorCode.CONFLICT, "This session is open in another terminal. Close it there, or "
                                 "continue in a copy." + (" Codex also keeps a session for some time after its terminal "
                                                          "closed." if harness == "codex" else ""), {"open": True})
        return found

    def join(self, uow, profile: ConsoleProfile, session: HarnessSession, *, copy: bool) -> None:
        """The first conversation of a new agent. The caller owns the transaction."""
        now = self._clock.now_iso()
        if copy:
            return self._repository.add_session(uow, native_session_id=str(uuid.uuid4()), profile=profile, now=now,
                                                copied_from=session.session_id)
        if session.session_id in self._repository.session_owners(uow):
            raise OktoNexusError(ErrorCode.CONFLICT, "Another agent already has this session. Open that agent, or "
                                 "continue in a copy.", {})
        self._repository.add_session(uow, native_session_id=session.session_id, profile=profile, now=now)

    def _kept(self, session, folder: str) -> bool:
        """The harness has the conversation, or can still copy it."""
        return any(self._harnesses.has_history(session.harness, item, folder)
                   for item in (session.native_session_id, session.copied_from) if item)

    # -- terminal --------------------------------------------------------

    def _prepare(self, agent_id: str, conversation: str | None, *, turn: bool = False, files: tuple[str, ...] = ()) -> ConsoleLaunch:
        """``conversation=None`` is a request that the harness does not keep."""
        now = self._clock.now_iso()
        with self._factory.unit_of_work() as uow:
            agent = self._agents.get(uow, agent_id)
            profile = self._repository.profile(uow, agent_id)
            if agent is None or profile is None:
                raise OktoNexusError(ErrorCode.NOT_FOUND, "This agent has no console.", {})
            if not agent.is_active:
                raise OktoNexusError(ErrorCode.CONFLICT, "Activate the agent before you open its console.", {})
            folder = self._workspaces.get(uow, profile.workspace_id).root_realpath
            if not folder or not os.path.isdir(folder):
                raise OktoNexusError(ErrorCode.CONFLICT, "The project folder of this agent is unavailable.", {})
            executable = self._harnesses.executable(profile.harness)
            if executable is None:
                raise OktoNexusError(ErrorCode.CONFLICT,
                    f"{HARNESS_LABELS[profile.harness]} was not found on this machine. Install it and try again.", {})
            if conversation is None:
                return self._launch(profile, None, executable, folder, turn=turn, files=files)
            # The person may have started another conversation inside the harness.
            report = self._reports.read(agent_id)
            if report is not None and os.path.realpath(report[1]) == folder:
                opened = next(iter(self._repository.sessions(uow, agent_id)), None)
                if opened is not None and opened.harness == profile.harness:
                    self._adopt(uow, profile.harness, opened.native_session_id, report[0])
                self._repository.report_session(uow, native_session_id=report[0], profile=profile, at=report[2])
            # A conversation belongs to one harness and one folder.
            sessions = [s for s in self._repository.sessions(uow, agent_id)
                        if (s.harness, s.workspace_id) == (profile.harness, profile.workspace_id)]
            last = sessions[0] if sessions else None
            if conversation == "new":  # The last one is used when it is still empty.
                chosen = last if last is not None and not self._kept(last, folder) else None
            elif conversation == "last":
                chosen = last
            else:
                chosen = next((s for s in sessions if s.native_session_id == conversation), None)
                if chosen is None:
                    raise OktoNexusError(ErrorCode.NOT_FOUND, "That conversation is not available for this agent.", {})
            if chosen is None:
                native = str(uuid.uuid4())
                self._repository.add_session(uow, native_session_id=native, profile=profile, now=now)
            else:
                native = chosen.native_session_id
                self._repository.touch_session(uow, native, now)
            # A harness writes its history, and also a copy, only after the first message.
            resume = self._harnesses.has_history(profile.harness, native, folder)
            if not resume and self._harnesses.spent(profile.harness, native):
                # It wrote only a mark of its own. It can neither resume that nor start with this identity again.
                spent, native = native, str(uuid.uuid4())
                self._repository.renew_session(uow, spent, identity=native, now=now)
        copied_from = chosen.copied_from if chosen is not None and not resume and self._kept(chosen, folder) else None
        self._reports.forget(agent_id)
        return self._launch(profile, native, executable, folder, resume=resume, copied_from=copied_from, turn=turn,
                            files=files)

    def _launch(self, profile, native, executable, folder, *, resume=False, copied_from=None, turn=False, files=()) -> ConsoleLaunch:
        tools = profile.nexus_tools and self._mcp_url is not None
        arguments = harness_arguments(profile, native, resume=resume, copied_from=copied_from, turn=turn, tools=tools,
                                      extension=self._harnesses.extension(profile.harness),
                                      # What the person attaches in this project, also while the terminal is open.
                                      readable=(self._uploads(profile.workspace_id), *files))
        environment = {} if turn else {"OKTO_CONSOLE_SESSION": self._reports.prepare(profile.agent_id)}
        if profile.harness in WITH_COMPANION and native is not None:
            environment["OKTO_CONSOLE_FOLDER"] = self._reports.folder(profile.agent_id)
        key = self._keys.issue(profile.agent_id) if tools else None
        if key is not None:
            environment |= {"OKTO_CONSOLE_URL": self._mcp_url, "OKTO_CONSOLE_KEY": key}
            if not turn:
                environment |= self._inboxes.prepare(profile.agent_id)
        return ConsoleLaunch(profile.agent_id, native, (*self._harnesses.command(profile.harness, executable), *arguments),
                             folder, profile.harness, environment, key)

    def _current(self, agent_id: str) -> str | None:
        """The conversation in the live terminal. The person can change it there."""
        opened = self._terminals.current(agent_id)
        report = self._reports.read(agent_id) if opened is not None else None
        return report[0] if report is not None else opened

    async def open(self, agent_id: str, *, conversation: str = "last", columns: int = 100, rows: int = 30) -> str:
        """Start the terminal, or keep the one already running for this conversation."""
        columns, rows = validate_size(columns, rows)
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            running = self._current(agent_id)
            if running is not None and conversation in ("last", running):
                return running
            if agent_id in self._turns:
                raise OktoNexusError(ErrorCode.CONFLICT, "This agent is answering a message now.", {"answering": True})
            launch = await asyncio.to_thread(self._prepare, agent_id, conversation)

            def ended():
                self._live -= {agent_id}
                self._entered.pop(agent_id, None)
                self._reports.end(agent_id)
                self._inboxes.release(agent_id)
                self._keys.revoke(launch.key)
                self._free()

            try:
                if running is not None:
                    await self._terminals.close(agent_id)
                if launch.key is not None:
                    self._live |= {agent_id}
                await self._terminals.start(agent_id, launch.native_session_id, command=launch.command,
                                            directory=launch.directory, columns=columns, rows=rows,
                                            environment=launch.environment, on_end=ended)
            except BaseException:
                self._live -= {agent_id}
                self._keys.revoke(launch.key)
                raise
            self._free()  # Messages that waited can enter this conversation.
            check = asyncio.create_task(self._confirm_terminal(launch), name="agent-console-check")
            self._checks.add(check)
            check.add_done_callback(self._checks.discard)
            return launch.native_session_id

    async def close(self, agent_id: str) -> bool:
        work = {item.task for item in (*self._turns.values(), *self._calls.values()) if item.turn.agent_id == agent_id}
        for task in work:
            task.cancel()
        if work:
            await asyncio.wait(work)
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            return await self._terminals.close(agent_id) or bool(work)

    # -- messages into an open terminal ----------------------------------

    def live(self) -> frozenset[str]:
        return self._live

    async def deliver(self, turn: ConsoleTurn, text: str) -> bool:
        """``False`` when the harness cannot receive now, for example while it starts."""
        agent_id = turn.agent_id
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            since = self._clock.now_epoch()
            sent = agent_id in self._live and await asyncio.to_thread(self._inboxes.send, agent_id, text)
            if sent and agent_id in self._live:
                self._entered[agent_id] = (turn, since)
            return sent

    # -- answers without a terminal --------------------------------------

    def busy(self) -> tuple[frozenset[str], frozenset[str]]:
        """Agents that run an answer, and agents with an open terminal."""
        return frozenset(self._turns), self._terminals.running()

    def on_free(self, callback) -> None:
        self._free = callback

    async def begin_turn(self, turn, task: asyncio.Task, *, files: tuple[str, ...] = ()) -> ConsoleLaunch | None:
        """Reserve the conversation. ``None`` when a terminal took it first. The harness can read ``files``."""
        async with self._opening.setdefault(turn.agent_id, asyncio.Lock()):
            if not turn.stateless and self._terminals.current(turn.agent_id) is not None:
                return None
            launch = await asyncio.to_thread(self._prepare, turn.agent_id, None if turn.stateless else "last", turn=True,
                                             files=files)
            work = _Work(turn, task, self._clock.now_epoch())
            if turn.stateless:
                self._calls[turn.turn_id] = work
            else:
                self._turns[turn.agent_id] = work
            return launch

    def end_turn(self, turn, launch: ConsoleLaunch | None) -> None:
        if turn.stateless:
            self._calls.pop(turn.turn_id, None)
        else:
            self._turns.pop(turn.agent_id, None)
        if launch is not None:
            self._keys.revoke(launch.key)

    def attach(self, agent_id: str):
        return self._terminals.attach(agent_id)

    async def shutdown(self) -> None:
        for task in self._checks:
            task.cancel()
        await asyncio.gather(*self._checks, *([self._lookup] if self._lookup else []), return_exceptions=True)
        await self._terminals.shutdown()
