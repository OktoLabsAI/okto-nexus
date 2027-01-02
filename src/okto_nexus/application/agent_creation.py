"""Canonical operator agent creation, reusable inside an existing transaction."""
import asyncio
from dataclasses import dataclass
from typing import Any

from nexus_connector_core.console.harness import HARNESS_LABELS, PERMISSION_MODES

from .agent_guard_carry import agent_edit
from .capabilities import CapabilityCatalogService
from .list_groups import put_in_group, shown_groups
from ..domain.agent_console import agent_id_from_name
from ..domain.approvals import OPERATOR_AGENT_ID, is_reserved_agent_id
from ..domain.harness_history import NO_HISTORY, validate_history
from ..domain.list_groups import group_name
from ..domain.permissions import validate_permission_flags
from ..domain.routing import normalize_capabilities
from ..domain.tag_selector import reachable
from ..errors import ErrorCode, OktoNexusError


def validate_agent_id(agent_id):
    if not isinstance(agent_id, str) or not 1 <= len(agent_id) <= 128 or not agent_id.strip():
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, 'A nonempty agent ID of at most 128 characters is required.', {})
    if is_reserved_agent_id(agent_id):
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR,
            f"agent_id '{agent_id}' is reserved for the human operator and cannot be created.",
            {'agent_id': agent_id, 'reserved': OPERATOR_AGENT_ID})


def require_available_id(deps, uow, agent_id):
    validate_agent_id(agent_id)
    if deps.repos.agents.get(uow, agent_id) is not None:
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR,
            'agent already exists; use PATCH to update or regenerate-key to rotate its key.', {'agent_id': agent_id})


def create_agent_in_uow(deps, uow, auth, *, agent_id, role=None, capabilities=None,
                        metadata=None, color=None, avatar=None, group=None, permissions=None, preset_id=None):
    """The authenticated operator caller owns authorization and the transaction.

    Creation never adopts an existing identity. The canonical key issuer returns
    plaintext once; managed setup intentionally does not export that material.
    """
    require_available_id(deps, uow, agent_id)
    if isinstance(capabilities, list):
        capabilities = {str(item): True for item in capabilities}
    announced = normalize_capabilities(capabilities)
    if announced:
        CapabilityCatalogService(catalog=deps.repos.capability_catalog).ensure_registered(uow, announced, field='capabilities')
    if permissions is not None:
        permissions = validate_permission_flags(permissions)
    agents = deps.repos.agents
    agent = agents.upsert(uow, agent_id=agent_id, role=role, capabilities=capabilities,
                          metadata=metadata, color=color)
    if avatar is not None:
        agents.set_avatar(uow, agent_id=agent.agent_id, avatar=avatar)
    if group is not None:
        put_in_group(agents, uow, [agent.agent_id], group)
    if permissions is not None or preset_id is not None:
        agents.set_permissions(uow, agent_id=agent.agent_id, permissions=permissions, preset_id=preset_id)
    plaintext = auth.issue_key(uow, agent_id=agent.agent_id)
    return agents.get(uow, agent.agent_id), plaintext


#: So a mistake of an agent cannot fill Nexus.
MAX_CREATED = 10
#: The computer of Nexus, for an agent that can live on another one.
NEXUS_COMPUTER = "nexus"
#: From the least freedom to the most. ``None`` is what the person chose in the harness itself.
_LADDER = ("plan", "manual", None, "acceptEdits", "auto")


def freedom(harness: str, mode: str | None) -> int:
    """What the harness may do on the computer without a question. One without modes, such as Pi, never asks."""
    return _LADDER.index(mode) if PERMISSION_MODES[harness] else len(_LADDER)


def _denied(message: str, **details) -> OktoNexusError:
    return OktoNexusError(ErrorCode.PERMISSION_DENIED, message, details)


def _inside(folder: str, root: str) -> bool:
    ends = "/" if root.startswith("/") else "/\\"
    root, folder = root.rstrip(ends), folder.rstrip(ends)
    return folder == root or (folder.startswith(root) and folder[len(root)] in ends)


@dataclass(frozen=True)
class _Creator:
    agent: Any
    profile: Any
    #: ``(agent, computer, folder)``: where it may create, also in the folders inside.
    places: list[tuple[Any, str | None, str]]

    @property
    def folder(self) -> str:
        return self.places[0][2]

    def freer(self, harness: str, mode: str | None) -> bool:
        most = len(_LADDER) - 1
        return min(freedom(harness, mode), most) > min(freedom(self.profile.harness, self.profile.permission_mode), most)

    def require_place(self, machine_id: str | None, folder: str | None = None) -> None:
        if not any(machine_id == item and (folder is None or _inside(folder, root)) for _, item, root in self.places):
            raise _denied("The person did not let you work there. Choose a folder that agent_options shows, or a folder inside it.",
                          folders=sorted({root for _, item, root in self.places if item == machine_id}))


