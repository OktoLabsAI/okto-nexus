"""Persistent agents answer messages in the conversation that the terminal uses."""

from __future__ import annotations

import os
import sys
import time

import pytest
from console_harness import HARNESS
from fastapi.testclient import TestClient

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.mcp.tools.messages import build_service
from okto_nexus.adapters.outbound.sqlite.agent_console import (
    SqliteAgentConsoleRepository,
)
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.domain import agent_console
from okto_nexus.domain.agent_console import (
    ConsoleProfile,
    fit_answer,
    harness_arguments,
    turn_answer,
)
from okto_nexus.errors import OktoNexusError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


class World:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.project = tmp_path / "shop"
        self.project.mkdir(exist_ok=True)
        self.deps = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
        self.messages = build_service(self.deps, register_approval_executor=False)

    def client(self):
        return TestClient(build_app(self.deps), base_url="http://127.0.0.1:8202", client=("127.0.0.1", 50000))

    def agent(self, client, name, **changes):
        body = {"name": name, "harness": "claude_code", "project_root": str(self.project), "answers_messages": True}
        created = client.post("/api/v1/consoles", json=body | changes)
        assert created.status_code == 200, created.text
        return created.json()["data"]["agent_id"]

    def send(self, sender, recipient, body, **extra):
        return self.messages.create_message(project_root=str(self.project), from_agent_id=sender, body=body,
                                            target={"strategy": "direct", "agent_id": recipient}, **extra)["message_id"]

    def answers(self, agent_id):
        with self.deps.connection_factory.unit_of_work(write=False) as uow:
            return [tuple(row) for row in uow.connection.execute(
                "SELECT m.body, m.parent_message_id FROM messages m JOIN message_deliveries d USING (message_id) "
                "WHERE d.recipient_agent_id = ? AND m.body NOT LIKE '%read_receipt%' ORDER BY m.rowid", (agent_id,))]

    def turns(self):
        with self.deps.connection_factory.unit_of_work(write=False) as uow:
            return [row[0] for row in uow.connection.execute("SELECT state FROM agent_console_turns ORDER BY turn_id")]

    def wait(self, check, seconds=8):
        deadline = time.monotonic() + seconds
        while not (value := check()):
            assert time.monotonic() < deadline, (self.turns(), self.answers("asker"))
            time.sleep(0.05)
        return value


