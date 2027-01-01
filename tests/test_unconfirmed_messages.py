"""The person answers "An agent did not confirm a message": send it again, or dismiss the notice."""

from concurrent.futures import ThreadPoolExecutor
import json
import os

import pytest
from test_agent_console_answers import opened as opened_console
from test_agent_console_answers import received, unread, world  # noqa: F401 - a fixture
from test_attention_api import (  # noqa: F401 - a fixture
    ACCOUNT, BASE, HEADERS, attention_env, build_inbox, build_messages, data, device, item, parked, parked_kinds,
)
from test_attention_stream import client as stream_client
from test_attention_stream import control, latest, next_event, opened, stream_env  # noqa: F401 - a fixture
from test_attention_stream import PATH as STREAM

from okto_nexus.adapters.inbound.mcp.tools.events import build_service as build_events
from okto_nexus.adapters.outbound.sqlite.agent_console import SqliteAgentConsoleRepository
from okto_nexus.application.inbox import DEFAULT_MAX_DELIVERY_ATTEMPTS
from okto_nexus.domain.replay import message_fanout

WORKER = "attention-worker"
BOTH = ["inspect_delivery", "send_again", "dismiss_delivery"]
posix_only = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


def answer(env, notice, action, *, client=None, **options):
    return (client or env.client).post(f"{BASE}/{notice['attention_id']}/delivery",
        json={"action": action, "source_revision": notice["source_revision"]}, **options)


def done(response, notice, action):
    """The answer that the dashboard and the phone agreed on."""
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"ok": True, "action": action, "delivery_id": notice["source_id"],
                               "message_id": notice["message_id"], "agent_id": notice["agent_id"]}


def refused(response, status, code):
    assert (response.status_code, response.json()["error"]["code"]) == (status, code), response.text
    return response.json()["error"]


def rows(env, sql, *values):
    with env.deps.connection_factory.unit_of_work(write=False) as uow:
        return [dict(row) for row in uow.connection.execute(sql, values)]


def delivery(env, notice):
    row, = rows(env, "SELECT * FROM message_deliveries WHERE delivery_id=?", notice["source_id"])
    return row


def events(env, kind):
    return rows(env, "SELECT * FROM events WHERE type=? ORDER BY event_id", kind)


def notices(env):
    return {row["agent_id"]: row for row in data(env.client.get(BASE, params={"kind": "delivery_parked"}))["items"]}


def dead_letters(env, workspace="attention-one"):
    from okto_nexus.adapters.outbound.sqlite.observability_repo import SqliteObservabilityQueries
    with env.deps.connection_factory.unit_of_work(write=False) as uow:
        return SqliteObservabilityQueries().workspace_delivery_health(uow, workspace_id=workspace)


def test_send_again_is_a_new_delivery_of_the_same_message(attention_env):
    env, inbox = attention_env, build_inbox(attention_env.deps)
    message_id, = parked(env)
    notice = item(env)
    assert notice["allowed_actions"] == BOTH and dead_letters(env) == {"unread": 0, "parked": 1}
    before = rows(env, "SELECT * FROM messages")
    done(answer(env, notice, "send_again"), notice, "send_again")
    assert parked_kinds(env) == 0 and dead_letters(env) == {"unread": 1, "parked": 0}
    row = delivery(env, notice)
    assert (row["status"], row["attempts"]) == ("unread", 0)
    assert not any(row[key] for key in ("lease_expires_at", "delivered_at", "read_at", "consumer_kind", "consumer_operation_id"))
    assert rows(env, "SELECT * FROM messages") == before  # No copy in the conversation.
    refused(answer(env, notice, "send_again"), 404, "NOT_FOUND")

    # It has all its tries again, and then the person hears of it again.
    for _ in range(DEFAULT_MAX_DELIVERY_ATTEMPTS):
        pulled, = inbox.pull(agent_id=WORKER, lease_seconds=60)["messages"]
        assert pulled["message_id"] == message_id
        assert parked_kinds(env) == 0
        env.clock.advance(61)
    assert inbox.pull(agent_id=WORKER)["count"] == 0
    again = item(env)
    assert again["attention_id"] != notice["attention_id"] and again["source_id"] == notice["source_id"]
    refused(answer(env, notice, "dismiss"), 404, "NOT_FOUND")  # The old notice does not answer the new one.
    done(answer(env, again, "send_again"), again, "send_again")
    inbox.pull(agent_id=WORKER)
    assert inbox.ack(agent_id=WORKER, message_ids=[message_id])["acknowledged"] == 1
    assert parked_kinds(env) == 0 and len(events(env, "message.read")) == 1


