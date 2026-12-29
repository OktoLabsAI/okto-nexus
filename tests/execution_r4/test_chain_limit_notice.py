"""A message chain that reaches a limit tells people once (#65)."""
import json

import pytest

from okto_nexus.adapters.inbound.mcp.tools.messages import build_service
from okto_nexus.application.runtime_causality import RuntimeCausalityService
from okto_nexus.domain.base import iso_plus
from okto_nexus.domain.chain_limits import DEADLINE, EXECUTIONS, MESSAGES, RELAY_DEPTH, limit_of
from okto_nexus.domain.messages import is_server_notice
from okto_nexus.errors import OktoNexusError
from test_canonical_notify_targets import configure, connected_local, local_setup, qualified_contract, result, send
from test_canonical_notify_targets import qualified_bridge, runtime as relay_runtime
from test_pr34_remediation import runtime as runtime_fixture, send_message
from test_runtime_causality import reply

__all__ = ["connected_local", "local_setup", "qualified_bridge", "qualified_contract", "relay_runtime"]
runtime = runtime_fixture


def notices(deps):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return [dict(row) for row in uow.connection.execute(
            "SELECT m.message_id,d.recipient_agent_id,m.from_agent_id,m.subject,m.body,m.parent_message_id FROM messages m "
            "JOIN message_deliveries d USING(message_id) WHERE m.message_id LIKE 'msg_chain_limit_%' "
            "ORDER BY d.recipient_agent_id")]


def quiet(runtime):
    """Keep the messages in the inbox: these tests need no agent process."""
    with runtime[0].connection_factory.unit_of_work() as uow:
        uow.connection.execute("UPDATE agent_endpoints SET enabled=0")


@pytest.mark.parametrize("limit,setting,allowed", [
    (RELAY_DEPTH, dict(max_relay_depth=1), 1),
    (MESSAGES, dict(max_generated_messages_per_root=2), 2),
])
def test_a_refused_message_names_its_limit_and_sends_one_notice(runtime, limit, setting, allowed):
    deps = runtime[0]
    quiet(runtime)
    for key, value in setting.items():
        setattr(deps.config, key, value)
    parent = send_message(runtime, subject="Weekly report")["message_id"]
    for _ in range(allowed):
        answer = reply(runtime, parent)
        assert answer["ok"], answer
        parent = answer["data"]["message_id"]
    assert notices(deps) == []
    for _ in range(3):  # An agent that tries again does not fill the inbox.
        refused = reply(runtime, parent)
        assert not refused["ok"] and refused["error"]["code"] == "QUOTA_EXCEEDED", refused
        assert refused["error"]["details"]["limit"] == limit
        assert refused["error"]["details"]["limit_value"] == allowed
    (sent,) = notices(deps)
    # "caller" started the chain and got the error itself, so only the operator needs the notice.
    assert (sent["recipient_agent_id"], sent["from_agent_id"]) == ("operator", "caller")
    assert limit in sent["subject"] and f"{limit} = {allowed}" in sent["body"]
    assert "Weekly report" in sent["body"] and "Settings" in sent["body"]
    assert is_server_notice(sent["message_id"], sent["body"])
    # The notice starts no turn and no chain of its own.
    with deps.connection_factory.unit_of_work(write=False) as uow:
        for table in ("delivery_outbox", "runtime_message_causality"):
            assert uow.connection.execute(f"SELECT count(*) FROM {table} WHERE message_id=?",
                (sent["message_id"],)).fetchone()[0] == 0


def test_a_new_chain_gets_its_own_notice(runtime):
    deps = runtime[0]
    quiet(runtime)
    deps.config.max_relay_depth = 0
    for expected in (1, 2):
        assert not reply(runtime, send_message(runtime)["message_id"])["ok"]
        assert len(notices(deps)) == expected


def test_the_first_sender_gets_the_notice_when_another_agent_stops(runtime):
    deps = runtime[0]
    quiet(runtime)
    parent = send_message(runtime)["message_id"]
    with deps.connection_factory.unit_of_work(write=False) as uow:
        node = RuntimeCausalityService.node(uow, parent)
    now = deps.clock.now_iso()
    error = RuntimeCausalityService.stopped(node, "stopped", now=now, budget=EXECUTIONS)
    assert limit_of(error)["limit"] == EXECUTIONS and limit_of(error)["limit_value"] == deps.config.max_executions_per_root
    service = build_service(deps)
    for expected in (2, 0):
        with deps.connection_factory.unit_of_work() as uow:
            assert service.notify_chain_limit(uow, error, agent_id="worker", now=now) == expected
    assert [row["recipient_agent_id"] for row in notices(deps)] == ["caller", "operator"]


