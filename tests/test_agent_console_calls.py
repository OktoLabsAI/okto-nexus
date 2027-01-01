"""One agent starts a separate session of another agent, which answers and ends."""

from __future__ import annotations

import json
import os
import time

import pytest
from console_harness import harness_arguments
from test_agent_console_answers import World, item, opened, received, unread, world  # noqa: F401

from okto_nexus.adapters.inbound.mcp.tools.identity import (
    build_service as build_identity,
)
from okto_nexus.domain.agent_console import ConsoleProfile, refusal
from okto_nexus.errors import OktoNexusError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


def direct(agent):
    return {"strategy": "direct", "agent_id": agent}


def hand(world, sender, agent, payload, **extra):
    return world.handoffs.handoff_create(project_root=str(world.project), from_agent_id=sender, payload=payload,
                                         visibility="private", target=direct(agent), stateless=True, **extra)["handoff_id"]


def handoff(world, handoff_id, agent="asker"):
    return world.handoffs.handoff_get(project_root=str(world.project), handoff_id=handoff_id, agent_id=agent)


@pytest.fixture
def callee(world):  # noqa: F811
    """A closed agent that only accepts calls: it does not receive messages at once."""
    with world.client() as client:
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.agent(client, "Reviewer", answers_messages=False, accepts_calls=True)
        yield client


def test_a_message_starts_a_session_that_answers_and_ends(world, callee):  # noqa: F811
    asked = world.send("asker", "reviewer", "Is this safe?", stateless=True)
    world.wait(lambda: world.answers("asker"))
    assert world.answers("asker") == [("Answer 0 to: Is this safe?", asked)]
    world.wait(lambda: world.turns() == ["answered"])
    row = item(callee, "reviewer")
    assert row["conversations"] == [] and row["calls"] == 0 and unread(world, "reviewer") == 0
    # Without the option on the message, it waits in the inbox as before.
    world.send("asker", "reviewer", "When you can.")
    assert world.turns() == ["answered"] and unread(world, "reviewer") == 1


def test_the_answer_of_a_handoff_is_its_result(world, callee):  # noqa: F811
    work = hand(world, "asker", "reviewer", "Check the cart.")
    world.wait(lambda: handoff(world, work)["status"] == "COMPLETED")
    done = handoff(world, work)
    assert done["result"] == "Answer 0 to: Check the cart." and done["claimed_by"] == "reviewer"
    notice = json.loads(world.answers("asker")[0][0])
    assert notice["kind"] == "handoff.completed" and notice["result"] == done["result"]
    world.wait(lambda: world.turns() == ["answered"])
    assert unread(world, "reviewer") == 0 and world.answers("operator") == []


def test_the_result_enters_the_open_terminal_of_the_agent_that_asked(world, callee):  # noqa: F811
    agent = opened(world, callee, name="Builder")
    hand(world, agent, "reviewer", "Check the cart.")
    notice = received(callee, agent, 1)[0]
    assert "handoff.completed" in notice and "Answer 0 to: Check the cart." in notice


def test_calls_run_at_the_same_time_and_beside_the_terminal(world, callee):  # noqa: F811
    assert callee.post("/api/v1/consoles/reviewer/open", json={}).status_code == 200
    for number in range(3):
        world.send("asker", "reviewer", f"take long {number}", stateless=True)
    world.wait(lambda: item(callee, "reviewer")["calls"] == 3)
    row = item(callee, "reviewer")
    assert world.turns() == ["running"] * 3 and row["open_conversation"] and row["answering"] is False
    # Stop ends the terminal and every session, and each sender knows it.
    assert callee.post("/api/v1/consoles/reviewer/end").json()["data"]["ended"] is True
    world.wait(lambda: world.turns() == ["failed"] * 3 and len(world.answers("asker")) == 3)
    assert all("stopped by the operator" in text for text, _ in world.answers("asker"))