def test_an_agent_that_waits_hears_of_it_as_of_a_new_message(attention_env):
    env = attention_env
    with env.deps.connection_factory.unit_of_work() as uow:
        env.deps.repos.agents.upsert(uow, agent_id="bystander")
    parked(env)
    log, cursor = build_events(env.deps), latest(env)

    def heard(agent):
        return log.event_get_for_workspace(workspace_id="attention-one", agent_id=agent, stream="workspace", cursor=cursor,
                                           filters={"type": "message.created"})["events"]

    notice = item(env)
    done(answer(env, notice, "send_again"), notice, "send_again")
    event, = heard(WORKER)
    assert event["payload"]["message_id"] == notice["message_id"] and event["payload"]["sent_again"] is True
    assert heard("bystander") == []
    # The log still counts one message.
    log_rows = [dict(row, payload=json.loads(row["payload"])) for row in events(env, "message.created")]
    assert len(log_rows) == 2 and message_fanout(log_rows)["total_messages"] == 1


def test_dismiss_ends_the_notice_without_a_receipt(attention_env):
    env, inbox = attention_env, build_inbox(attention_env.deps)
    message_id, = parked(env)
    notice = item(env)
    before = rows(env, "SELECT * FROM messages")
    done(answer(env, notice, "dismiss"), notice, "dismiss")
    assert parked_kinds(env) == 0 and dead_letters(env) == {"unread": 0, "parked": 0}
    row = delivery(env, notice)
    assert (row["status"], row["read_at"], row["attempts"]) == ("read", env.clock.now_iso(), DEFAULT_MAX_DELIVERY_ATTEMPTS)
    refused(answer(env, notice, "dismiss"), 404, "NOT_FOUND")
    refused(answer(env, notice, "send_again"), 404, "NOT_FOUND")
    # The agent does not get it again, and a late confirmation changes nothing.
    assert inbox.pull(agent_id=WORKER)["count"] == 0
    assert inbox.ack(agent_id=WORKER, message_ids=[message_id]) == {"acknowledged": 0, "read_message_ids": []}
    assert delivery(env, notice) == row
    assert events(env, "message.read") == [] and rows(env, "SELECT * FROM messages") == before
    event, = events(env, "message.dismissed")
    assert json.loads(event["target"]) == {"strategy": "direct", "agent_id": "operator"}


def test_the_agent_confirms_first(attention_env):
    env = attention_env
    message_id, = parked(env)
    notice = item(env)
    build_inbox(env.deps).ack(agent_id=WORKER, message_ids=[message_id])
    for action in ("send_again", "dismiss"):
        refused(answer(env, notice, action), 404, "NOT_FOUND")
    assert delivery(env, notice)["status"] == "read"


def test_a_wrong_answer_changes_nothing(attention_env):
    env = attention_env
    parked(env)
    notice = item(env)
    before = delivery(env, notice), latest(env)
    url, good = f"{BASE}/{notice['attention_id']}/delivery", {"action": "dismiss", "source_revision": notice["source_revision"]}
    for body in ({}, {"action": "dismiss"}, {"source_revision": "x"}, good | {"action": "retry"}, good | {"action": None},
                 good | {"source_revision": ""}, good | {"source_revision": 1}, good | {"more": True}):
        assert env.client.post(url, json=body).status_code == 422, body
    assert refused(env.client.post(url, json=good | {"source_revision": "older"}), 409, "CONFLICT")["details"] == {
        "reason": "ATTENTION_REVISION_CHANGED"}
    refused(env.client.post(BASE + "/missing/delivery", json=good), 404, "NOT_FOUND")
    refused(env.client.post(url + "?again=1", json=good), 422, "VALIDATION_ERROR")
    assert (delivery(env, notice), latest(env)) == before


def test_only_the_person_can_answer(attention_env):
    env = attention_env
    parked(env)
    notice = item(env)
    with env.deps.connection_factory.unit_of_work() as uow:
        key = env.app.state.auth.issue_key(uow, agent_id=WORKER)
    env.app.state.operator_auth.configure(**ACCOUNT, local=True)
    with device(env.app, client=("192.0.2.40", 50001)) as remote:
        assert answer(env, notice, "dismiss", client=remote, headers=HEADERS).status_code == 401
        assert answer(env, notice, "dismiss", client=remote, headers={**HEADERS, "x-api-key": key}).status_code == 403
    assert env.client.patch("/api/v1/settings", json={"feature_attention": False}).status_code == 200
    refused(answer(env, notice, "dismiss"), 409, "FEATURE_DISABLED")
    assert delivery(env, notice)["status"] == "parked"