def test_a_deadline_is_reported_in_seconds(runtime):
    deps = runtime[0]
    quiet(runtime)
    parent = send_message(runtime)["message_id"]
    with deps.connection_factory.unit_of_work(write=False) as uow:
        node = RuntimeCausalityService.node(uow, parent)
    late = iso_plus(node["deadline"], 1)
    details = limit_of(RuntimeCausalityService.stopped(node, "stopped", now=late, budget=MESSAGES))
    assert (details["limit"], details["limit_value"]) == (DEADLINE, deps.config.root_deadline_seconds)


@pytest.mark.parametrize("error", [
    OktoNexusError("QUOTA_EXCEEDED", "New causal root quota exhausted.", {}),
    OktoNexusError("PERMISSION_DENIED", "No access.", {"limit": "other", "root_operation_id": "root"}),
    ValueError("other"),
])
def test_other_errors_send_no_notice(runtime, error):
    deps = runtime[0]
    with deps.connection_factory.unit_of_work() as uow:
        assert build_service(deps).notify_chain_limit(uow, error, agent_id="worker", now=deps.clock.now_iso()) == 0
    assert notices(deps) == []


def test_a_blocked_relay_sends_one_notice_with_the_published_result(relay_runtime):
    relay_runtime.deps.config.max_executions_per_root = 1
    configure(relay_runtime, dict(strategy="broadcast"), relay=True)
    row = result(relay_runtime, send(relay_runtime), "PUBLISHED")
    assert row["relay_state"] == "BLOCKED"
    # Two recipients were refused. The chain still sends one notice to each person.
    sent = notices(relay_runtime.deps)
    assert [(item["recipient_agent_id"], item["from_agent_id"]) for item in sent] == [
        ("caller", "subject"), ("operator", "subject")]
    assert all(EXECUTIONS in item["subject"] for item in sent)
    with relay_runtime.deps.connection_factory.unit_of_work(write=False) as uow:
        payload = json.loads(uow.connection.execute(
            "SELECT payload FROM events WHERE type='runtime.relay_blocked' LIMIT 1").fetchone()[0])
    assert payload["reason"] == "QUOTA_EXCEEDED"


def test_a_failed_notice_never_replaces_the_error_of_the_sender(runtime, monkeypatch):
    from okto_nexus.application import chain_limit_notifications
    quiet(runtime)
    runtime[0].config.max_relay_depth = 0

    def broken(*_, **__):
        raise RuntimeError("no space")

    monkeypatch.setattr(chain_limit_notifications, "publish_chain_limit", broken)
    refused = reply(runtime, send_message(runtime)["message_id"])
    assert not refused["ok"] and refused["error"]["code"] == "QUOTA_EXCEEDED"


def test_a_refused_dispatch_keeps_its_code_and_names_the_chain_limit(runtime):
    """One-shot calls end on the code. The operator reads the cause."""
    from okto_nexus.adapters.outbound.sqlite.delivery_failures import _failure_code
    from okto_nexus.adapters.outbound.sqlite.execution_dispatch_ownership import _error
    from okto_nexus.domain.delivery_failures import describe_failure
    row = dict(recipient_agent_id="worker", reason="canonical_dispatch_refused")
    codes = []
    for extra in ({}, dict(cause="chain_limit_reached")):
        error = _error("PERMISSION_DENIED", "refused", possible_effect=False, operation_id="op", **extra)
        assert json.loads(error)["code"] == "PERMISSION_DENIED"
        with runtime[0].connection_factory.unit_of_work(write=False) as uow:
            codes.append(_failure_code(uow.connection, row, [dict(session_id="s", receipt_code=None, last_error=error)]))
    assert codes == ["PERMISSION_DENIED", "chain_limit_reached"]
    assert "root_deadline_seconds" in describe_failure(codes[1], "worker")["repair"]
