"""Tell people once that a message chain reached one of its limits (#65).

The agent that hits a limit gets ``QUOTA_EXCEEDED``. The person who waits for
the answer saw nothing: the chain only went silent. The operator and the sender
of the first message each get one inbox message for each chain. It starts no
runtime turn.
"""
import hashlib
import json

from ..domain.chain_limits import limit_of, notice
from ..domain.messages import MESSAGE_CREATED_TYPE, MESSAGE_STREAM


def publish_chain_limit(uow, messages, *, error, agent_id, now):
    """Send the notices of ``error`` in the caller's transaction. Return how many."""
    details = limit_of(error)
    if details is None:
        return 0
    root_id = details["root_operation_id"]
    root = uow.connection.execute(
        "SELECT r.workspace_id,r.actor_agent_id,m.subject FROM runtime_causal_roots r "
        "LEFT JOIN runtime_message_causality n ON n.root_operation_id=r.root_operation_id AND n.purpose='entry' "
        "LEFT JOIN messages m ON m.message_id=n.message_id WHERE r.root_operation_id=? LIMIT 1", (root_id,)).fetchone()
    if root is None:
        return 0
    sent = 0
    # The agent that hit the limit already has the error.
    for recipient in sorted({"operator", root["actor_agent_id"]} - {agent_id}):
        identity = hashlib.sha256(f"{root_id}|{recipient}".encode()).hexdigest()
        message_id = "msg_chain_limit_" + identity
        if (messages._agents.get(uow, recipient) is None or uow.connection.execute(
                "SELECT 1 FROM messages WHERE message_id=?", (message_id,)).fetchone() is not None):
            continue
        subject, body = notice(details, agent_id=agent_id, started_by=root["actor_agent_id"], title=root["subject"] or "")
        target = dict(strategy="direct", agent_id=recipient)
        messages._messages.create(uow, message_id=message_id, workspace_id=root["workspace_id"], from_agent_id=agent_id,
            channel_id=None, from_session_id=None, target=json.dumps(target), subject=subject, body=body, artifacts=[],
            parent_message_id=None, trace_id=None, created_at=now)
        messages._deliveries.create(uow, delivery_id="del_chain_limit_" + identity, message_id=message_id,
            recipient_agent_id=recipient, status="unread", created_at=now)
        messages._emitter.emit(uow, workspace_id=root["workspace_id"], stream=MESSAGE_STREAM, type=MESSAGE_CREATED_TYPE,
            payload=dict(message_id=message_id, channel_id=None, from_agent_id=agent_id, target=target, subject=subject,
                created_at=now, system_notification=True),
            actor_agent_id=None, visibility="eligible", target=json.dumps(target))
        sent += 1
    return sent
