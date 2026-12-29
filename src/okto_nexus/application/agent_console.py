"""Create persistent agents and open them in the harness's own terminal."""

from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import asdict, dataclass
from typing import Any

from ..domain.agent_console import (
    HARNESS_LABELS,
    PERMISSION_MODES,
    ConsoleProfile,
    agent_id_from_name,
    harness_arguments,
    validate_harness,
    validate_instructions,
    validate_model,
    validate_permission_mode,
    validate_size,
)
from ..domain.ids import resolve_realpath, resolve_workspace_id
from ..errors import ErrorCode, OktoNexusError
from .ports import AgentConsoleRepository, Clock, ConsoleTerminals, HarnessLocator


@dataclass(frozen=True)
class ConsoleLaunch:
    agent_id: str
    native_session_id: str
    command: tuple[str, ...]
    directory: str


class AgentConsoleService:
    def __init__(self, *, factory, repository: AgentConsoleRepository, agents, workspaces,
                 harnesses: HarnessLocator, terminals: ConsoleTerminals, clock: Clock) -> None:
        self._factory = factory
        self._repository = repository
        self._agents = agents
        self._workspaces = workspaces
        self._harnesses = harnesses
        self._terminals = terminals
        self._clock = clock
        self._opening: dict[str, asyncio.Lock] = {}

    # -- configuration ---------------------------------------------------

    def harnesses(self) -> list[dict[str, Any]]:
        return [{"id": harness, "label": label,
                 "available": self._harnesses.executable(harness) is not None,
                 "permission_modes": list(PERMISSION_MODES[harness])}
                for harness, label in HARNESS_LABELS.items()]

    def describe(self) -> list[dict[str, Any]]:
        with self._factory.unit_of_work(write=False) as uow:
            result = []
            for profile, project in self._repository.profiles(uow):
                agent = self._agents.get(uow, profile.agent_id)
                if agent is None:
                    continue
                sessions = self._repository.sessions(uow, profile.agent_id)
                result.append(asdict(profile) | {
                    "name": (agent.metadata or {}).get("display_name") or agent.agent_id,
                    "active": agent.is_active,
                    "color": agent.color,
                    "harness_label": HARNESS_LABELS.get(profile.harness, profile.harness),
                    "project": project,
                    "conversations": [{"id": s.native_session_id, "created_at": s.created_at,
                                       "last_opened_at": s.last_opened_at} for s in sessions
                                      if self._harnesses.has_history(s.harness, s.native_session_id, project)],
                })
        for item in result:
            item["open_conversation"] = self._terminals.current(item["agent_id"])
        return result

    def available_id(self, uow, name) -> str:
        base = candidate = agent_id_from_name(name)
        number = 2
        while self._agents.get(uow, candidate) is not None or candidate == "operator":
            candidate = f"{base}-{number}"
            number += 1
        return candidate

    def save(self, uow, *, agent_id, harness, project_root, model=None, instructions=None,
             permission_mode=None) -> ConsoleProfile:
        """Store the definition. The caller owns authorization and the transaction."""
        harness = validate_harness(harness)
        profile_fields = dict(model=validate_model(model), instructions=validate_instructions(instructions),
                              permission_mode=validate_permission_mode(harness, permission_mode))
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
        return profile

    # -- terminal --------------------------------------------------------

    def _prepare(self, agent_id: str, conversation: str) -> ConsoleLaunch:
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
            # A conversation belongs to one harness and one folder.
            sessions = [s for s in self._repository.sessions(uow, agent_id)
                        if (s.harness, s.workspace_id) == (profile.harness, profile.workspace_id)]
            if conversation == "new":
                native = None
            elif conversation == "last":
                native = sessions[0].native_session_id if sessions else None
            else:
                native = next((s.native_session_id for s in sessions if s.native_session_id == conversation), None)
                if native is None:
                    raise OktoNexusError(ErrorCode.NOT_FOUND, "That conversation is not available for this agent.", {})
            if conversation == "new" and sessions and not self._harnesses.has_history(
                    profile.harness, sessions[0].native_session_id, folder):
                native = sessions[0].native_session_id  # The last one is still empty.
            if native is None:
                native = str(uuid.uuid4())
                self._repository.add_session(uow, native_session_id=native, profile=profile, now=now)
            else:
                self._repository.touch_session(uow, native, now)
        # A harness writes its history only after the first message.
        resume = self._harnesses.has_history(profile.harness, native, folder)
        return ConsoleLaunch(agent_id, native,
                             (executable, *harness_arguments(profile, native, resume=resume)), folder)

    async def open(self, agent_id: str, *, conversation: str = "last", columns: int = 100, rows: int = 30) -> str:
        """Start the terminal, or keep the one already running for this conversation."""
        columns, rows = validate_size(columns, rows)
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            running = self._terminals.current(agent_id)
            if running is not None and conversation in ("last", running):
                return running
            launch = await asyncio.to_thread(self._prepare, agent_id, conversation)
            if running is not None:
                await self._terminals.close(agent_id)
            await self._terminals.start(agent_id, launch.native_session_id, command=launch.command,
                                        directory=launch.directory, columns=columns, rows=rows)
            return launch.native_session_id

    async def close(self, agent_id: str) -> bool:
        async with self._opening.setdefault(agent_id, asyncio.Lock()):
            return await self._terminals.close(agent_id)

    def attach(self, agent_id: str):
        return self._terminals.attach(agent_id)

    async def shutdown(self) -> None:
        await self._terminals.shutdown()
