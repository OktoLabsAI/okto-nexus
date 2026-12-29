"""Plain words for the limits of one message chain (#65)."""
from __future__ import annotations

RELAY_DEPTH = "max_relay_depth"
MESSAGES = "max_generated_messages_per_root"
EXECUTIONS = "max_executions_per_root"
DEADLINE = "root_deadline_seconds"

#: Reason of a delivery that waited until its chain was over.
CHAIN_LIMIT_REACHED = "chain_limit_reached"

_WHAT = {
    RELAY_DEPTH: "The work can pass from agent to agent {value} time(s) in one chain.",
    MESSAGES: "Agents can send {value} message(s) in one chain.",
    EXECUTIONS: "One chain can start {value} agent turn(s).",
    DEADLINE: "One chain can run for {value} second(s).",
}


def limit_of(error: object) -> dict | None:
    """Return the details of the limit that stopped a chain, or None for another error."""
    details = getattr(error, "details", None) or {}
    return details if details.get("limit") in _WHAT and details.get("root_operation_id") else None


def notice(details: dict, *, agent_id: str, started_by: str, title: str) -> tuple[str, str]:
    """Return the subject and the body of the notice about one stopped chain."""
    limit, value = details["limit"], details["limit_value"]
    started = f'Message "{title}" from {started_by}' if title else f"A message from {started_by}"
    return (f"A message chain reached its limit ({limit})",
        f"Nexus stopped a step of {agent_id}: the chain reached {limit} = {value}. "
        f"{_WHAT[limit].format(value=value)}\n"
        f"To continue, send a new message: it starts a new chain. To allow longer chains, change {limit} in "
        "Settings. The change applies to new chains only.\n\n"
        f"{started} started this chain. Nexus sends this notice once for each chain.\n\n"
        f"Agent: {agent_id}\nLimit: {limit}\nChain: {details['root_operation_id']}")