def test_the_sender_learns_at_once_that_nobody_will_answer(world, callee):  # noqa: F811
    world.agent(callee, "Quiet", answers_messages=True, accepts_calls=False)
    for recipient in ("quiet", "asker"):
        for call in (lambda who: world.send("reviewer", who, "Hello", stateless=True),
                     lambda who: hand(world, "reviewer", who, "Hello")):
            with pytest.raises(OktoNexusError) as error:
                call(recipient)
            assert error.value.code == "CONFLICT" and "without stateless" in error.value.message
    with pytest.raises(OktoNexusError):
        world.send("reviewer", "reviewer", "Hello", stateless=True)
    assert world.turns() == [] and unread(world, "quiet") == 0  # Nothing was stored.
    # The person owns the agents, so the person can always ask one.
    asked = callee.post("/api/v1/consoles/quiet/ask", json={"text": "Hello", "stateless": True})
    assert asked.status_code == 200
    world.wait(lambda: world.answers("operator"))


@pytest.mark.parametrize("accepts", (True, False))
def test_an_answer_goes_to_the_conversation_that_asked(world, callee, accepts):  # noqa: F811
    """Separate sessions are for new tasks. One would not know what it asked."""
    agent = opened(world, callee, name="Builder", accepts_calls=accepts)
    asked = world.send(agent, "asker", "Which color?")
    answer = dict(parent_message_id=asked, stateless=True)
    sent = world.messages.create_message(project_root=str(world.project), from_agent_id="asker", body="Blue.",
                                         target=direct(agent), **answer)
    assert "stateless" not in sent and sent["recipients"] == [agent]
    assert "Blue." in received(callee, agent, 1)[0]
    # Without "Receive messages at once" the answer waits in the inbox of the agent.
    asked = world.send("reviewer", "asker", "Which size?")
    world.send("asker", "reviewer", "Large.", parent_message_id=asked, stateless=True)
    world.wait(lambda: world.turns() == ["answered"])
    assert unread(world, "reviewer") == 1
    # A new task below an answer is a task, so it starts a session.
    asked = world.send("asker", "reviewer", "Is it ready?")
    told = world.send("reviewer", "asker", "Yes.", parent_message_id=asked)
    world.send("asker", "reviewer", "Then check it.", parent_message_id=told, stateless=True)
    world.wait(lambda: "Answer 0 to: Then check it." in [text for text, _ in world.answers("asker")])


def test_a_group_receives_calls_only_where_they_are_accepted(world, callee):  # noqa: F811
    sent = world.messages.create_message(project_root=str(world.project), from_agent_id="asker", body="Status?",
        stateless=True, target={"strategy": "mixed", "rules": [direct("reviewer"), direct("operator")]})
    assert sent["stateless"] == ["reviewer"] and sorted(sent["recipients"]) == ["operator", "reviewer"]
    world.wait(lambda: len(world.answers("asker")) == 1)


@pytest.mark.parametrize("extra", ({"acceptance_criteria": ["It works."]}, {"depends_on": ["hof_1"]}))
def test_a_stateless_handoff_ends_with_one_answer(world, callee, extra):  # noqa: F811
    with pytest.raises(OktoNexusError) as error:
        hand(world, "asker", "reviewer", "Hello", **extra)
    assert "starts at once" in error.value.message
    with pytest.raises(OktoNexusError):
        world.handoffs.handoff_create(project_root=str(world.project), from_agent_id="asker", payload="Hello",
                                      visibility="public", target={"strategy": "broadcast"}, stateless=True)


def test_a_failure_and_a_refusal_reject_the_handoff(world, callee):  # noqa: F811
    broken = hand(world, "asker", "reviewer", "break")
    world.wait(lambda: handoff(world, broken)["status"] == "REJECTED")
    assert "Your account has no credit." in handoff(world, broken)["rejected_reason"]
    assert refusal("CANNOT_DO: I have no access.") == "I have no access."
    assert refusal("CANNOT_DO") == "No reason given." and refusal("I CANNOT_DO it") is None