@pytest.mark.parametrize("actions", [("send_again",) * 4, ("dismiss",) * 4, ("send_again", "dismiss") * 2])
def test_two_answers_at_once_act_once(attention_env, actions):
    env = attention_env
    parked(env)
    notice, before = item(env), latest(env)
    with ThreadPoolExecutor(4) as pool:
        codes = sorted(pool.map(lambda action: answer(env, notice, action).status_code, actions))
    assert codes == [200, 404, 404, 404] and latest(env) == before + 1


def test_each_recipient_of_a_group_message_has_its_own_notice(attention_env):
    env, inbox = attention_env, build_inbox(attention_env.deps)
    with env.deps.connection_factory.unit_of_work() as uow:
        env.deps.repos.agents.upsert(uow, agent_id="second")
        env.deps.repos.agents.upsert(uow, agent_id="asker")
    message_id = build_messages(env.deps).create_message(workspace_id="attention-one", from_agent_id="asker",
        body="For both", target={"strategy": "mixed",
            "rules": [{"strategy": "direct", "agent_id": name} for name in (WORKER, "second")]})["message_id"]
    for _ in range(DEFAULT_MAX_DELIVERY_ATTEMPTS + 1):
        for agent in (WORKER, "second"):
            inbox.pull(agent_id=agent, lease_seconds=60)
        env.clock.advance(61)
    found = notices(env)
    assert set(found) == {WORKER, "second"} and dead_letters(env)["parked"] == 2
    done(answer(env, found[WORKER], "send_again"), found[WORKER], "send_again")
    assert set(notices(env)) == {"second"} and dead_letters(env)["parked"] == 1
    assert delivery(env, found["second"])["status"] == "parked"
    assert json.loads(events(env, "message.created")[-1]["target"]) == {"strategy": "direct", "agent_id": WORKER}
    done(answer(env, found["second"], "dismiss"), found["second"], "dismiss")
    assert notices(env) == {} and delivery(env, found[WORKER])["status"] == "unread"
    # The other agent that wrote it hears only of the one that confirms.
    inbox.pull(agent_id=WORKER)
    inbox.ack(agent_id=WORKER, message_ids=[message_id])
    receipts = [json.loads(row["body"]) for row in rows(env, "SELECT body FROM messages WHERE body LIKE '%read_receipt%'")]
    assert len(receipts) == 1 and WORKER in json.dumps(receipts) and "second" not in json.dumps(receipts)


def test_an_agent_that_is_off_or_gone(attention_env):
    env = attention_env
    parked(env)
    before = item(env)
    assert env.client.patch(f"/api/v1/agents/{WORKER}", json={"is_active": False}).status_code == 200
    assert item(env) == before | {"allowed_actions": ["inspect_delivery", "dismiss_delivery"]}
    # A screen from before still has both buttons. The one that makes sense works.
    assert "disabled" in refused(answer(env, before, "send_again"), 422, "VALIDATION_ERROR")["message"]
    assert delivery(env, before)["status"] == "parked"
    done(answer(env, before, "dismiss"), before, "dismiss")

    assert env.client.patch(f"/api/v1/agents/{WORKER}", json={"is_active": True}).status_code == 200
    parked(env)
    notice = item(env)
    assert env.client.delete(f"/api/v1/agents/{WORKER}").status_code == 200
    refused(answer(env, notice, "send_again"), 404, "NOT_FOUND")
    assert parked_kinds(env) == 0


def test_a_message_that_retention_removed(attention_env):
    env = attention_env
    parked(env)
    notice = item(env)
    env.clock.advance(60)
    with env.deps.connection_factory.unit_of_work() as uow:
        assert env.deps.repos.messages.prune_before(uow, cutoff=env.clock.now_iso(), limit=10) == 1
    for action in ("send_again", "dismiss"):
        refused(answer(env, notice, action), 404, "NOT_FOUND")


@pytest.mark.parametrize("action", ["send_again", "dismiss"])
def test_the_other_screens_learn_of_it_at_once(stream_env, action):
    env = stream_env
    parked(env)
    with stream_client(env, headers={"x-api-key": env.key}) as http:
        notice, = http.get(BASE, params={"kind": "delivery_parked"}).json()["data"]["items"]
        with http.stream("GET", STREAM) as response:
            frames = opened(response)
            control(next_event(frames), "attention-reset", "snapshot_required")
            done(answer(env, notice, action, client=http), notice, action)
            control(next_event(frames), "attention-invalidated", "canonical_change")


