"""A claim returns to the pool when the session that made it ended (#102)."""
import json

import pytest

from okto_nexus.adapters.inbound.mcp.tools.handoff import build_service as build_handoffs
from okto_nexus.application import handoff_lease_watch
from test_contained_claimant_notice import bind_claim, claimed, contain, env, handoff_row, notices
from test_handoff_dependencies import _ok
from test_handoff_outcome_push import pushed, runtime_for

__all__ = ["env"]


def session(deps, workspace, session_id, lifecycle, lease):
    conn = deps.connection_factory.get_connection()
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO execution_sessions(server_id,executor_id,session_id,binding_id,workspace_id,"
            "workspace_binding_id,open_operation_id,owner_generation,lifecycle_state,lease_state) "
            "VALUES('server','executor',?,'b-beta',?,'wb',?,1,?,?) ON CONFLICT DO UPDATE SET "
            "lifecycle_state=excluded.lifecycle_state,lease_state=excluded.lease_state",
            (session_id, workspace, "open-" + session_id, lifecycle, lease))
    finally:
        conn.close()


def sweep(deps, service):
    with deps.connection_factory.unit_of_work() as uow:
        return service.watch_leases(uow)


def released_notices(deps):
    with deps.connection_factory.unit_of_work(write=False) as uow:
        return [(row[0], json.loads(row[1])) for row in uow.connection.execute(
            "SELECT d.recipient_agent_id,m.body FROM message_deliveries d JOIN messages m USING(message_id) "
            "WHERE m.body LIKE '%handoff.claim_released%'")]


def test_ended_session_releases_its_claim_and_tells_only_the_creator(env):
    deps, tools, root, workspace = env
    deps.config.feature_harness_integrations = True
    runtime_for(deps, workspace, "alpha", "beta")
    handoff_id = claimed(tools, root, "beta")
    bind_claim(deps, handoff_id, "session-1")
    session(deps, workspace, "session-1", "READY", "ACTIVE")
    service = build_handoffs(deps)
    assert [sweep(deps, service) for _ in range(3)] == [0, 0, 0]
    session(deps, workspace, "session-1", "CLOSED", "CLOSED")
    # The first sweep only notes the claim: a containment may still release it with its reason.
    assert sweep(deps, service) == 0 and handoff_row(deps, handoff_id) == ("CLAIMED", "beta", 1)
    assert sweep(deps, service) == 1 and handoff_row(deps, handoff_id) == ("OPEN", None, 1)
    assert sweep(deps, service) == 0
    (recipient, body), = released_notices(deps)
    assert recipient == "alpha" and body["previous_claimed_by"] == "beta" and body["session_id"] == "session-1"
    assert [(row["recipient_agent_id"], row["event_type"]) for row in pushed(deps, handoff_id)] == [
        ("alpha", "handoff.claim_released:1")]
    with deps.connection_factory.unit_of_work(write=False) as uow:
        payload = json.loads(uow.connection.execute(
            "SELECT payload FROM events WHERE type='handoff.recovered'").fetchone()[0])
    assert (payload["reason"], payload["session_id"]) == ("claimant_session_ended", "session-1")
    # A new session claims at once, and the old claim no longer matches.
    assert _ok(tools["handoff_claim"](project_root=root, handoff_id=handoff_id, agent_id="beta"))["claim_epoch"] == 2
    assert [sweep(deps, service) for _ in range(2)] == [0, 0]
    assert handoff_row(deps, handoff_id) == ("CLAIMED", "beta", 2)


@pytest.mark.parametrize("lifecycle,lease", [
    ("READY", "ACTIVE"), ("READY", "REVOKED"), ("READY", "SUPERSEDED"), ("OPEN_PENDING", "NONE")])
def test_a_session_without_a_proof_of_stop_keeps_its_claim(env, lifecycle, lease):
    """An offline Connector host proves nothing. Its claim waits for the lease."""
    deps, tools, root, workspace = env
    handoff_id = claimed(tools, root, "beta")
    bind_claim(deps, handoff_id, "session-1")
    session(deps, workspace, "session-1", lifecycle, lease)
    service = build_handoffs(deps)
    assert [sweep(deps, service) for _ in range(3)] == [0, 0, 0]
    assert handoff_row(deps, handoff_id) == ("CLAIMED", "beta", 1) and released_notices(deps) == []


def test_claims_outside_the_ended_session_are_kept(env):
    deps, tools, root, workspace = env
    session(deps, workspace, "session-1", "CLOSED", "CLOSED")
    by_key, old_epoch, managed = (claimed(tools, root, "beta") for _ in range(3))
    bind_claim(deps, old_epoch, "session-1", epoch=7)
    bind_claim(deps, managed, "session-1")
    conn = deps.connection_factory.get_connection()
    try:  # A managed delivery with an unknown outcome needs a reconciliation.
        conn.execute("PRAGMA foreign_keys=OFF")
        insert(conn, "runtime_handoff_bindings", handoff_id=managed, claim_epoch=1, operation_id="domain-1")
        insert(conn, "delivery_outbox", operation_id="domain-1", status="OUTCOME_UNKNOWN", workspace_id=workspace)
    finally:
        conn.close()
    service = build_handoffs(deps)
    assert [sweep(deps, service) for _ in range(3)] == [0, 0, 0]
    assert {handoff_row(deps, item) for item in (by_key, old_epoch, managed)} == {("CLAIMED", "beta", 1)}


def insert(conn, table, **values):
    """Insert a row that fills every other required column with a placeholder."""
    for _, name, kind, required, default, key in conn.execute(f"PRAGMA table_info({table})").fetchall():
        if name not in values and (required or key) and default is None:
            values[name] = 1 if "INT" in kind.upper() else "{}"
    conn.execute(f"INSERT INTO {table}({','.join(values)}) VALUES({','.join('?' * len(values))})", tuple(values.values()))


def test_containment_goes_first_and_its_reason_is_kept(env):
    deps, tools, root, workspace = env
    handoff_id = claimed(tools, root, "beta")
    bind_claim(deps, handoff_id, "session-1")
    session(deps, workspace, "session-1", "CLOSED", "CLOSED")
    service = build_handoffs(deps)
    assert sweep(deps, service) == 0
    contain(deps, handoffs=build_handoffs(deps))
    assert sweep(deps, service) == 0 and handoff_row(deps, handoff_id) == ("OPEN", None, 1)
    assert len(notices(deps, "alpha")) == 1 and released_notices(deps) == []


def test_the_sweep_reads_only_claimed_handoffs(env):
    deps, *_ = env
    statements = []
    conn = deps.connection_factory.get_connection()
    try:
        conn.set_trace_callback(statements.append)
        assert handoff_lease_watch.stranded_claims(conn) == []
        conn.set_trace_callback(None)
        plan = [str(row[-1]) for row in conn.execute("EXPLAIN QUERY PLAN " + statements[-1])]
    finally:
        conn.close()
    assert "idx_handoffs_claimed_lease" in plan[0] and not any(step.startswith("SCAN") for step in plan), plan
