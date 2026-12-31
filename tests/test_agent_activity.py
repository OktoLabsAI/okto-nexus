"""What each persistent agent does now, as the harness reports it."""

from __future__ import annotations

import json
import os
import time

import pytest
from console_harness import harness_arguments
from nexus_connector_core.console import activity as activity_rules
from nexus_connector_core.console.activity import (
    ASKS,
    IDLE,
    OPEN,
    QUIET_SECONDS,
    WORKING,
    first_line,
    terminal_state,
    typed_request,
)
from test_agent_console_answers import World, item, world  # noqa: F401

from okto_nexus.application import agent_console as service
from okto_nexus.domain.agent_activity import notice_handoff
from okto_nexus.domain.agent_console import ConsoleProfile

ORIGIN = {"origin": "http://127.0.0.1:8202"}
posix_only = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX pseudo terminals.")


def state(*reports, output_at=100.0, input_at=0.0, now=101.0):
    return terminal_state(reports, output_at=output_at, input_at=input_at, now=now)


def test_the_latest_report_is_the_state():
    assert state() == (OPEN, None)
    assert state((IDLE, 90.0), (WORKING, 95.0)) == (WORKING, 95.0)
    assert state((WORKING, 90.0), (IDLE, 95.0)) == (IDLE, 95.0)


def test_a_harness_that_prints_nothing_does_not_work():
    # An old version does not report an interruption, but its terminal is quiet.
    late = 100.0 + QUIET_SECONDS + 1
    assert state((WORKING, 90.0), now=late) == (IDLE, 100.0)
    assert state((WORKING, 90.0), output_at=late - 1, now=late) == (WORKING, 90.0)
    assert state((WORKING, late - 1), now=late) == (WORKING, late - 1)
    assert state((ASKS, 90.0), now=late) == (ASKS, 90.0)  # A question waits without a change on the screen.


def test_the_answer_of_the_person_starts_the_work_again():
    assert state((ASKS, 90.0), input_at=95.0) == (WORKING, 95.0)
    assert state((ASKS, 90.0), input_at=80.0) == (ASKS, 90.0)
    late = 100.0 + QUIET_SECONDS + 1
    assert state((ASKS, 90.0), input_at=95.0, now=late) == (ASKS, 90.0)  # The key only moved in the question.
    assert state((ASKS, 90.0), input_at=95.0, output_at=late - 1, now=late) == (WORKING, 95.0)


def test_the_words_of_a_task():
    assert first_line("\n  Review   the cart.\nThen write.") == "Review the cart." and first_line(" \n") is None
    assert len(first_line("a" * 500)) == activity_rules.MAX_TASK_TEXT
    assert typed_request("Fix it") == "Fix it"
    for own in ("<task-notification>done", "Message from Pi, received through Okto Nexus.\n\nHi", None):
        assert typed_request(own) is None
    assert notice_handoff('{"kind": "handoff.directed", "handoff_id": "hof_1"}') == "hof_1"
    for other in ("Hello", "{broken", '{"kind": "note", "handoff_id": "x"}', '{"kind": "handoff.directed"}', None):
        assert notice_handoff(other) is None


def test_the_hooks_of_claude_code_only_write_files():
    arguments = harness_arguments(ConsoleProfile("a", "w", "claude_code"), "session")
    hooks = json.loads(arguments[arguments.index("--settings") + 1])["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "PostToolUse", "PermissionRequest", "PreToolUse",
                          "Stop", "StopFailure", "Interrupt"}
    # Text that a hook prints would enter the conversation.
    for groups in hooks.values():
        for command in (hook["command"] for group in groups for hook in group["hooks"]):
            assert all('> "$OKTO_CONSOLE_SESSION' in part for part in command.split("; ")), command
    assert "hooks" not in " ".join(harness_arguments(ConsoleProfile("a", "w", "claude_code"), "session", turn=True))


def activity(client, agent):
    return item(client, agent)["activity"]


