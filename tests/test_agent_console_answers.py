"""Persistent agents answer messages in the conversation that the terminal uses."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
import time

import pytest
from console_harness import HARNESS, harness_arguments
from fastapi.testclient import TestClient
from nexus_connector_core.console.errors import ConsoleError
from nexus_connector_core.console.harness import turn_answer
from nexus_connector_core.console.inboxes import PosixConsoleInboxes
from nexus_connector_core.console.turns import PosixHarnessTurns

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.mcp.tools.handoff import (
    build_service as build_handoffs,
)
from okto_nexus.adapters.inbound.mcp.tools.messages import build_service
from okto_nexus.adapters.outbound.sqlite.agent_console import (
    SqliteAgentConsoleRepository,
)
from okto_nexus.application import agent_console_answers
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.domain import agent_console
from okto_nexus.domain.agent_console import (
    ConsoleProfile,
    ConsoleTurn,
    fit_answer,
    live_prompt,
)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


class World:
    def __init__(self, tmp_path):
        self.root = tmp_path
        self.project = tmp_path / "shop"
        self.project.mkdir(exist_ok=True)
        self.start_again()

    def start_again(self):
        """Another Nexus process with the same data."""
        before = getattr(self, "deps", None)
        self.deps = bootstrap({}, ["--home", str(self.root / "home"), "--embedding-mode", "off"])
        if before is not None:
            self.deps.config = before.config
        self.messages = build_service(self.deps, register_approval_executor=False)
        self.handoffs = build_handoffs(self.deps, register_approval_executor=False)

    def client(self):
        return TestClient(build_app(self.deps, bind_port=8202), base_url="http://127.0.0.1:8202", client=("127.0.0.1", 50000))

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
        agent = world.agent(client, "Reviewer", nexus_tools=False)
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
        # The terminal opens the same conversation. New messages wait for it,
        # because a harness without the Nexus tools could not answer them.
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


def test_the_answer_goes_at_once_to_the_agent_that_asked(world):
    with world.client() as client:
        one, two = world.agent(client, "One"), world.agent(client, "Two")
        asked = world.send(one, two, "Which port is free?")
        world.wait(lambda: world.turns() == ["answered", "answered"])
        answer = "Answer 1 to: Which port is free?"
        assert world.answers(one) == [(answer, asked)] and unread(world, one) == 0
        # What the first agent says about it is for the person. Nobody answers again.
        assert [body for body, _ in world.answers("operator")] == [f"Answer 1 to: {answer}"]
        time.sleep(0.6)
        assert world.turns() == ["answered", "answered"] and len(world.answers(two)) == 1
        history = client.get("/api/v1/messages", params={"agent": one, "include_body": "true"}).json()["data"]["items"]
        assert {(row["from_agent_id"], row["deliveries"][0]["recipient_agent_id"]) for row in history} == {
            (one, two), (two, one), (one, "operator")}


def test_a_final_message_reaches_the_agent_and_nothing_goes_back(world):
    with world.client() as client:
        one, two = world.agent(client, "One"), world.agent(client, "Two")
        world.send(one, two, "The build is green", no_reply=True)
        world.wait(lambda: world.turns() == ["answered"])
        assert world.answers(one) == [] and unread(world, two) == 0
        assert [body for body, _ in world.answers("operator")] == ["Answer 1 to: The build is green"]
        world.send(one, one, "A note to myself")
        world.send(one, two, "stay quiet", no_reply=True)
        world.wait(lambda: world.turns() == ["answered", "answered"])
        assert len(world.answers("operator")) == 1


def test_a_new_agent_answers_messages_and_a_change_says_what_it_wants(world):
    definition = {"harness": "claude_code", "project_root": str(world.project)}
    with world.client() as client:
        def answers():
            return {agent["agent_id"]: agent["answers_messages"] for agent in client.get("/api/v1/consoles").json()["data"]["items"]}

        for name, sent in (("Reviewer", {}), ("Quiet", {"answers_messages": False})):
            assert client.post("/api/v1/consoles", json=definition | {"name": name} | sent).status_code == 200
        assert answers() == {"reviewer": True, "quiet": False}
        assert client.put("/api/v1/consoles/quiet/profile", json=definition).status_code == 200
        assert answers()["quiet"] is False
        # The form shows the choice only when System settings says so.
        shown = lambda: client.get("/api/v1/consoles").json()["data"]["message_choice"]  # noqa: E731
        assert shown() is False
        assert client.patch("/api/v1/settings", json={"console_message_choice": True}).status_code == 200
        assert shown() is True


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
        "--print", "--output-format", "json", "--resume", "id", "--system-prompt-snapshot", "off",
        "--permission-mode", "plan")
    assert turn_answer("pi", " done \n", 0) == "done"
    for output, code in (("", 0), ("text", 0), ('{"is_error": true, "result": "no"}', 0), ('{"result": "x"}', 1)):
        with pytest.raises(ConsoleError):
            turn_answer("claude_code", output, code)
    long = fit_answer("ação " * 100, 200)
    assert len(long.encode()) <= 200 and long.endswith("conversation.]")
    assert fit_answer("short", 200) == "short"


# -- a message enters the open terminal ---------------------------------


def unread(world, agent_id):
    with world.deps.connection_factory.unit_of_work(write=False) as uow:
        return uow.connection.execute(
            "SELECT COUNT(*) FROM message_deliveries d JOIN messages m USING (message_id) WHERE d.recipient_agent_id = ? "
            "AND d.status = 'unread' AND m.body NOT LIKE '%read_receipt%'", (agent_id,)).fetchone()[0]


def opened(world, client, name="Reviewer", **changes):
    agent = world.agent(client, name, **changes)
    client.post("/api/v1/agents", json={"agent_id": "asker"})
    assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200
    return agent


def received(client, agent, count, *, whole=False):
    """What the harness got from its hook, as its terminal shows it. ``whole``: with everything else."""
    text = ""
    with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream",
                                  headers={"origin": "http://127.0.0.1:8202"}) as ws:
        while len(found := re.findall(r"WOKEN (\".*?\")\r?\n", text)) < count:
            message = ws.receive()
            text += (message.get("bytes") or b"").decode(errors="replace")
    return text if whole else [json.loads(item) for item in found]


def test_the_reason_of_a_harness_that_cannot_start_reaches_the_sender(tmp_path):
    def run(script):
        return asyncio.run(PosixHarnessTurns().run(command=("/bin/sh", "-c", script), directory=str(tmp_path),
                                                   prompt="", environment={}))
    assert run("echo No conversation found >&2; exit 1") == ("No conversation found\n", 1)
    assert run("echo a warning >&2; echo done") == ("done\n", 0)
    text, code = run("head -c 300000 /dev/zero | tr '\\0' x >&2; echo the end >&2; exit 2")
    assert code == 2 and len(text) <= 2000 and text.endswith("the end\n")


def test_a_message_enters_the_open_conversation_at_once(world):
    with world.client() as client:
        agent = opened(world, client)
        first = world.send("asker", agent, "Is the build green?")
        world.send("asker", agent, "And the tests?", no_reply=True)
        one, two = received(client, agent, 2)
        assert one == ("Message from asker, received through Okto Nexus.\n\nIs the build green?\n\n"
                       f"(sender: asker, message: {first})\n\nThe sender does not see this terminal. Send your answer with "
                       f'message_create, workspace_id "{item(client, agent)["workspace_id"]}", parent_message_id "{first}" '
                       "and no_reply true, unless you need something back.")
        assert "And the tests?" in two and two.endswith("no answer is necessary)")
        world.wait(lambda: world.turns() == ["answered", "answered"] and unread(world, agent) == 0)
        assert world.answers("asker") == []  # The agent answers with its tools.
        assert item(client, agent)["open_conversation"] is not None


@pytest.fixture
def quick_reminders(monkeypatch):
    monkeypatch.setattr(agent_console_answers, "_ANSWER_LOOK_SECONDS", 0.1)
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 0.3)


def reminded(world):
    """The messages of the person in open terminals that still need an answer."""
    return [entry.turn.message_id for entry in world.deps.console_answers._console.unanswered.values()]


def asked(client, agent, text, **extra):
    return client.post(f"/api/v1/consoles/{agent}/ask", json={"text": text, **extra}).json()["data"]["message_id"]


def test_an_answer_that_stays_in_the_terminal_is_asked_for_once(world, quick_reminders):
    with world.client() as client:
        agent = opened(world, client)
        # A read receipt goes to the sender in the name of the agent. It is not its answer.
        message = asked(client, agent, "What is open? Please stay in your terminal.")
        one, two = received(client, agent, 2)
        call = f'parent_message_id "{message}" and no_reply true'
        assert "What is open?" in one and one.endswith(f"{call}, unless you need something back.")
        assert two.startswith("Reminder for a message from ") and "received through Okto Nexus" in two
        assert f"(sender: operator, message: {message})" in two and call in two
        world.wait(lambda: reminded(world) == [])
        assert item(client, agent)["answer_pending"] is False
        # The terminal still shows the request of the person, and no second turn counts for the hourly limit.
        assert item(client, agent)["activity"]["tasks"][0]["text"] == "What is open? Please stay in your terminal."
        assert world.turns() == ["answered"]
        time.sleep(1)
        world.send("asker", agent, "The next one.", no_reply=True)
        assert "The next one." in received(client, agent, 3)[2]


def test_only_an_answer_of_the_agent_to_the_person_ends_the_wait(world, quick_reminders, monkeypatch):
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 60)  # So no reminder ends it.
    with world.client() as client:
        agent = opened(world, client)
        world.send("asker", agent, "Another agent asks. Please stay in your terminal.")
        received(client, agent, 1)
        assert reminded(world) == []
        first = asked(client, agent, "Ready? Please stay in your terminal.")
        received(client, agent, 2)
        world.wait(lambda: reminded(world) == [first])
        assert item(client, agent)["answer_pending"] is True
        world.send(agent, "operator", json.dumps({"kind": "handoff.completed", "handoff_id": "hof_1"}), no_reply=True)
        world.send(agent, "asker", "The person wants to know it.", parent_message_id=first)
        separate = asked(client, agent, "Outside the conversation?", stateless=True)
        world.wait(lambda: separate in [parent for _, parent in world.answers("operator")])
        time.sleep(0.5)
        assert reminded(world) == [first]
        second = asked(client, agent, "And now? Please stay in your terminal.")
        received(client, agent, 3)
        world.wait(lambda: reminded(world) == [second])  # One answer can cover both, so only the last one waits.
        world.send(agent, "operator", "Yes to the first.", no_reply=True, parent_message_id=first)
        time.sleep(0.5)
        assert reminded(world) == [second]
        world.send(agent, "operator", "Yes to the second.", no_reply=True, parent_message_id=second)
        world.wait(lambda: reminded(world) == [])
        third = asked(client, agent, "The last one. Please stay in your terminal.")
        received(client, agent, 4)
        world.wait(lambda: reminded(world) == [third])
        world.send(agent, "operator", "An answer without a number.", no_reply=True)
        world.wait(lambda: reminded(world) == [])
        fourth = asked(client, agent, "One more.")
        world.wait(lambda: reminded(world) == [fourth])
    assert reminded(world) == []  # After a stop or a reset, this message can be gone.


def test_a_harness_that_works_or_ended_gets_no_reminder(world, quick_reminders):
    with world.client() as client:
        agent = opened(world, client)
        message = asked(client, agent, "How long does it take?")  # The harness does not tell that it ended.
        assert len(received(client, agent, 1)) == 1
        time.sleep(1)
        assert reminded(world) == [message] and item(client, agent)["activity"]["state"] == "working"
        # A new start of the same conversation tells at once that it is idle.
        client.post(f"/api/v1/consoles/{agent}/end")
        assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200
        world.wait(lambda: reminded(world) == [])
        asked(client, agent, "How long now?")
        world.wait(lambda: len(reminded(world)) == 1)
        # Another conversation never had this message.
        assert client.post(f"/api/v1/consoles/{agent}/open", json={"conversation": "new"}).status_code == 200
        world.wait(lambda: reminded(world) == [])
        asked(client, agent, "And this?")
        world.wait(lambda: len(reminded(world)) == 1)
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: reminded(world) == [])


def test_a_person_at_the_terminal_needs_no_reminder(world, quick_reminders, monkeypatch):
    """They see the answer there, and a key can also stop the work."""
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 60)
    with world.client() as client:
        agent = opened(world, client)
        message = asked(client, agent, "What is open? Please stay in your terminal.")
        received(client, agent, 1)
        time.sleep(0.5)
        assert reminded(world) == [message]
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream",
                                      headers={"origin": "http://127.0.0.1:8202"}) as ws:
            # A window tells by itself that the person looks at it or goes away, and what kind of terminal it is.
            for report in ("\x1b[I", "\x1b[O", "\x1b[?1;2c\x1b[12;40R", "\x1b]11;rgb:0000/0000/0000\x1b\\"):
                ws.send_text(json.dumps({"type": "input", "data": report}))
            time.sleep(0.5)
            assert reminded(world) == [message]
            ws.send_text(json.dumps({"type": "input", "data": "\x1b"}))
            world.wait(lambda: reminded(world) == [])


def test_an_agent_that_waits_for_another_one_gets_the_reminder_after_its_answer(world, quick_reminders, monkeypatch):
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 60)
    with world.client() as client:
        agent = opened(world, client)
        helper = opened(world, client, "Helper")
        message = asked(client, agent, "Ask the helper. Please stay in your terminal.")
        world.wait(lambda: reminded(world) == [message])
        question = world.send(agent, helper, "Which port is free?")
        monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 0.3)
        time.sleep(1.5)
        assert reminded(world) == [message]
        assert len(received(client, agent, 1)) == 1
        world.send(helper, agent, "8080. Please stay in your terminal.", no_reply=True, parent_message_id=question)
        texts = received(client, agent, 3)
        assert "8080" in texts[1] and texts[2].startswith("Reminder for a message from ")
        assert f"message: {message})" in texts[2]
        world.wait(lambda: reminded(world) == [])


@pytest.mark.parametrize("how", ["stays quiet", "ends the work that it got"])
def test_an_agent_that_waits_for_nobody_any_more_gets_the_reminder(world, quick_reminders, monkeypatch, how):
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 1)
    with world.client() as client:
        agent = opened(world, client)
        helper = world.agent(client, "Helper", accepts_calls=True)
        message = asked(client, agent, "Tell the helper. Please stay in your terminal.")
        if how == "stays quiet":
            world.send(agent, helper, "Please stay quiet.")
        else:
            world.handoffs.handoff_create(
                project_root=str(world.project), from_agent_id=agent, payload="Write the notes. Please stay in your terminal.",
                visibility="public", target={"strategy": "direct", "agent_id": helper}, stateless=True)
        world.wait(lambda: reminded(world) == [], 12)
        # The notice about the work that ended comes before.
        last = received(client, agent, 2 if how == "stays quiet" else 3)[-1]
        assert last.startswith("Reminder for a message from ") and f"message: {message})" in last


def test_a_harness_that_goes_on_after_its_end_gets_no_reminder(world, quick_reminders, monkeypatch):
    """A hook of the person sends Claude Code back to work, and Claude Code says so only after its next step."""
    monkeypatch.setattr(agent_console_answers, "_REST_SECONDS", 1)
    with world.client() as client:
        agent = opened(world, client)
        message = asked(client, agent, "Keep working. Please stay in your terminal.")
        received(client, agent, 1)
        time.sleep(3)
        assert reminded(world) == [message]
        world.wait(lambda: reminded(world) == [])
        assert "WORK ENDED" in received(client, agent, 2, whole=True).split("Reminder for a message from ")[0]


def test_work_that_an_agent_gave_away_is_not_late(world):
    with world.client() as client:
        agent, helper = world.agent(client, "Reviewer"), world.agent(client, "Helper")
        repository, factory = SqliteAgentConsoleRepository(), world.deps.connection_factory

        def waits():
            with factory.unit_of_work(write=False) as uow:
                return repository.waits_for_others(uow, agent_id=agent, since="2026-01-01T00:00:00.000Z")

        assert not waits()
        world.send(agent, helper, "For your information.", no_reply=True)
        assert not waits()
        with factory.unit_of_work() as uow:
            uow.connection.execute(
                "INSERT INTO handoffs (handoff_id, workspace_id, from_agent_id, target, payload, status, created_at, updated_at) "
                "SELECT 'hof_1', workspace_id, ?, '{}', '{}', 'OPEN', '2026-06-01T00:00:00.000Z', '2026-06-01T00:00:00.000Z' "
                "FROM workspaces LIMIT 1", (agent,))
        assert waits()
        with factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE handoffs SET status = 'COMPLETED'")
        assert not waits()


def test_the_answer_of_another_agent_enters_the_open_conversation(world):
    with world.client() as client:
        agent = opened(world, client)
        world.agent(client, "Helper")
        asked = world.send(agent, "helper", "Which port is free?")
        assert "Answer 1 to: Which port is free?" in received(client, agent, 1)[0]
        assert world.answers(agent)[0][1] == asked


def test_a_handoff_and_its_result_arrive_at_once(world):
    with world.client() as client:
        agent = opened(world, client)
        helper = world.agent(client, "Helper")
        quiet = world.agent(client, "Quiet", answers_messages=False)
        root = {"project_root": str(world.project)}
        # A closed agent runs for its handoff, and its text goes to the person.
        handoff = world.handoffs.handoff_create(**root, from_agent_id=agent, payload="Write the notes.", visibility="public",
                                                target={"strategy": "direct", "agent_id": helper})["handoff_id"]
        world.wait(lambda: world.turns() == ["answered"] and len(world.answers("operator")) == 1)
        assert unread(world, helper) == 0 and world.answers(agent) == []
        # The result enters the open terminal of the agent that asked.
        world.handoffs.handoff_claim(**root, handoff_id=handoff, agent_id=helper)
        world.handoffs.handoff_complete(**root, handoff_id=handoff, agent_id=helper, result="The notes are ready.")
        notice = received(client, agent, 1)[0]
        assert notice.startswith("Handoff notice from Helper (helper)") and "The notes are ready." in notice
        assert "handoff.completed" in notice and handoff in notice
        world.wait(lambda: world.turns() == ["answered", "answered"] and unread(world, agent) == 0)
        # Without the option, and for an offer to every agent, the notice waits in the inbox.
        for target in ({"strategy": "direct", "agent_id": quiet}, {"strategy": "broadcast"}):
            world.handoffs.handoff_create(**root, from_agent_id="asker", payload="Later.", visibility="public", target=target)
        assert len(world.turns()) == 2 and unread(world, quiet) == 2 and unread(world, helper) == 1


def test_a_final_message_to_a_group_never_starts_a_harness(world):
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})

        def announce(body):
            world.messages.create_message(project_root=str(world.project), from_agent_id="asker", body=body,
                                          target={"strategy": "mixed", "rules": [
                                              {"strategy": "direct", "agent_id": agent}]}, no_reply=True)

        announce("Only for your information.")
        assert world.turns() == [] and unread(world, agent) == 1
        # It was queued for a terminal that ended before the harness took it.
        assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200
        world.deps.console_answers._console.deliver = lambda *_: _false()
        announce("Too late.")
        assert world.turns() == ["waiting"]
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: world.turns() == ["skipped"])
        assert unread(world, agent) == 2 and world.answers("operator") == []


async def _false():
    return False


def test_without_the_option_a_message_stays_in_the_inbox(world):
    with world.client() as client:
        agent = opened(world, client, answers_messages=False)
        world.send("asker", agent, "Look at this when you can.")
        time.sleep(1.5)
        assert world.turns() == [] and unread(world, agent) == 1


def test_without_nexus_tools_the_answer_starts_after_the_terminal(world):
    with world.client() as client:
        agent = opened(world, client, nexus_tools=False)
        world.send("asker", agent, "Hello?")
        time.sleep(1.5)
        assert world.turns() == ["waiting"]
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: world.turns() == ["answered"])
        assert "to: Hello?" in world.answers("asker")[0][0]


def test_the_hourly_limit_also_covers_open_terminals(world, monkeypatch):
    monkeypatch.setattr("okto_nexus.application.agent_console_answers.MAX_TURNS_PER_WINDOW", 1)
    monkeypatch.setattr("okto_nexus.application.agent_console.MAX_TURNS_PER_WINDOW", 1)
    with world.client() as client:
        agent = opened(world, client)
        for number in range(2):
            world.send("asker", agent, f"Message {number}")
        received(client, agent, 1)
        time.sleep(1.5)
        assert world.turns() == ["answered", "waiting"] and item(client, agent)["answers_paused"] is True


def test_nothing_waits_for_messages_after_the_terminal_ends(world):
    with world.client() as client:
        agent = opened(world, client)
        inboxes = client.app.state.console_machines.get(None).inboxes
        path = inboxes._file(agent)
        lock = path.with_name(path.name + ".lock")
        world.wait(lambda: lock.exists() and not _free(lock))
        assert path.stat().st_mode & 0o777 == 0o600
        client.post(f"/api/v1/consoles/{agent}/end")
        world.wait(lambda: _free(lock))
        assert inboxes.send(agent, "Nobody is here.") is False



def test_a_message_reaches_the_terminal_of_a_server_with_many_open_files(tmp_path):
    import resource  # Not on Windows.
    inboxes = PosixConsoleInboxes(tmp_path / "inboxes")
    path, text, received = inboxes.prepare("reviewer")["OKTO_CONSOLE_INBOX"], "long " * 60_000, []
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, 1500) if hard == resource.RLIM_INFINITY else hard, hard))
    reader, files = os.open(path, os.O_RDONLY | os.O_NONBLOCK), []

    def read():
        time.sleep(.3)  # The first part fills the pipe, so the sender has to wait.
        while sum(map(len, received)) < len(text):
            try:
                received.append(os.read(reader, 65536))
            except BlockingIOError:
                time.sleep(.01)

    try:
        while not files or files[-1] < 1100:
            files.append(os.open(os.devnull, os.O_RDONLY))
        thread = threading.Thread(target=read)
        thread.start()
        assert inboxes.send("reviewer", text) is True
        thread.join(10)
        assert b"".join(received).decode() == text
    finally:
        for number in (*files, reader):
            os.close(number)
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def _free(path):
    import fcntl  # Not on Windows.
    with path.open("w") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
    return True


def test_a_long_message_fits_what_a_harness_accepts():
    turn = ConsoleTurn(1, "reviewer", False, "msg_1", "w", "asker", "Report", "x" * 50_000)
    text = live_prompt(turn, sender="Asker (asker)")
    assert len(text) < 9_000 and "Subject: Report" in text and "inbox_history" in text


def test_only_a_terminal_with_nexus_tools_waits_for_messages():
    def settings(**extra):
        arguments = harness_arguments(ConsoleProfile("a", "w", "claude_code"), "id", **extra)
        return json.loads(arguments[arguments.index("--settings") + 1])["hooks"] if "--settings" in arguments else None

    assert settings(turn=True, tools=True) is None

    def waits(hooks):
        return {event for event, groups in hooks.items() for group in groups for hook in group["hooks"] if hook.get("asyncRewake")}

    assert waits(settings()) == set()
    assert waits(settings(tools=True)) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "Stop"}


def test_the_harness_learns_how_a_message_arrives():
    def system(harness, **extra):
        arguments = harness_arguments(ConsoleProfile("reviewer", "work_1", harness), "id", tools=True, **extra)
        return arguments[arguments.index("--append-system-prompt") + 1]

    for harness in ("claude_code", "pi"):
        for arguments in ({}, {"turn": True}):
            assert 'from_agent_id "reviewer", workspace_id "work_1"' in system(harness, **arguments)
            assert "leave no_reply false" in system(harness, **arguments)
        assert "can arrive in this conversation" not in system(harness, turn=True)
    assert "who sent it" in system("claude_code") and "who sent it" not in system("pi")


def test_a_resumed_or_copied_conversation_reads_the_present_instructions():
    """Claude Code records the system text of the first message and uses it again. An agent
    in a copy would not know who it is. It also announces that all tools of a server left
    when only some of them did, so the text says that they work."""
    profile = ConsoleProfile("reviewer", "work_1", "claude_code")
    for more in ({}, {"resume": True}, {"copied_from": "old"}, {"resume": True, "turn": True}):
        arguments = harness_arguments(profile, "id", tools=True, **more)
        assert arguments[arguments.index("--system-prompt-snapshot") + 1] == "off"
        assert "tools work now" in arguments[-1] and "mcp__okto-nexus-agent__* is no longer available" in arguments[-1]
    alone = harness_arguments(profile, None, tools=True, turn=True)
    assert "--system-prompt-snapshot" not in alone and "tools work now" not in alone[-1]
    pi = harness_arguments(ConsoleProfile("reviewer", "work_1", "pi"), "id", tools=True)
    assert "--system-prompt-snapshot" not in pi and "tools work now" not in pi[-1]