# -- an agent in a terminal of Nexus ------------------------------------------


def park(world, agent):  # noqa: F811
    with world.deps.connection_factory.unit_of_work() as uow:
        assert uow.connection.execute("UPDATE message_deliveries SET status='parked',attempts=5,consumer_kind='pull' "
                                      "WHERE recipient_agent_id=?", (agent,)).rowcount == 1


def send_again(client):
    notice, = data(client.get(BASE, params={"kind": "delivery_parked"}))["items"]
    done(client.post(f"{BASE}/{notice['attention_id']}/delivery",
                     json={"action": "send_again", "source_revision": notice["source_revision"]}), notice, "send_again")


@posix_only
@pytest.mark.parametrize("had_a_turn", [True, False])
def test_the_harness_of_an_agent_gets_it_again(world, had_a_turn):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", nexus_tools=False, answers_messages=had_a_turn)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        message_id = world.send("asker", agent, "Is the build green?")
        if had_a_turn:
            world.wait(lambda: world.turns() == ["answered"])
        else:
            assert world.turns() == []
            with world.deps.connection_factory.unit_of_work() as uow:
                uow.connection.execute("UPDATE agent_console_profiles SET answers_messages=1 WHERE agent_id=?", (agent,))
        park(world, agent)
        count = len(world.answers("asker"))
        send_again(client)
        world.wait(lambda: len(world.answers("asker")) == count + 1)
        assert world.answers("asker")[-1] == (f"Answer {count + 1} to: Is the build green?", message_id)
        world.wait(lambda: world.turns() == ["answered"])
        assert parked_kinds_of(client) == 0


def turn_number(world):  # noqa: F811
    with world.deps.connection_factory.unit_of_work(write=False) as uow:
        return uow.connection.execute("SELECT turn_id FROM agent_console_turns").fetchone()[0]


@posix_only
def test_an_open_terminal_gets_it_again(world):  # noqa: F811
    """It ignores a turn that it already had."""
    with world.client() as client:
        agent = opened_console(world, client)
        world.send("asker", agent, "Is the build green?")
        world.wait(lambda: world.turns() == ["answered"] and unread(world, agent) == 0)
        before = turn_number(world)
        park(world, agent)
        send_again(client)
        world.wait(lambda: world.turns() == ["answered"] and unread(world, agent) == 0)
        assert turn_number(world) != before
        first, second = received(client, agent, 2)
        assert first == second and "Is the build green?" in first
        client.post(f"/api/v1/consoles/{agent}/end")


@posix_only
def test_a_final_message_still_brings_no_answer_to_its_sender(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", nexus_tools=False, answers_messages=False)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "The build is green", no_reply=True)
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE agent_console_profiles SET answers_messages=1 WHERE agent_id=?", (agent,))
        park(world, agent)
        send_again(client)
        world.wait(lambda: world.turns() == ["answered"])
        assert world.answers("asker") == [] and len(world.answers("operator")) == 1


def parked_kinds_of(client):
    return data(client.get(BASE, params={"kind": "delivery_parked"}))["total"]


def test_a_turn_that_runs_is_not_started_twice(world):  # noqa: F811
    repository = SqliteAgentConsoleRepository()
    with world.client() as client:
        agent = world.agent(client, "Reviewer", answers_messages=False)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        message_id = world.send("asker", agent, "Hello")

        def turn(state, answers):
            with world.deps.connection_factory.unit_of_work() as uow:
                uow.connection.execute("DELETE FROM agent_console_turns")
                uow.connection.execute("UPDATE agent_console_profiles SET answers_messages=?", (answers,))
                if state:
                    uow.connection.execute("INSERT INTO agent_console_turns(agent_id,message_id,state,final,created_at,started_at) "
                                           "VALUES(?,?,?,1,'2026-01-01T00:00:00Z','2026-01-01T00:00:00Z')", (agent, message_id, state))
                known = repository.reopen_turn(uow, agent_id=agent, message_id=message_id)
                found = [tuple(row) for row in uow.connection.execute("SELECT state,final,started_at FROM agent_console_turns")]
                uow.connection.execute("DELETE FROM agent_console_turns")
                return known, found

        assert turn("running", 1) == (True, [("running", 1, "2026-01-01T00:00:00Z")])
        assert turn("skipped", 1) == (True, [("waiting", 1, "2026-01-01T00:00:00Z")])  # That start counts for the hour.
        assert turn("answered", 0) == (True, [("answered", 1, "2026-01-01T00:00:00Z")])  # It does not answer messages any more.
        assert turn(None, 1) == (False, [])
