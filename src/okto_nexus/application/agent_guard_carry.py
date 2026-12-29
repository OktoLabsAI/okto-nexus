"""Keep live sessions when an edit changes only how an agent is presented (#101).

The agent guard covers the whole identity row. A session, a queued delivery and
a decision keep the digest that was current at admission, so any edit made them
stale and the next lease renewal contained the session. ``role``, ``tags``,
``color`` and ``metadata`` give a running session no authority: routing, policy
and audience checks read the live row on each call, and the native process
reads its instructions only when it opens.

An edit of those fields alone moves the recorded digests forward in the same
transaction. Any other change (permissions, capabilities, scope, key, state)
leaves them stale, and the session is contained as before.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass

from ..adapters.outbound.sqlite.execution_agent_revisions import (
    current_agent_revisions, rebase_configuration_digest,
)
from ..errors import OktoNexusError
from .execution_binding_proposals import _agent_guard, agent_authority_guard

# Every durable copy of a guard that a live session or a queued delivery needs.
# Binding proposals and approvals are absent on purpose: the operator reviewed
# the presentation in them, so an edit must still invalidate them.
_RECORDED = (
    ("execution_client_intents", "source_guard_digest"),
    ("execution_client_intents", "actor_guard_digest"),
    ("execution_decisions", "actor_guard_digest"),
    ("runtime_handoff_notifications", "actor_guard"),
    ("runtime_pending_deliveries", "context_json"),
    ("delivery_outbox", "credential_binding"),
)


@dataclass
class AgentEdit:
    """Result of one edit. ``sessions_contained`` counts the sessions it ends."""
    sessions_contained: int = 0


def _live_sessions(conn, agent_id: str) -> int:
    return conn.execute(
        "SELECT count(*) FROM execution_sessions s JOIN execution_operations p "
        "ON p.server_id=s.server_id AND p.executor_id=s.executor_id AND p.operation_id=s.open_operation_id "
        "WHERE p.subject_agent_id=? AND s.lifecycle_state IN ('OPEN_PENDING','READY')", (agent_id,)).fetchone()[0]


@contextmanager
def agent_edit(uow, agent_id: str):
    """Wrap one edit of an existing agent row in the transaction of ``uow``."""
    conn, edit = uow.connection, AgentEdit()
    try:
        # Persist any older pending change first. It must still advance.
        current_agent_revisions(None, agent_id=agent_id, uow=uow)
        before = _agent_guard(conn, agent_id), agent_authority_guard(conn, agent_id)
    except OktoNexusError:
        before = None  # Unknown or inactive agent: no live authority to keep.
    yield edit
    if before is None:
        return
    try:
        after = _agent_guard(conn, agent_id), agent_authority_guard(conn, agent_id)
    except OktoNexusError:
        after = None  # The edit disabled the agent.
    if after is None or after[1] != before[1]:
        edit.sessions_contained = _live_sessions(conn, agent_id)
        return
    if after[0] == before[0]:
        return
    for table, column in _RECORDED:
        conn.execute(f"UPDATE {table} SET {column}=replace({column},?,?) WHERE instr({column},?)>0",
                     (before[0], after[0], before[0]))
    rebase_configuration_digest(conn, agent_id=agent_id)