def test_the_claim_does_not_expire_while_the_session_works(world, callee):  # noqa: F811
    work = hand(world, "asker", "reviewer", "take long")
    world.wait(lambda: handoff(world, work)["status"] == "CLAIMED")

    def expire():
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE handoffs SET lease_expires_at = '2020-01-01T00:00:00.000000Z' WHERE status = 'CLAIMED'")

    expire()
    assert handoff(world, work)["status"] == "CLAIMED"
    callee.post("/api/v1/consoles/reviewer/end")
    world.wait(lambda: handoff(world, work)["status"] == "REJECTED")
    assert "stopped by the operator" in handoff(world, work)["rejected_reason"]


def test_a_handoff_that_the_sender_took_back_does_not_start(world, callee, monkeypatch):  # noqa: F811
    monkeypatch.setattr("okto_nexus.application.agent_console_answers.MAX_PARALLEL", 0)
    work = hand(world, "asker", "reviewer", "Check the cart.")
    time.sleep(0.3)
    assert world.turns() == ["waiting"] and handoff(world, work)["status"] == "OPEN"
    world.handoffs.handoff_cancel(project_root=str(world.project), handoff_id=work, agent_id="asker")
    monkeypatch.setattr("okto_nexus.application.agent_console_answers.MAX_PARALLEL", 4)
    world.deps.console_answers.wake()
    world.wait(lambda: world.turns() == ["skipped"])
    assert world.answers("asker") == []


def test_a_server_stop_rejects_the_handoff(world):  # noqa: F811
    with world.client() as client:
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.agent(client, "Reviewer", answers_messages=False, accepts_calls=True)
        work = hand(world, "asker", "reviewer", "take long")
        world.wait(lambda: (world.root / "claude" / "started").exists())
    again = World(world.root)
    with again.client():
        again.wait(lambda: again.turns() == ["failed"])
        assert "Nexus stopped" in handoff(again, work)["rejected_reason"]


def test_other_agents_see_who_they_can_call(world, callee):  # noqa: F811
    world.agent(callee, "Inbox", answers_messages=False)
    world.agent(callee, "Builder", answers_messages=True)
    seen = {row["agent_id"]: (row["presence"], row["connection"])
            for row in build_identity(world.deps).agent_list(caller_agent_id="reviewer")}
    assert seen["reviewer"] == seen["builder"] == ("present", {"location": "local", "status": "Available"})
    assert seen["inbox"][1] == seen["asker"][1] == {"location": "local", "status": "Inbox only"}
    you_can = {row["agent_id"]: row.get("you_can") for row in build_identity(world.deps).agent_list(caller_agent_id="asker")}
    assert you_can["reviewer"] == ["message_create", "handoff_create", "stateless"]
    assert you_can["builder"] == you_can["inbox"] == ["message_create", "handoff_create"] and you_can["asker"] is None
    rows = {row["agent_id"]: row for row in callee.get("/api/v1/agents").json()["data"]["items"]}
    assert rows["reviewer"]["connection"]["hosts"] == [] and rows["reviewer"]["presence"] == "present"


def test_the_harness_learns_when_to_call_and_when_its_session_ends():
    def system(session, **changes):
        arguments = harness_arguments(ConsoleProfile("reviewer", "work_1", "pi", **changes), session, tools=True)
        return arguments[arguments.index("--append-system-prompt") + 1]

    assert "set stateless to true" in system("id") and "ends with your final answer" not in system("id")
    assert "set stateless to true" not in system(None) and "ends with your final answer" in system(None)
    assert "arrives later in your inbox" in system("id") and "inbox_ack" in system("id")
    assert "arrives later in this conversation" in system("id", answers_messages=True)


def test_the_upgrade_keeps_who_already_answered_calls(tmp_path):
    import sqlite3
    from pathlib import Path

    import okto_nexus
    script = (Path(okto_nexus.__file__).parent / "migrations" / "196_agent_console_calls.sql").read_text()
    database = sqlite3.connect(tmp_path / "old.db")
    database.executescript("CREATE TABLE agent_console_profiles (agent_id TEXT, answers_messages INTEGER);"
                           "CREATE TABLE agent_console_turns (turn_id INTEGER);"
                           "INSERT INTO agent_console_profiles VALUES ('a', 1), ('b', 0);" + script)
    assert database.execute("SELECT agent_id, accepts_calls FROM agent_console_profiles").fetchall() == [("a", 1), ("b", 0)]