@pytest.fixture
def world(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "claude"
    program.write_text(HARNESS.replace("{python}", sys.executable), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    return World(tmp_path)


def item(client, agent_id):
    return next(row for row in client.get("/api/v1/consoles").json()["data"]["items"] if row["agent_id"] == agent_id)


def test_messages_and_the_terminal_share_one_conversation(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        first = world.send("asker", agent, "Is the build green?")
        world.wait(lambda: world.answers("asker"))
        assert world.answers("asker") == [("Answer 1 to: Is the build green?", first)]
        world.send("asker", agent, "And now?")
        world.wait(lambda: len(world.answers("asker")) == 2)
        assert world.answers("asker")[1][0] == "Answer 2 to: And now?"
        world.wait(lambda: world.turns() == ["answered", "answered"])
        row = item(client, agent)
        assert len(row["conversations"]) == 1 and not row["answering"] and row["waiting_messages"] == 0
        # The terminal opens the same conversation. New messages wait for it.
        opened = client.post(f"/api/v1/consoles/{agent}/open", json={}).json()["data"]["conversation"]
        assert opened == row["conversations"][0]["id"]
        world.send("asker", agent, "Still there?")
        time.sleep(0.5)
        assert world.turns()[-1] == "waiting" and item(client, agent)["waiting_messages"] == 1
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: len(world.answers("asker")) == 3)
        assert world.answers("asker")[2][0] == "Answer 3 to: Still there?"


def test_a_stateless_request_leaves_no_trace_and_does_not_wait(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post(f"/api/v1/consoles/{agent}/open", json={})
        asked = client.post(f"/api/v1/consoles/{agent}/ask", json={"text": "Summarize the diff", "stateless": True})
        assert asked.status_code == 200, asked.text
        world.wait(lambda: world.answers("operator"))
        assert world.answers("operator")[0][0] == "Answer 0 to: Summarize the diff"
        assert item(client, agent)["conversations"] == []
        path = f"/api/v1/consoles/{agent}/answers/" + asked.json()["data"]["message_id"]
        world.wait(lambda: client.get(path).json()["data"] == {
            "state": "answered", "answer": "Answer 0 to: Summarize the diff"})
        assert client.get(path + "x").status_code == 404


def test_answers_notices_and_final_messages_start_nobody(world):
    with world.client() as client:
        one, two = world.agent(client, "One"), world.agent(client, "Two")
        world.send(one, two, "Please check")
        world.wait(lambda: world.turns() == ["answered"])
        world.send(one, two, "Thanks", no_reply=True)
        world.send(one, one, "A note to myself")
        time.sleep(0.6)
        assert world.turns() == ["answered"] and len(world.answers(one)) == 2
        world.send(one, two, "stay quiet")
        world.wait(lambda: world.turns() == ["answered", "answered"])
        assert len(world.answers(one)) == 2


def test_only_an_agent_that_answers_messages_receives_a_turn(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer", answers_messages=False)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "Hello")
        assert world.turns() == []
        refused = client.post(f"/api/v1/consoles/{agent}/ask", json={"text": "Hello"})
        assert refused.status_code == 409


def test_a_failure_tells_the_sender_why(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "break")
        world.wait(lambda: world.answers("asker"))
        assert "Your account has no credit." in world.answers("asker")[0][0]
        world.wait(lambda: world.turns() == ["failed"])


def test_the_terminal_waits_for_an_answer_that_a_person_can_stop(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "take long")
        world.wait(lambda: (world.root / "claude" / "started").exists())
        refused = client.post(f"/api/v1/consoles/{agent}/open", json={})
        assert refused.status_code == 409 and refused.json()["error"]["details"] == {"answering": True}
        assert item(client, agent)["answering"] is True
        assert client.post(f"/api/v1/consoles/{agent}/end").json()["data"]["ended"] is True
        world.wait(lambda: world.turns() == ["failed"])
        assert "stopped by the operator" in world.answers("asker")[0][0]
        assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200


def test_a_server_stop_is_reported_and_not_repeated(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "take long")
        world.wait(lambda: (world.root / "claude" / "started").exists())
    assert world.turns() == ["running"]
    (world.root / "claude" / "started").unlink()
    again = World(world.root)
    with again.client():
        again.wait(lambda: again.turns() == ["failed"])
        assert "Nexus stopped" in again.answers("asker")[0][0]
        assert not (world.root / "claude" / "started").exists()


def test_an_hourly_limit_protects_the_account(world, monkeypatch):
    for module in ("okto_nexus.application.agent_console", "okto_nexus.application.agent_console_answers"):
        monkeypatch.setattr(module + ".MAX_TURNS_PER_WINDOW", 1)
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "one")
        world.send("asker", agent, "two")
        world.wait(lambda: world.turns() == ["answered", "waiting"])
        time.sleep(0.4)
        assert world.turns() == ["answered", "waiting"] and item(client, agent)["answers_paused"] is True


def test_a_message_that_someone_already_read_is_skipped(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        client.post(f"/api/v1/consoles/{agent}/open", json={})
        message = world.send("asker", agent, "Hello")
        world.deps.console_answers._inbox.ack(agent_id=agent, message_ids=[message])
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: world.turns() == ["skipped"])


def test_a_reset_that_keeps_agents_keeps_their_console():
    from okto_nexus.application.database_reset import AGENT_CONFIGURATION_TABLES
    assert {"agent_console_profiles", "agent_native_sessions"} <= AGENT_CONFIGURATION_TABLES
    assert "agent_console_turns" not in AGENT_CONFIGURATION_TABLES
    assert SqliteAgentConsoleRepository is not None and agent_console.MAX_TURNS_PER_WINDOW == 60


def test_turn_arguments_and_answers():
    pi = ConsoleProfile("a", "w", "pi")
    assert harness_arguments(pi, "id", turn=True) == ("--print", "--session-id", "id")
    assert harness_arguments(pi, None, turn=True) == ("--print", "--no-session")
    claude = ConsoleProfile("a", "w", "claude_code", permission_mode="plan")
    assert harness_arguments(claude, "id", resume=True, turn=True) == (
        "--print", "--output-format", "json", "--resume", "id", "--permission-mode", "plan")
    assert turn_answer("pi", " done \n", 0) == "done"
    for output, code in (("", 0), ("text", 0), ('{"is_error": true, "result": "no"}', 0), ('{"result": "x"}', 1)):
        with pytest.raises(OktoNexusError):
            turn_answer("claude_code", output, code)
    long = fit_answer("ação " * 100, 200)
    assert len(long.encode()) <= 200 and long.endswith("conversation.]")
    assert fit_answer("short", 200) == "short"
