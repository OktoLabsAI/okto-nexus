"""Who is in which group, and the one change that makes, renames, moves and dissolves: a name for some agents."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping

from ..domain.approvals import is_reserved_agent_id
from ..domain.list_groups import group_key, group_name
from ..errors import ErrorCode, OktoNexusError
from .ports import AgentRepo, UnitOfWork


def shown_groups(groups: Mapping[str, str]) -> dict[str, str]:
    """The same agents, with one spelling for each group: the one of its first agent here.

    More than one can be stored. An agent that writes the name of a group which it must not know is not told about the
    other spelling, and for the person both are still one group. The earliest spelling is first, so such an agent does
    not change the name of that group.
    """
    spelling: dict[str, str] = {}
    return {agent_id: spelling.setdefault(group_key(name), name) for agent_id, name in groups.items()}


def put_in_group(agents: AgentRepo, uow: UnitOfWork, agent_ids: Iterable[str], name: str | None, *,
                 known: Collection[str] | None = None) -> str | None:
    """Give all these agents the group, or none of them. The answer is the name that they have now.

    A group that another agent has keeps its spelling. When all its agents come along, the new spelling counts, so that
    it can be corrected. ``known`` are the agents that the caller may know, without a value all. Any other one does not
    exist for it, and its group neither.
    """
    wanted, chosen = group_name(name), list(dict.fromkeys(agent_ids))
    if any(map(is_reserved_agent_id, chosen)):
        raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Only an agent can have a group, not the person.", {})
    known = {agent.agent_id for agent in agents.list(uow)} if known is None else known
    missing = sorted(set(chosen) - set(known))
    if missing:
        raise OktoNexusError(ErrorCode.NOT_FOUND, "An agent of the list does not exist.", {"agent_ids": missing})
    if wanted is not None:
        others = (group for agent_id, group in agents.groups(uow).items() if agent_id in known and agent_id not in chosen)
        wanted = next((group for group in others if group_key(group) == group_key(wanted)), wanted)
    agents.set_group(uow, agent_ids=chosen, group=wanted)
    return wanted
