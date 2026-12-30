"""Canonical operator agent creation, reusable inside an existing transaction."""
from nexus_connector_core.console.harness import HARNESS_LABELS, PERMISSION_MODES

from .capabilities import CapabilityCatalogService
from ..domain.approvals import OPERATOR_AGENT_ID, is_reserved_agent_id
from ..domain.permissions import validate_permission_flags
from ..domain.routing import normalize_capabilities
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
                        metadata=None, color=None, avatar=None, permissions=None, preset_id=None):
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
    if permissions is not None or preset_id is not None:
        agents.set_permissions(uow, agent_id=agent.agent_id, permissions=permissions, preset_id=preset_id)
    plaintext = auth.issue_key(uow, agent_id=agent.agent_id)
    return agents.get(uow, agent.agent_id), plaintext


#: So a mistake of an agent cannot fill Nexus.
MAX_CREATED = 10


def create_by_agent(deps, uow, auth, console, repository, *, creator_id, name, instructions, harness=None, model=None, thinking=None):
    """An agent creates another one, when the person let it.

    The new agent works in the same folder of the same computer and gets the same access
    as its creator: permissions, policies, tags, capabilities and groups. It never gets
    more freedom, and it cannot create agents itself.
    """
    repos = deps.repos
    creator, profile = repos.agents.get(uow, creator_id), repository.profile(uow, creator_id)
    if creator is None or not creator.is_active or profile is None or not profile.creates_agents:
        raise OktoNexusError(ErrorCode.PERMISSION_DENIED, "The person did not let this agent create other agents.", {})
    if repository.created_by(uow, creator_id) >= MAX_CREATED:
        raise OktoNexusError(ErrorCode.CONFLICT, f"You already created {MAX_CREATED} agents. Use one of them, or ask the "
                             "person to delete one.", {"limit": MAX_CREATED})
    harness = harness or profile.harness
    if harness not in HARNESS_LABELS:
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "That harness is not supported.", {"supported": sorted(HARNESS_LABELS)})
    if PERMISSION_MODES[profile.harness] and not PERMISSION_MODES[harness] and profile.permission_mode != "auto":
        raise OktoNexusError(ErrorCode.PERMISSION_DENIED, f"{HARNESS_LABELS[harness]} never asks before it changes something, "
                             "and you must ask. Choose another harness.", {})
    mode = profile.permission_mode if profile.permission_mode in PERMISSION_MODES[harness] else None
    agent_id = console.available_id(uow, name)
    create_agent_in_uow(deps, uow, auth, agent_id=agent_id, role=creator.role, capabilities=creator.capabilities,
                        metadata={"display_name": str(name).strip()}, permissions=creator.permissions, preset_id=creator.preset_id)
    if creator.tags:
        repos.agents.set_tags(uow, agent_id=agent_id, tags=creator.tags)
    if creator.comm_scope:
        repos.agents.set_comm_scope(uow, agent_id=agent_id, comm_scope=creator.comm_scope)
    repos.policy_bindings.replace(uow, agent_id=agent_id, bindings=repos.policy_bindings.list_for_agent(uow, agent_id=creator_id))
    for group in repos.agent_groups.list(uow):
        if repos.agent_groups.get_member(uow, group_id=group.group_id, agent_id=creator_id) is not None:
            repos.agent_groups.add_member(uow, group_id=group.group_id, agent_id=agent_id)
    folder = profile.folder or repos.workspaces.get(uow, profile.workspace_id).root_realpath
    same = harness == profile.harness
    console.save(uow, agent_id=agent_id, harness=harness, project_root=folder, machine_id=profile.machine_id,
                 model=model or (profile.model if same else None), thinking=thinking or (profile.thinking if same else None),
                 instructions=instructions, permission_mode=mode, answers_messages=True, accepts_calls=True, created_by=creator_id)
    return agent_id
