"""Delivery/read receipts (surface revision 8).

``inbox_pull`` emits ``message.delivered`` and ``inbox_ack`` emits
``message.read`` - sender-visible only (``eligible`` + direct target at the
sender), atomic with the lane transition, mirroring at-least-once truthfully
(a redelivery emits again; an idempotent re-ack emits nothing).

The read receipt that lands in the sender's inbox arrives once, already read.
"""

from __future__ import annotations

import json
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.mcp.server import bootstrap
from okto_nexus.adapters.inbound.mcp.tools.events import (
    build_service as build_event_service,
)
from okto_nexus.adapters.inbound.mcp.tools.inbox import (
    build_service as build_inbox_service,
)
from okto_nexus.adapters.inbound.mcp.tools.messages import (
    build_service as build_message_service,
)
from okto_nexus.adapters.outbound.sqlite.observability_repo import (
    SqliteObservabilityQueries,
)
from okto_nexus.application.read_receipts import (
    is_read_receipt,
    is_reserved,
    read_receipt_sql,
)
from okto_nexus.errors import OktoNexusError


@pytest.fixture
def bus(tmp_path):
    deps = bootstrap({}, ["--home", str(tmp_path / "home")])
    messages = build_message_service(deps)
    inbox = build_inbox_service(deps)
    events = build_event_service(deps)
    with deps.connection_factory.unit_of_work() as uow:
        for agent_id in ("sender", "receiver", "bystander"):
            deps.repos.agents.upsert(uow, agent_id=agent_id)
    root = str(tmp_path)
    return deps, messages, inbox, events, root


def _events_for(events, root, agent_id, type_):
    page = events.event_get(
        project_root=root,
        agent_id=agent_id,
        stream="workspace",
        filters={"type": type_},
    )
    return page["events"]


def test_pull_emits_sender_only_delivered_receipt(bus):
    _, messages, inbox, events, root = bus
    sent = messages.create_message(
        project_root=root,
        from_agent_id="sender",
        subject="s",
        body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )

    # No receipt before the pull.
    assert _events_for(events, root, "sender", "message.delivered") == []

    inbox.pull(agent_id="receiver")

    receipts = _events_for(events, root, "sender", "message.delivered")
    assert len(receipts) == 1
    payload = receipts[0]["payload"]
    assert payload["message_id"] == sent["message_id"]
    assert payload["recipient_agent_id"] == "receiver"
    assert payload["from_agent_id"] == "sender"
    # Sender-only visibility: a bystander never sees the receipt.
    assert _events_for(events, root, "bystander", "message.delivered") == []