def until(client, agent, wanted, seconds=8):
    deadline = time.monotonic() + seconds
    while (found := activity(client, agent))["state"] != wanted:
        assert time.monotonic() < deadline, found
        time.sleep(0.05)
    return found


@posix_only
def test_the_terminal_says_when_the_agent_works_and_on_what(world, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DEMO_WORK", "1")
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        assert activity(client, agent) == {"state": "off", "since": None, "tasks": []}
        assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200
        assert until(client, agent, "idle")["tasks"] == []
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers=ORIGIN) as ws:
            def write(text):
                ws.send_text(json.dumps({"type": "input", "data": text}))

            write("Fix the cart slowly\n")
            task = until(client, agent, "working")["tasks"]
            assert [(row["text"], row["from"], row["separate"]) for row in task] == [("Fix the cart slowly", "operator", False)]
            assert until(client, agent, "idle")["tasks"] == []
            write("ask me first, slowly\n")
            assert until(client, agent, "asks")["tasks"][0]["text"] == "ask me first, slowly"
            write("yes\n")
            until(client, agent, "working")
            until(client, agent, "idle")
            # Without a report of the end, a quiet terminal ends the state.
            monkeypatch.setattr(activity_rules, "QUIET_SECONDS", 1.0)
            write("break off\n")
            until(client, agent, "working")
            until(client, agent, "idle")
        assert client.post(f"/api/v1/consoles/{agent}/end", json={}).status_code == 200
        assert activity(client, agent)["state"] == "off"
        # The words of the person leave with the terminal.
        assert not [path for path in (world.root / "home").rglob("*") if path.suffix in (".prompt", ".state")]


@posix_only
def test_messages_and_calls_say_who_asked(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        world.send("asker", agent, "Please take long\nand more")
        found = until(client, agent, "working")
        assert [(row["text"], row["from"], row["separate"]) for row in found["tasks"]] == [("Please take long", "asker", False)]
        asked = client.post(f"/api/v1/consoles/{agent}/ask", json={"text": "Test it, take long", "stateless": True, "work": True})
        assert asked.status_code == 200, asked.text
        world.wait(lambda: len(activity(client, agent)["tasks"]) == 2)
        call = activity(client, agent)["tasks"][1]
        assert (call["text"], call["from"], call["separate"]) == ("Test it, take long", "operator", True)
        assert call["since"] <= service._iso(time.time())
        client.post(f"/api/v1/consoles/{agent}/end", json={})
        world.wait(lambda: activity(client, agent) == {"state": "off", "since": None, "tasks": []})


@posix_only
def test_a_message_that_enters_the_terminal_is_the_task(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        client.post(f"/api/v1/consoles/{agent}/open", json={})
        until(client, agent, "idle")
        world.send("asker", agent, "Is the port free?")
        found = until(client, agent, "working")
        assert (found["tasks"][0]["text"], found["tasks"][0]["from"]) == ("Is the port free?", "asker")
        client.post(f"/api/v1/consoles/{agent}/end", json={})


@posix_only
def test_another_machine_sees_the_state_and_not_the_words(world):  # noqa: F811
    from fastapi.testclient import TestClient
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post(f"/api/v1/consoles/{agent}/ask", json={"text": "Secret, take long", "stateless": True})
        world.wait(lambda: activity(client, agent)["tasks"])
        account = {"username": "ana", "password": "a-long-password-1"}
        assert client.post("/api/v1/operator-auth/account", json=account, headers={"x-nexus-ui": "1"}).status_code == 200
        client.app.state.deps.config.dashboard_local_only = False
        there = TestClient(client.app, base_url="http://nexus.example", client=("192.168.0.9", 50001))
        there.post("/api/v1/operator-auth/login", json=account, headers={"x-nexus-ui": "1"})
        row = next(row for row in there.get("/api/v1/consoles").json()["data"]["items"] if row["agent_id"] == agent)
        assert row["activity"]["tasks"][0]["text"] is None and row["activity"]["tasks"][0]["from"] == "operator"
        client.post(f"/api/v1/consoles/{agent}/end", json={})