class AgentCreation:
    """What an agent can do when the person let it create other agents.

    A new agent gets the same access as its creator: permissions, policies, tags,
    capabilities and guardrail groups. It never gets more freedom, and it cannot create
    agents itself. The creator can change the agents that it created, and no other one.

    The groups in the lists of the person are only names. The creator can set the one of
    each agent that it knows, and it does not learn that others exist.
    """

    def __init__(self, deps, *, auth, console, repository) -> None:
        self._deps, self._auth, self._console, self._repository = deps, auth, console, repository

    def _creator(self, uow, agent_id: str | None) -> _Creator:
        agent = self._deps.repos.agents.get(uow, agent_id) if agent_id else None
        profile = self._repository.profile(uow, agent_id) if agent_id else None
        if agent is None or not agent.is_active or profile is None or not profile.creates_agents:
            raise _denied("The person did not let this agent create other agents.")
        own = profile.folder or self._deps.repos.workspaces.get(uow, profile.workspace_id).root_realpath
        others = [place for place in self._console.places(uow) if place[0].agent_id != agent_id and reachable(agent, place[0])
                  ] if profile.creates_elsewhere else []
        return _Creator(agent, profile, [(agent, profile.machine_id, own), *others])

    def _known(self, uow, agent) -> set[str]:
        """What ``agent_list`` shows to it, and the agents that it created."""
        created = {profile.agent_id for profile, _ in self._repository.profiles(uow) if profile.created_by == agent.agent_id}
        return {other.agent_id for other in self._deps.repos.agents.list(uow) if other.agent_id in created or reachable(agent, other)}

    def _groups(self, uow, agent) -> dict[str, str]:
        known = self._known(uow, agent)
        return shown_groups({agent_id: group for agent_id, group in self._deps.repos.agents.groups(uow).items() if agent_id in known})

    def _read(self, read):
        with self._deps.connection_factory.unit_of_work(write=False) as uow:
            return read(uow)

    def allowed(self, agent_id: str | None) -> bool:
        try:
            self._read(lambda uow: self._creator(uow, agent_id))
        except OktoNexusError as error:
            if error.code != ErrorCode.PERMISSION_DENIED:
                raise
            return False
        return True

    # -- what it can choose ------------------------------------------------

    async def options(self, creator_id: str | None, *, harness: str | None = None) -> dict[str, Any]:
        def read(uow):
            creator = self._creator(uow, creator_id)
            created = [(profile, folder, self._deps.repos.agents.get(uow, profile.agent_id))
                       for profile, folder in self._repository.profiles(uow) if profile.created_by == creator_id]
            return creator, created, self._groups(uow, creator.agent)

        creator, created, group_of = await asyncio.to_thread(self._read, read)
        used = frozenset(machine_id for _, machine_id, _ in creator.places)
        computers, never = [], {}
        for item in await self._console.options(creator.places, harness=harness, only=used):
            offered = []
            for found in item["harnesses"]:
                if creator.freer(found["harness"], self._mode(creator.profile.permission_mode, found["harness"])):
                    never[found["harness"]] = f"{found['label']} is installed, but it never asks before it changes something, and you must ask."
                else:
                    offered.append({name: value for name, value in found.items() if name != "permission_modes"})
            computers.append(item | {"computer_id": item["computer_id"] or NEXUS_COMPUTER, "harnesses": offered})
        groups: dict[str, list[str]] = {}
        for agent_id, group in group_of.items():
            groups.setdefault(group, []).append(agent_id)
        return {"you": self._said(creator.profile, creator.folder, group_of), "computers": computers,
                "groups": [{"group": group, "agents": agents} for group, agents in groups.items()],
                "you_created": [self._said(profile, folder, group_of) | {"name": (agent.metadata or {}).get("display_name") or agent.agent_id}
                                for profile, folder, agent in created if agent is not None],
                "you_can_create": max(0, MAX_CREATED - len(created)),
                "note": "In each computer you can use its folders and every folder inside them."} | ({"not_for_you": never} if never else {})

    @staticmethod
    def _mode(mode: str | None, harness: str) -> str | None:
        return mode if mode in PERMISSION_MODES[harness] else None

    @staticmethod
    def _said(profile, folder: str, group_of: dict[str, str]) -> dict[str, Any]:
        return {"agent_id": profile.agent_id, "harness": profile.harness, "model": profile.model, "thinking": profile.thinking,
                "computer_id": profile.machine_id or NEXUS_COMPUTER, "project_root": folder,
                "group": group_of.get(profile.agent_id)}

    async def _place(self, creator: _Creator, project_root: str | None, computer_id: str | None, *, now: tuple[str | None, str]):
        """``(computer, folder)``. ``now`` is where the agent is without a choice."""
        machine_id = now[0] if not computer_id else None if computer_id == NEXUS_COMPUTER else computer_id
        creator.require_place(machine_id)
        if not project_root:
            if machine_id != now[0]:
                raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Say in project_root which folder of that computer it works in.", {})
            return now
        folder = await self._console.project(project_root, machine_id)
        creator.require_place(machine_id, folder)
        return machine_id, folder

    def _check_harness(self, creator: _Creator, harness: str, mode: str | None) -> None:
        if harness not in HARNESS_LABELS:
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "That harness is not supported.", {"supported": sorted(HARNESS_LABELS)})
        if creator.freer(harness, mode):
            raise _denied(f"{HARNESS_LABELS[harness]} would then do more without a question than you may. Choose another harness."
                          if PERMISSION_MODES[harness] else
                          f"{HARNESS_LABELS[harness]} never asks before it changes something, and you must ask. Choose another harness.")

    # -- creation ----------------------------------------------------------

    async def create(self, creator_id: str | None, *, name: str, instructions: str, harness: str | None = None, model: str | None = None,
                     thinking: str | None = None, project_root: str | None = None, computer_id: str | None = None,
                     group: str | None = None) -> dict[str, Any]:
        """Without a group it gets the one of its creator, because this is how a team appears. An empty text is none."""
        creator = await asyncio.to_thread(self._read, lambda uow: self._creator(uow, creator_id))
        profile = creator.profile
        harness = harness or profile.harness
        self._check_harness(creator, harness, self._mode(profile.permission_mode, harness) if harness in HARNESS_LABELS else None)
        machine_id, folder = await self._place(creator, project_root, computer_id, now=(profile.machine_id, creator.folder))
        like = (harness, machine_id) == (profile.harness, profile.machine_id) and not model
        await self._console.check_choice(harness, machine_id, model=profile.model if like else model, thinking=thinking, chosen=not like)
        if like:
            model, thinking = profile.model, thinking or profile.thinking
        return await asyncio.to_thread(self._create, creator_id, name, folder, group, dict(
            harness=harness, machine_id=machine_id, model=model or None, thinking=thinking or None, instructions=instructions))

    def _create(self, creator_id: str, name: str, folder: str, group: str | None, definition: dict[str, Any]) -> dict[str, Any]:
        deps, repos = self._deps, self._deps.repos
        with deps.connection_factory.unit_of_work() as uow:
            creator = self._creator(uow, creator_id)  # The person can have changed it in the meantime.
            creator.require_place(definition["machine_id"], folder)
            if self._repository.created_by(uow, creator_id) >= MAX_CREATED:
                raise OktoNexusError(ErrorCode.CONFLICT, f"You already created {MAX_CREATED} agents. Use one of them, or ask the "
                                     "person to delete one.", {"limit": MAX_CREATED})
            mode = self._mode(creator.profile.permission_mode, definition["harness"])
            self._check_harness(creator, definition["harness"], mode)
            agent, agent_id = creator.agent, self._console.available_id(uow, name)
            create_agent_in_uow(deps, uow, self._auth, agent_id=agent_id, role=agent.role, capabilities=agent.capabilities,
                                metadata={"display_name": str(name).strip()}, permissions=agent.permissions, preset_id=agent.preset_id)
            if agent.tags:
                repos.agents.set_tags(uow, agent_id=agent_id, tags=agent.tags)
            if agent.comm_scope:
                repos.agents.set_comm_scope(uow, agent_id=agent_id, comm_scope=agent.comm_scope)
            repos.policy_bindings.replace(uow, agent_id=agent_id, bindings=repos.policy_bindings.list_for_agent(uow, agent_id=creator_id))
            for checked in repos.agent_groups.list(uow):
                if repos.agent_groups.get_member(uow, group_id=checked.group_id, agent_id=creator_id) is not None:
                    repos.agent_groups.add_member(uow, group_id=checked.group_id, agent_id=agent_id)
            profile = self._console.save(uow, agent_id=agent_id, project_root=folder, permission_mode=mode, answers_messages=True,
                                         accepts_calls=True, created_by=creator_id, **definition)
            group_of = self._put(uow, agent, [agent_id], repos.agents.groups(uow).get(creator_id) if group is None else group)
        return self._said(profile, folder, group_of)

    # -- changes -----------------------------------------------------------

    def _created(self, uow, creator_id: str | None, agent_id: str):
        creator, agent = self._creator(uow, creator_id), self._deps.repos.agents.get(uow, agent_id)
        profile = self._repository.profile(uow, agent_id)
        if agent is None or profile is None or profile.created_by != creator_id:
            raise _denied("You can change only the agents that you created. agent_options shows them in you_created.")
        folder = profile.folder or self._deps.repos.workspaces.get(uow, profile.workspace_id).root_realpath
        if creator.freer(profile.harness, profile.permission_mode):
            raise _denied("The person gave this agent more freedom than you have, so only the person can change it.")
        creator.require_place(profile.machine_id, folder)
        return creator, agent, profile, folder

    async def change(self, creator_id: str | None, agent_id: str, *, name: str | None = None, instructions: str | None = None,
                     harness: str | None = None, model: str | None = None, thinking: str | None = None,
                     project_root: str | None = None, computer_id: str | None = None, history: str | None = None,
                     group: str | None = None) -> dict[str, Any]:
        """``None`` keeps a value. An empty model or thinking level is the default of the harness, and an empty group is none.
        ``history`` counts only with another harness."""
        history = validate_history(history) or NO_HISTORY
        if all(item is None for item in (name, instructions, harness, model, thinking, project_root, computer_id, group)):
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Send at least one value that changes.", {})
        group_name(group)  # A wrong name must not end a terminal first.
        if all(item is None for item in (name, instructions, harness, model, thinking, project_root, computer_id)):
            return await asyncio.to_thread(self._label, creator_id, agent_id, group)
        creator, _, profile, folder = await asyncio.to_thread(self._read, lambda uow: self._created(uow, creator_id, agent_id))
        harness = harness or profile.harness
        self._check_harness(creator, harness, self._mode(profile.permission_mode, harness) if harness in HARNESS_LABELS else None)
        machine_id, folder = await self._place(creator, project_root, computer_id, now=(profile.machine_id, folder))
        moves = machine_id != profile.machine_id
        same = model is None and not moves and harness == profile.harness  # The model stays.
        model = profile.model if same else model
        if not same or thinking:
            await self._console.check_choice(harness, machine_id, model=model, thinking=thinking, chosen=not same)
        if same and thinking is None:
            thinking = profile.thinking
        return await self._console.change(agent_id, lambda: asyncio.to_thread(
            self._change, creator_id, agent_id, name, instructions, folder, group, dict(
                harness=harness, machine_id=machine_id, model=model or None, thinking=thinking or None, history=history)),
            harness=harness, machine_id=machine_id, history=history)

    def _change(self, creator_id: str, agent_id: str, name, instructions, folder: str, group: str | None,
                definition: dict[str, Any]) -> dict[str, Any]:
        with self._deps.connection_factory.unit_of_work() as uow:
            creator, agent, profile, _ = self._created(uow, creator_id, agent_id)
            creator.require_place(definition["machine_id"], folder)
            mode = self._mode(profile.permission_mode, definition["harness"])
            self._check_harness(creator, definition["harness"], mode)
            if name is not None:
                agent_id_from_name(name)
                with agent_edit(uow, agent_id):
                    self._deps.repos.agents.upsert(uow, agent_id=agent_id, metadata={**(agent.metadata or {}), "display_name": name.strip()})
            saved = self._console.save(
                uow, agent_id=agent_id, project_root=folder, permission_mode=mode, answers_messages=profile.answers_messages,
                accepts_calls=profile.accepts_calls, nexus_tools=profile.nexus_tools, creates_agents=profile.creates_agents,
                creates_elsewhere=profile.creates_elsewhere, created_by=profile.created_by,
                instructions=profile.instructions if instructions is None else instructions, **definition)
            group_of = self._put(uow, creator.agent, [] if group is None else [agent_id], group)
        return self._said(saved, folder, group_of)

    # -- groups ------------------------------------------------------------

    def _label(self, creator_id: str | None, agent_id: str, group: str) -> dict[str, Any]:
        """It needs no folder and no computer, so it also works while they are away."""
        with self._deps.connection_factory.unit_of_work() as uow:
            creator, _, profile, folder = self._created(uow, creator_id, agent_id)
            return self._said(profile, folder, self._put(uow, creator.agent, [agent_id], group))

    def _put(self, uow, caller, agent_ids: list[str], group: str | None) -> dict[str, str]:
        """The group of each agent that the caller knows, after the change."""
        if agent_ids:
            put_in_group(self._deps.repos.agents, uow, agent_ids, group, known=self._known(uow, caller))
        return self._groups(uow, caller)

    def put(self, creator_id: str | None, agent_ids: list[str], group: str | None) -> dict[str, Any]:
        """Only the label of these agents, for all or for none of them. So their freedom and their folders do not matter."""
        with self._deps.connection_factory.unit_of_work() as uow:
            group_of = self._put(uow, self._creator(uow, creator_id).agent, agent_ids, group)
        return {"agent_ids": list(dict.fromkeys(agent_ids)), "group": group_of.get(agent_ids[0])}