def test_ack_emits_read_receipt_once_and_idempotently(bus):
    _, messages, inbox, events, root = bus
    sent = messages.create_message(
        project_root=root,
        from_agent_id="sender",
        subject="s",
        body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    inbox.pull(agent_id="receiver")

    acked = inbox.ack(agent_id="receiver", message_ids=[sent["message_id"]])
    assert acked == {
        "acknowledged": 1,
        "read_message_ids": [sent["message_id"]],
    }
    receipts = _events_for(events, root, "sender", "message.read")
    assert len(receipts) == 1
    assert receipts[0]["payload"]["message_id"] == sent["message_id"]
    assert _events_for(events, root, "bystander", "message.read") == []

    # Idempotent re-ack: no transition -> NO second receipt.
    again = inbox.ack(agent_id="receiver", message_ids=[sent["message_id"]])
    assert again == {"acknowledged": 0, "read_message_ids": []}
    assert len(_events_for(events, root, "sender", "message.read")) == 1


def test_sender_can_await_read_receipt_with_event_wait(bus):
    _, messages, inbox, events, root = bus
    sent = messages.create_message(
        project_root=root,
        from_agent_id="sender",
        subject="s",
        body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    inbox.pull(agent_id="receiver")
    inbox.ack(agent_id="receiver", message_ids=[sent["message_id"]])

    # The documented push pattern: targeted wait on the receipt type.
    page = events.event_wait(
        project_root=root,
        agent_id="sender",
        stream="workspace",
        filters={"type": "message.read"},
        timeout_seconds=0,
    )
    assert [e["payload"]["message_id"] for e in page["events"]] == [
        sent["message_id"]
    ]


def test_message_status_and_receipts_agree(bus):
    _, messages, inbox, events, root = bus
    sent = messages.create_message(
        project_root=root,
        from_agent_id="sender",
        subject="s",
        body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    inbox.pull(agent_id="receiver")
    inbox.ack(agent_id="receiver", message_ids=[sent["message_id"]])

    status = inbox.message_status(message_id=sent["message_id"])
    assert status["deliveries"][0]["status"] == "read"
    assert status["deliveries"][0]["read_at"] is not None
    assert len(_events_for(events, root, "sender", "message.read")) == 1


def test_event_cursor_anchors_a_monitor_at_now(bus):
    deps, messages, inbox, events, root = bus
    # History exists BEFORE the monitor starts...
    messages.create_message(
        project_root=root, from_agent_id="sender", subject="old", body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    anchor = events.latest_cursor(
        project_root=root, agent_id="bystander", stream="workspace"
    )
    assert anchor > 0

    # ...a monitor anchored at NOW sees only what happens next.
    sent = messages.create_message(
        project_root=root, from_agent_id="sender", subject="new", body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    page = events.event_get(
        project_root=root, agent_id="sender", stream="workspace",
        cursor=anchor, filters={"type": "message.created"},
    )
    assert [e["payload"]["message_id"] for e in page["events"]] == [
        sent["message_id"]
    ]

    # The anchor honours the events.read permission gate.
    from okto_nexus.errors import ErrorCode, OktoNexusError

    with deps.connection_factory.unit_of_work() as uow:
        deps.repos.agents.upsert(uow, agent_id="blind")
        deps.repos.agents.set_permissions(
            uow,
            agent_id="blind",
            permissions={"events": {"read": False}},
            preset_id=None,
        )
    with pytest.raises(OktoNexusError) as exc:
        events.latest_cursor(
            project_root=root, agent_id="blind", stream="workspace"
        )
    assert exc.value.code == ErrorCode.PERMISSION_DENIED


# --------------------------------------------------------------------------- #
# Inbox read receipts (surface revision 10, opt-out via inbox_read_receipts)
# --------------------------------------------------------------------------- #
def _send(messages, root, sender, recipient, subject="s", body="b"):
    return messages.create_message(
        project_root=root, from_agent_id=sender, subject=subject, body=body,
        target={"strategy": "direct", "agent_id": recipient},
    )


def test_ack_lands_grouped_receipt_in_sender_inbox(bus):
    _, messages, inbox, _, root = bus
    m1 = _send(messages, root, "sender", "receiver", subject="first")
    m2 = _send(messages, root, "sender", "receiver", subject="second")
    inbox.pull(agent_id="receiver")
    inbox.ack(
        agent_id="receiver", message_ids=[m1["message_id"], m2["message_id"]]
    )

    # ONE grouped notification, kind message.read_receipt, both ids inside.
    assert inbox.count(agent_id="sender")["unread"] == 1
    pulled = inbox.pull(agent_id="sender")["messages"]
    assert len(pulled) == 1
    import json as _json

    body = _json.loads(pulled[0]["body"])
    assert body["kind"] == "message.read_receipt"
    assert body["read_by"] == "receiver"
    assert sorted(body["message_ids"]) == sorted(
        [m1["message_id"], m2["message_id"]]
    )
    assert pulled[0]["from_agent_id"] == "receiver"


def test_receipts_never_generate_receipts(bus):
    _, messages, inbox, _, root = bus
    m = _send(messages, root, "sender", "receiver")
    inbox.pull(agent_id="receiver")
    inbox.ack(agent_id="receiver", message_ids=[m["message_id"]])

    # The sender acks the RECEIPT: terminal - no ping-pong back to receiver.
    receipt = inbox.pull(agent_id="sender")["messages"][0]
    inbox.ack(agent_id="sender", message_ids=[receipt["message_id"]])
    assert inbox.count(agent_id="receiver")["unread"] == 0
    # And no new notification for the sender either.
    assert inbox.count(agent_id="sender")["unread"] == 0


def test_self_send_produces_no_receipt(bus):
    _, messages, inbox, _, root = bus
    m = _send(messages, root, "sender", "sender")
    inbox.pull(agent_id="sender")
    inbox.ack(agent_id="sender", message_ids=[m["message_id"]])
    assert inbox.count(agent_id="sender")["unread"] == 0


def test_opt_out_setting_disables_inbox_receipts(tmp_path):
    deps = bootstrap(
        {}, ["--home", str(tmp_path / "home"), "--inbox-read-receipts", "false"]
    )
    messages = build_message_service(deps)
    inbox = build_inbox_service(deps)
    with deps.connection_factory.unit_of_work() as uow:
        for agent_id in ("sender", "receiver"):
            deps.repos.agents.upsert(uow, agent_id=agent_id)
    root = str(tmp_path)
    m = _send(messages, root, "sender", "receiver")
    inbox.pull(agent_id="receiver")
    acked = inbox.ack(agent_id="receiver", message_ids=[m["message_id"]])
    assert acked["acknowledged"] == 1
    # Opted out: nothing lands in the sender's inbox (the message.read EVENT
    # still fires - the event channel is not part of the opt-out).
    assert inbox.count(agent_id="sender")["unread"] == 0


def _exchange_with_receipt(bus):
    _, messages, inbox, _, root = bus
    sent = messages.create_message(
        project_root=root,
        from_agent_id="sender",
        subject="s",
        body="b",
        target={"strategy": "direct", "agent_id": "receiver"},
    )
    inbox.pull(agent_id="receiver")
    inbox.ack(agent_id="receiver", message_ids=[sent["message_id"]])
    return sent["message_id"]


def test_messages_list_hides_receipt_messages_unless_included(bus):
    deps = bus[0]
    sent_id = _exchange_with_receipt(bus)
    with TestClient(build_app(deps), client=("127.0.0.1", 50200), base_url="http://127.0.0.1") as client:
        default = client.get("/api/v1/messages").json()["data"]
        assert [m["message_id"] for m in default["items"]] == [sent_id]
        assert default["total"] == 1 and default["items"][0]["kind"] == "message"

        full = client.get("/api/v1/messages?include_receipts=true").json()["data"]
        assert full["total"] == 2
        kinds = {m["message_id"]: m["kind"] for m in full["items"]}
        assert kinds.pop(sent_id) == "message"
        (receipt_id, receipt_kind), = kinds.items()
        assert receipt_kind == "receipt"

        # A receipt stays readable by its own id.
        assert client.get(f"/api/v1/messages/{receipt_id}").status_code == 200


def test_graph_activity_ignores_receipt_messages(bus):
    deps, _, inbox, _, _ = bus
    _exchange_with_receipt(bus)
    # The sender pulls and acknowledges the receipt itself.
    pulled = inbox.pull(agent_id="sender")["messages"]
    assert len(pulled) == 1
    inbox.ack(agent_id="sender", message_ids=[pulled[0]["message_id"]])
    queries = SqliteObservabilityQueries()
    with deps.connection_factory.unit_of_work(write=False) as uow:
        edges = queries.message_edges(uow, workspace_id=None, since_iso="2000-01-01T00:00:00Z")
        last = queries.last_actions_by_agent(uow, workspace_id=None)
    assert [(e["from"], e["to"], e["count"]) for e in edges] == [("sender", "receiver", 1)]
    assert last["sender"]["type"] == "message.created"


# --------------------------------------------------------------------------- #
# A read receipt costs one look and never warns
# --------------------------------------------------------------------------- #
def _rows(deps, sql, *params):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return [tuple(row) for row in uow.connection.execute(sql, params)]


def test_one_pull_reads_a_receipt(bus):
    deps, _, inbox, _, _ = bus
    _exchange_with_receipt(bus)

    receipt, = inbox.pull(agent_id="sender")["messages"]
    assert receipt["status"] == "read" and receipt["lease_expires_at"] is None
    assert receipt["read_at"] == receipt["delivered_at"] is not None
    assert inbox.count(agent_id="sender") == {"unread": 0, "in_flight": 0, "read": 1}
    assert inbox.pull(agent_id="sender")["count"] == 0

    # A habitual acknowledgement changes nothing, and no event names the receipt.
    receipt_id = receipt["message_id"]
    assert inbox.ack(agent_id="sender", message_ids=[receipt_id]) == {"acknowledged": 0, "read_message_ids": []}
    assert [m["message_id"] for m in inbox.history(agent_id="sender")["messages"]] == [receipt_id]
    assert _rows(deps, "SELECT type FROM events WHERE payload LIKE ?", f"%{receipt_id}%") == []


def test_acknowledging_a_receipt_before_the_pull_is_silent(bus):
    deps, _, inbox, _, _ = bus
    _exchange_with_receipt(bus)
    receipt, = inbox.peek(agent_id="sender")["messages"]
    assert inbox.ack(agent_id="sender", message_ids=[receipt["message_id"]])["acknowledged"] == 1
    assert _rows(deps, "SELECT type FROM events WHERE payload LIKE ?", f"%{receipt['message_id']}%") == []
    assert inbox.pull(agent_id="sender")["count"] == 0


def test_receipts_leave_the_page_to_messages(bus):
    _, messages, inbox, _, root = bus
    for _ in range(3):
        _exchange_with_receipt(bus)
    real = _send(messages, root, "receiver", "sender")["message_id"]

    assert [m["message_id"] for m in inbox.peek(agent_id="sender", limit=1)["messages"]] == [real]
    pulled = [inbox.pull(agent_id="sender", limit=1)["messages"][0] for _ in range(4)]
    assert [m["status"] for m in pulled] == ["delivered", "read", "read", "read"]
    assert pulled[0]["message_id"] == real


def test_extend_skips_a_receipt_next_to_a_message(bus):
    _, messages, inbox, _, root = bus
    _exchange_with_receipt(bus)
    real = _send(messages, root, "receiver", "sender")["message_id"]
    ids = [m["message_id"] for m in inbox.pull(agent_id="sender")["messages"]]
    assert len(ids) == 2

    assert inbox.extend(agent_id="sender", message_ids=ids, extend_seconds=600)["extended"] == 1
    receipt_id, = set(ids) - {real}
    inbox.ack(agent_id="receiver", message_ids=[_send(messages, root, "bystander", "receiver")["message_id"]])
    foreign, = (m["message_id"] for m in inbox.pull(agent_id="bystander")["messages"])
    for refused in ([receipt_id], [real, receipt_id, "msg_unknown"], [real, foreign]):
        with pytest.raises(OktoNexusError):
            inbox.extend(agent_id="sender", message_ids=refused, extend_seconds=600)


def test_an_agent_cannot_write_a_receipt(bus):
    """Nexus refuses the message, and a body alone hides nothing: it is leased, listed and acknowledged."""
    deps, messages, inbox, _, root = bus
    _exchange_with_receipt(bus)
    genuine, = inbox.pull(agent_id="sender")["messages"]
    with pytest.raises(OktoNexusError, match="Only Nexus writes read receipts"):
        _send(messages, root, "bystander", "receiver", subject=genuine["subject"], body=genuine["body"])
    forged = _send(messages, root, "bystander", "receiver", body=genuine["body"])["message_id"]

    pulled, = inbox.pull(agent_id="receiver")["messages"]
    assert pulled["message_id"] == forged
    assert pulled["status"] == "delivered" and pulled["lease_expires_at"] is not None
    with TestClient(build_app(deps), client=("127.0.0.1", 50200), base_url="http://127.0.0.1") as client:
        listed = client.get("/api/v1/messages").json()["data"]["items"]
        assert {m["message_id"]: m["kind"] for m in listed}[forged] == "message"
    inbox.ack(agent_id="receiver", message_ids=[forged])
    assert json.loads(inbox.pull(agent_id="bystander")["messages"][0]["body"])["message_ids"] == [forged]


def test_both_forms_of_the_rule_agree():
    at = "2030-01-01T00:00:00.000001Z"
    receipt = json.dumps({"kind": "message.read_receipt", "read_at": at})
    read, processed = "read receipt: s read by r", "runtime processing receipt: 1 message(s) processed by r"
    rows = [(read, receipt, True), (processed, receipt, True), ("s", receipt, False), ("Read receipt: s", receipt, False),
            (None, receipt, False), (read, receipt.replace("000001Z", "000002Z"), False), (read, json.dumps([receipt]), False),
            (read, json.dumps({"kind": "other", "read_at": at}), False), (read, receipt[:-1], False), (read, "text", False), (read, None, False)]
    db = sqlite3.connect(":memory:")
    try:
        db.execute("CREATE TABLE messages(subject TEXT, body TEXT, created_at TEXT)")

        def in_sql(subject, body):
            db.execute("DELETE FROM messages")
            db.execute("INSERT INTO messages VALUES(?,?,?)", (subject, body, at))
            return bool(db.execute("SELECT " + read_receipt_sql("m") + " FROM messages m").fetchone()[0])
        for subject, body, expected in rows:
            message = SimpleNamespace(subject=subject, body=body, created_at=at)
            assert in_sql(subject, body) is is_read_receipt(message) is expected, (subject, body)
        # The two parsers differ about a repeated key. Nexus refuses this message before they see it.
        twice = receipt[:-1] + ', "kind": "other"}'
        assert in_sql(read, twice) and is_reserved(read, twice)
    finally:
        db.close()


def test_receipts_do_not_count_as_waiting_messages(bus):
    deps, messages, _, _, root = bus
    workspace_id = messages.create_message(project_root=root, from_agent_id="receiver", subject="s", body="b",
        target={"strategy": "direct", "agent_id": "sender"})["workspace_id"]
    _exchange_with_receipt(bus)
    queries = SqliteObservabilityQueries()
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert queries.workspace_delivery_health(uow, workspace_id=workspace_id) == {"unread": 1, "parked": 0}
        assert queries.workspace_unread_by_agent(uow, workspace_id=workspace_id) == [{"agent_id": "sender", "unread": 1}]
        assert queries.inbox_depth_by_agent(uow, workspace_id=workspace_id) == {"sender": 1}
