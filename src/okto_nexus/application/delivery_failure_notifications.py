"""Tell the operator once that an agent did not process a message (#105).

The failure was visible only in the log and the database. The notice names the
agent, the cause in plain words and the repair. It is an inbox message and
starts no runtime turn. One notice covers one agent, cause and connection
revision per day, so a queue of failed messages is not a queue of notices.
"""
import hashlib
import json

from ..adapters.outbound.sqlite.delivery_failures import failure_of, has_result, unreported_failures
from ..domain.base import iso_plus
from ..domain.messages import MESSAGE_CREATED_TYPE, MESSAGE_STREAM

# A restart must not report the failures of an old installation.
WINDOW_SECONDS = 24 * 3600


def publish_delivery_failures(deps, messages):
    now = deps.clock.now_iso()
    with deps.connection_factory.unit_of_work(write=False) as uow:
        found = _pending(uow.connection, now)
    if not found:
        return 0  # The common case takes no write lock.
    with deps.connection_factory.unit_of_work() as uow:
        if deps.repos.agents.get(uow, 'operator') is None:
            return 0
        sent = 0
        for message_id, row, failure in _pending(uow.connection, now):
            identity = message_id.removeprefix('msg_delivery_failed_')
            agent, target = row['recipient_agent_id'], dict(strategy='direct', agent_id='operator')
            subject = f"{agent} did not finish a message" if failure['may_have_run'] else f"{agent} did not receive a message"
            title = f' "{row["subject"]}"' if row['subject'] else ''
            body = (f"{failure['reason']}\n{failure['repair']}\n\n"
                f"Message{title} from {row['from_agent_id']} has no answer. Nexus does not repeat this notice "
                f"for the same cause today.\n\nAgent: {agent}\nCause: {failure['code']}\nMessage: {row['message_id']}")
            messages._messages.create(uow, message_id=message_id, workspace_id=row['workspace_id'],
                from_agent_id=agent, channel_id=None, from_session_id=None, target=json.dumps(target),
                subject=subject, body=body, artifacts=[], parent_message_id=None, trace_id=None, created_at=now)
            messages._deliveries.create(uow, delivery_id='del_delivery_failed_' + identity, message_id=message_id,
                recipient_agent_id='operator', status='unread', created_at=now)
            messages._emitter.emit(uow, workspace_id=row['workspace_id'], stream=MESSAGE_STREAM,
                type=MESSAGE_CREATED_TYPE, payload=dict(message_id=message_id, channel_id=None, from_agent_id=agent,
                    target=target, subject=subject, created_at=now, system_notification=True),
                actor_agent_id=None, visibility='eligible', target=json.dumps(target))
            sent += 1
        return sent


def _pending(conn, now):
    found = {}
    for row in unreported_failures(conn, since=iso_plus(now, -WINDOW_SECONDS)):
        failure = failure_of(conn, row['delivery_id'])
        if failure is None or failure['may_have_run'] and has_result(conn, row['operation_id']):
            continue  # The sender already has the output of a turn that failed.
        identity = hashlib.sha256('|'.join((row['recipient_agent_id'], failure['code'], row['endpoint_id'],
            str(row['endpoint_revision']), row['day'])).encode()).hexdigest()
        message_id = 'msg_delivery_failed_' + identity
        if message_id not in found and conn.execute('SELECT 1 FROM messages WHERE message_id=?',
                                                    (message_id,)).fetchone() is None:
            found[message_id] = (message_id, row, failure)
    return list(found.values())
