"""An agent gets another harness, and takes the chat along or starts without it."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

import pytest
from antigravity_harness import ANTIGRAVITY
from codex_harness import CODEX
from fastapi.testclient import TestClient
from nexus_connector_core import console
from nexus_connector_core.console.host import ConsoleHost
from pi_harness import PI
from test_agent_console import read_until, say, stream
from test_agent_console_answers import item, unread, world  # noqa: F401
from test_agent_console_calls import hand, handoff
from test_console_machines import data, joined, lan, remote_agent  # noqa: F401
from test_harness_sessions import ask
from test_message_files import upload
from test_reset_ends_work import reset

from okto_nexus.adapters.outbound.local_machine import LocalMachine
from okto_nexus.adapters.outbound.sqlite.agent_console import (
    SqliteAgentConsoleRepository,
)
from okto_nexus.adapters.outbound.sqlite.connection import ConnectionFactory
from okto_nexus.adapters.outbound.sqlite.migrations import (
    MigrationRunner,
    _default_migrations_dir,
)
from okto_nexus.config import NexusConfig
from okto_nexus.domain.agent_console import ConsoleProfile
from okto_nexus.domain.harness_history import NO_RECORD

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
HARNESSES = ("claude_code", "codex", "antigravity", "pi")
#: What only the record has.
RECORD = "This is the record of an earlier conversation"


@pytest.fixture
def launches(world, tmp_path, monkeypatch):  # noqa: F811
    """All four harnesses, and what each start gave to them."""
    programs = {"codex": CODEX.format(python=sys.executable, companions=str(Path(console.__file__).with_name("companions"))),
                "agy": ANTIGRAVITY.format(python=sys.executable), "pi": PI.replace("{python}", sys.executable)}
    for name, text in programs.items():
        (tmp_path / "bin" / name).write_text(text, encoding="utf-8")
        (tmp_path / "bin" / name).chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi"))
    monkeypatch.delenv("PI_CODING_AGENT_SESSION_DIR", raising=False)
    monkeypatch.setenv("DEMO_LOG", str(tmp_path / "turns.log"))
    monkeypatch.setenv("TMPDIR", "/tmp")  # A Unix socket needs a short path.
    found, start = [], ConsoleHost.open

    async def opened(self, launch, **size):
        found.append(launch)
        return await start(self, launch, **size)

    monkeypatch.setattr(ConsoleHost, "open", opened)
    return found


def prompts(root, harness):
    """Everything that this harness has in its conversations, one text for each message."""
    def rows(folder, pattern):
        return [json.loads(line) for path in sorted(folder.glob(pattern), key=lambda path: path.stat().st_mtime_ns)
                for line in path.read_text(encoding="utf-8").split("\n") if line]

    if harness == "claude_code":
        return [row["message"]["content"] for row in rows(root / "claude", "projects/demo/*.jsonl") if row["type"] == "user"]
    if harness == "codex":
        return [row["payload"]["item"]["content"][0]["text"] for row in rows(root / "codex", "sessions/*/*/*/*.jsonl")
                if row["type"] == "event_msg"]
    if harness == "pi":
        return [row["message"]["content"][0]["text"] for row in rows(root / "pi", "sessions/*/*.jsonl") if row["type"] == "message"]
    folder = root / "person" / ".gemini" / "antigravity-cli" / "brain"
    return [row["content"].removeprefix("<USER_REQUEST>\n").partition("\n</USER_REQUEST>")[0]
            for row in rows(folder, "*/.system_generated/logs/transcript.jsonl") if row["type"] == "USER_INPUT"]


def change(client, agent, harness, status=200, **more):
    now = item(client, agent)
    body = {name: now[name] for name in ("instructions", "answers_messages", "accepts_calls", "nexus_tools")} | {
        "harness": harness, "project_root": now["project"], "machine_id": now["machine_id"]} | more
    answer = client.put(f"/api/v1/consoles/{agent}/profile", json=body)
    assert answer.status_code == status, answer.text
    return answer.json()


def sizes(client, agent):
    return data(client.get(f"/api/v1/consoles/{agent}/history"))["sizes"]


def start(client, agent, conversation="last"):
    return data(client.post(f"/api/v1/consoles/{agent}/open", json={"conversation": conversation}))["conversation"]


def end(client, agent):
    assert data(client.post(f"/api/v1/consoles/{agent}/end"))["ended"]


def kept(world, agent):  # noqa: F811
    """``(harness, history)`` of every conversation, the last one first."""
    with world.deps.connection_factory.unit_of_work(write=False) as uow:
        return [(found.harness, found.history) for found in SqliteAgentConsoleRepository().sessions(uow, agent)]


def entries(world, agent, limit=501):  # noqa: F811
    with world.deps.connection_factory.unit_of_work(write=False) as uow:
        return SqliteAgentConsoleRepository().history(uow, agent, limit=limit)


def other(harness):
    return "codex" if harness == "claude_code" else "claude_code"


# -- without a terminal ----------------------------------------------------------


@pytest.mark.parametrize("harness", HARNESSES)
def test_the_first_answer_of_another_harness_comes_with_the_history_once(world, launches, harness):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness=other(harness))
        assert ask(client, "Where is the cart?", agent) == "Answer 1 to: Where is the cart?"
        assert [(size["id"], size["messages"], size["all"]) for size in sizes(client, agent)] == [("short", 2, True)]
        change(client, agent, harness, history="medium")
        assert item(client, agent)["conversations"] == []  # It has no messages yet.
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        [first] = prompts(world.root, harness)
        record, _, message = first.partition("\n\n---\n\n")
        assert record.startswith(RECORD) and record.endswith("End of the record. What follows is new.")
        assert "] from the person:\n> Where is the cart?\n\n[" in record
        assert "] you to the person:\n> Subject: Re: Where is the cart?\n> Answer 1 to: Where is the cart?\n\n" in record
        assert "And now?" not in record
        # The next message is as it always was, and the first one had the same form behind the record.
        assert ask(client, "And then?", agent) == "Answer 2 to: And then?"
        second = prompts(world.root, harness)[1]
        assert second.startswith("Message from ") and second == message.replace("And now?", "And then?")
        assert len(item(client, agent)["conversations"]) == 1
        # A terminal that continues it does not need the history either.
        start(client, agent)
        assert launches[-1].resume and "history.md" not in launches[-1].system
        end(client, agent)


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_start_without_the_history(world, launches, harness):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness=other(harness))
        ask(client, "Where is the cart?", agent)
        change(client, agent, harness, history="none")
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        [first] = prompts(world.root, harness)
        assert first.startswith("Message from ") and "cart" not in first
        assert kept(world, agent)[0] == (harness, None)


@pytest.mark.parametrize("harness", ["claude_code", "codex"])
def test_a_first_start_that_failed_brings_the_history_again(world, launches, harness):  # noqa: F811
    program = world.root / "bin" / {"claude_code": "claude", "codex": "codex"}[harness]
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness=other(harness))
        ask(client, "Where is the cart?", agent)
        change(client, agent, harness, history="short")
        shutil.copy2(program, world.root / "good")
        program.write_text("#!/bin/sh\necho no credit >&2\nexit 1\n")
        ask(client, "Lost words", agent)
        assert prompts(world.root, harness) == []
        shutil.copy2(world.root / "good", program)
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        [first] = prompts(world.root, harness)
        assert first.count(RECORD) == 1 and "> Where is the cart?" in first and "> Lost words" in first
        ask(client, "And then?", agent)
        assert RECORD not in prompts(world.root, harness)[1]


def test_an_identity_that_claude_refuses_later_keeps_the_history(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "claude_code", history="short")
        with world.deps.connection_factory.unit_of_work(write=False) as uow:
            identity = SqliteAgentConsoleRepository().sessions(uow, agent)[0].native_session_id
        mark = world.root / "claude" / "projects" / "demo" / f"{identity}.jsonl"
        mark.parent.mkdir(parents=True)
        mark.write_text(json.dumps({"type": "history-suppression"}) + "\n")
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert [text.startswith(RECORD) for text in prompts(world.root, "claude_code")] == [True]


def test_what_came_after_the_change_is_in_it_too(world, launches):  # noqa: F811
    """The record is as new as the first start, not as the change."""
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        running = world.send("operator", agent, "Look for the cart, take a moment")
        world.wait(lambda: world.turns() == ["running"])
        change(client, agent, "codex", history="medium")  # The answer that runs completes.
        world.wait(lambda: world.turns() == ["answered"])
        assert world.answers("operator") == [("Answer 1 to: Look for the cart, take a moment", running)]
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        [first] = prompts(world.root, "codex")
        assert "> Look for the cart, take a moment" in first and "> Answer 1 to: Look for the cart" in first
        assert len(prompts(world.root, "claude_code")) == 1


# -- with a terminal ---------------------------------------------------------------


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_terminal_reads_the_history_from_a_private_file(world, launches, harness):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness=other(harness))
        ask(client, "Where is the cart?", agent)
        change(client, agent, harness, history="long")
        first = start(client, agent)
        launch = launches[-1]
        path = Path(launch.readable[-1])
        assert launch.session == first and not launch.resume and f"\n{path}\n" in launch.system
        assert path.is_relative_to(os.path.realpath(world.root / "home")) and os.path.realpath(path) == str(path)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600 and stat.S_IMODE(path.parent.stat().st_mode) == 0o700
        text = path.read_text(encoding="utf-8")
        assert text.startswith(RECORD) and "> Where is the cart?" in text and text.endswith("End of the record.")
        end(client, agent)
        # Nobody wrote there, so the next start needs it again, with what is new.
        world.send("operator", agent, "One more")
        world.wait(lambda: unread(world, agent) == 0)
        assert prompts(world.root, harness)[0].startswith(RECORD)
        start(client, agent)
        assert launches[-1].resume and "history.md" not in launches[-1].system and str(path) not in launches[-1].readable
        end(client, agent)


@pytest.mark.parametrize("harness", HARNESSES)
def test_a_terminal_gets_it_until_an_answer_came_without_one(world, launches, harness):  # noqa: F811
    """Nexus does not see if the first answer failed in a terminal, or if the person ended it too early."""
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness=other(harness), answers_messages=False)
        world.send("operator", agent, "Where is the cart?")
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE message_deliveries SET status='read', read_at=created_at")
        change(client, agent, harness, history="short")
        for _ in range(2):
            start(client, agent)
            path = launches[-1].readable[-1]
            assert path.endswith("history.md") and "> Where is the cart?" in Path(path).read_text()
            if len(launches) == 1:
                end(client, agent)
        with stream(client, agent) as ws:
            read_until(ws, {"claude_code": "SIZE", "codex": '"foreground": true', "antigravity": "ESC", "pi": "READY"}[harness])
            if harness in ("codex", "antigravity"):
                world.wait(lambda: item(client, agent)["activity"]["state"] == "idle")
                time.sleep(0.6)
            say(ws, "Typed by the person")
            read_until(ws, "SAID Typed" if harness == "claude_code" else "Answer 1 to: Typed by the person")
        world.wait(lambda: prompts(world.root, harness) == ["Typed by the person"])
        end(client, agent)
        start(client, agent)
        path = launches[-1].readable[-1]
        assert launches[-1].resume and f"\n{path}\n" in launches[-1].system and "> Where is the cart?" in Path(path).read_text()
        end(client, agent)
        change(client, agent, harness, answers_messages=True)
        assert ask(client, "And now?", agent) == "Answer 2 to: And now?" and not Path(path).exists()
        assert kept(world, agent)[0] == (harness, None) and RECORD not in prompts(world.root, harness)[-1]
        start(client, agent)
        assert launches[-1].resume and "history.md" not in launches[-1].system
        end(client, agent)
        # The harness itself got the path: in its arguments, or through the companion.
        if harness != "claude_code":
            told = [line for line in (world.root / "turns.log").read_text().splitlines() if "history.md" in line]
            assert told


def test_claude_and_antigravity_may_read_the_file_without_a_question(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "claude_code", history="short")
        start(client, agent)
        with stream(client, agent) as ws:
            seen = read_until(ws, "SIZE")
        given = json.loads(next(line for line in seen.splitlines() if line.startswith("READY ") or "READY {" in line).partition("READY ")[2])["args"]
        allowed = json.loads(given[given.index("--settings") + 1])["permissions"]["allow"]
        assert f"Read(/{launches[-1].readable[-1]})" in allowed
        change(client, agent, "antigravity", history="short")
        start(client, agent)
        file = launches[-1].readable[-1]
        with stream(client, agent) as ws:
            read_until(ws, "ESC")
            world.wait(lambda: item(client, agent)["activity"]["state"] == "idle")
            time.sleep(0.6)
            say(ws, f"use tools {file} {file}x")
            lines = [line for line in read_until(ws, "Answer 1").replace("\r", "").splitlines() if line.startswith("TOOL read_file")]
        assert [line.endswith('{"decision": "auto_approve"}') for line in lines] == [True, False]
        end(client, agent)


@pytest.mark.parametrize("harness", ["codex", "antigravity"])
def test_another_conversation_in_the_same_terminal_finds_no_record(world, launches, harness):  # noqa: F811
    """The instructions of a harness that runs cannot change, so the file does."""
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        change(client, agent, harness, history="medium")
        start(client, agent)
        file = Path(launches[-1].readable[-1])
        with stream(client, agent) as ws:
            read_until(ws, {"codex": '"foreground": true', "antigravity": "ESC"}[harness])
            world.wait(lambda: item(client, agent)["activity"]["state"] == "idle")
            time.sleep(0.6)
            say(ws, "One")
            read_until(ws, "Answer 1 to: One")
            time.sleep(1.2)
            assert "> Where is the cart?" in file.read_text()
            say(ws, {"codex": "/new", "antigravity": "/clear"}[harness])
            read_until(ws, {"codex": "NEW", "antigravity": "CLEARED"}[harness])
            say(ws, "Two")  # Antigravity names a conversation only now.
            read_until(ws, "Answer 1 to: Two")
            world.wait(lambda: file.read_text() == NO_RECORD)
        end(client, agent)
        assert not file.exists()


def test_a_new_conversation_before_the_first_start_drops_the_history(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", nexus_tools=False)
        ask(client, "Where is the cart?", agent)
        change(client, agent, "pi", history="long")
        assert kept(world, agent)[0] == ("pi", "long")
        start(client, agent, "new")
        assert launches[-1].system == "" or "history.md" not in launches[-1].system
        assert launches[-1].readable == () or not launches[-1].readable[-1].endswith("history.md")
        assert kept(world, agent) == [("pi", None), ("claude_code", None)]  # The empty one was used.
        end(client, agent)
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert RECORD not in prompts(world.root, "pi")[0]


def test_the_terminal_of_the_earlier_harness_ends(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        earlier = start(client, agent)
        # A change that Nexus refuses ends nothing.
        assert change(client, agent, "codex", 422, history="all")["error"]["code"] == "VALIDATION_ERROR"
        change(client, agent, "vim", 422, history="none")
        change(client, agent, "codex", 422, history="none", project_root="/does/not/exist")
        assert item(client, agent)["open_conversation"] == earlier and item(client, agent)["harness"] == "claude_code"
        # Without the field it is as it was before: the terminal stays.
        change(client, agent, "codex")
        assert item(client, agent)["open_conversation"] == earlier and kept(world, agent) == [("claude_code", None)]
        change(client, agent, "claude_code")
        change(client, agent, "codex", history="none")
        assert item(client, agent)["open_conversation"] is None
        # So the next message goes to the new harness.
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert len(prompts(world.root, "codex")) == 1 and prompts(world.root, "claude_code") == []


def test_a_terminal_that_reacts_only_to_the_last_signal_ends_too(world, launches, monkeypatch):  # noqa: F811
    monkeypatch.setattr("okto_nexus.application.agent_console._LEAVE_SECONDS", 1)
    program = world.root / "bin" / "claude"
    program.write_text(program.read_text().replace(
        "import json,", "import signal\nfor number in (signal.SIGHUP, signal.SIGTERM): signal.signal(number, signal.SIG_IGN)\nimport json,", 1))
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        start(client, agent)
        with stream(client, agent) as ws:
            read_until(ws, "SIZE")
        change(client, agent, "codex", history="none")
        assert item(client, agent)["open_conversation"] is None
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert len(prompts(world.root, "codex")) == 1 and prompts(world.root, "claude_code") == []


def test_a_conversation_that_began_inside_the_earlier_harness_stays_there(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        first, second = start(client, agent), "11111111-2222-4333-8444-555555555555"
        with stream(client, agent) as ws:
            read_until(ws, "SIZE")
            say(ws, f"change {second} {item(client, agent)['project']}")
            say(ws, "Hello there")
            read_until(ws, "SAID Hello there")
        change(client, agent, "codex", history="none")
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        with world.deps.connection_factory.unit_of_work(write=False) as uow:
            found = {row.native_session_id: row.harness for row in SqliteAgentConsoleRepository().sessions(uow, agent)}
        assert found.pop(first) == found.pop(second) == "claude_code" and list(found.values()) == ["codex"]


# -- which conversation continues -----------------------------------------------------


def test_back_in_an_earlier_harness_a_new_conversation_starts_and_the_old_one_stays(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        [old] = item(client, agent)["conversations"]
        change(client, agent, "codex", history="none")
        ask(client, "In codex", agent)
        change(client, agent, "claude_code", history="medium")
        assert ask(client, "Back again", agent) == "Answer 1 to: Back again"
        last = prompts(world.root, "claude_code")[-1]
        assert last.startswith(RECORD) and "> In codex" in last and "> Where is the cart?" in last
        conversations = [found["id"] for found in item(client, agent)["conversations"]]
        assert len(conversations) == 2 and conversations[1] == old["id"]
        assert start(client, agent, old["id"]) == old["id"] and launches[-1].resume
        end(client, agent)


def test_without_a_choice_the_earlier_conversation_of_that_harness_continues(world, launches):  # noqa: F811
    """What an older app of the phone sends."""
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "codex")
        assert ask(client, "In codex", agent) == "Answer 1 to: In codex"
        change(client, agent, "claude_code")
        assert ask(client, "Back again", agent) == "Answer 2 to: Back again"
        assert not any(RECORD in text for harness in ("codex", "claude_code") for text in prompts(world.root, harness))


def test_the_same_harness_ignores_the_choice(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        conversation = start(client, agent)
        before = kept(world, agent)
        for history in ("long", "none"):
            change(client, agent, "claude_code", history=history, model="opus")
        assert kept(world, agent) == before and item(client, agent)["open_conversation"] == conversation
        end(client, agent)
        change(client, agent, "codex", history="short")
        change(client, agent, "codex", history="short")  # A second click on Save.
        assert kept(world, agent) == [("codex", "short"), ("claude_code", None)]


def test_a_history_that_still_waits_goes_to_another_folder_too(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "codex", history="medium")
        first, other_folder = item(client, agent)["project"], world.root / "other"
        other_folder.mkdir()
        for folder in (str(other_folder), first, str(other_folder)):  # There and back is no other conversation.
            change(client, agent, "codex", project_root=folder)
        assert kept(world, agent) == [("codex", "medium"), ("codex", "medium"), ("claude_code", None)]
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert prompts(world.root, "codex")[0].startswith(RECORD)
        # The harness has it now, so the next folder starts as it always did.
        (world.root / "third").mkdir()
        change(client, agent, "codex", project_root=str(world.root / "third"))
        assert ask(client, "And then?", agent) == "Answer 1 to: And then?"
        assert [text.startswith(RECORD) for text in prompts(world.root, "codex")] == [True, False]


# -- what is in it ------------------------------------------------------------------------


def test_only_the_conversation_of_the_agent_is_in_it(world, launches):  # noqa: F811
    root = {"project_root": str(world.project)}
    with world.client() as client:
        client.post("/api/v1/agents", json={"agent_id": "asker", "metadata": {"display_name": "Ana"}})
        agent = world.agent(client, "Reviewer", accepts_calls=True)
        place = item(client, agent)["workspace_id"]
        assert sizes(client, agent) == []
        world.send("asker", agent, "Is it safe?", artifacts=[upload(client, place, "plan one.csv")], subject="Review")
        world.wait(lambda: world.answers("asker"))
        # A separate session never was in the conversation, neither as a message nor as work.
        world.send("asker", agent, "A separate question", stateless=True)
        work = hand(world, "asker", agent, "A separate work.")
        world.wait(lambda: handoff(world, work)["status"] == "COMPLETED" and len(world.turns()) == 3 and set(world.turns()) == {"answered"})
        # Work in the conversation, with the state that it has now.
        done = world.handoffs.handoff_create(**root, from_agent_id="asker", payload="Check the cart.", visibility="private",
                                             target={"strategy": "direct", "agent_id": agent})["handoff_id"]
        world.wait(lambda: world.turns() == ["answered"] * 4)
        world.handoffs.handoff_claim(**root, handoff_id=done, agent_id=agent)
        world.handoffs.handoff_complete(**root, handoff_id=done, agent_id=agent, result="The cart is fine.")
        # What the agent sends, and a notice that only looks like work of somebody else.
        world.send(agent, "asker", "I wrote first.", no_reply=True)
        secret = world.handoffs.handoff_create(**root, from_agent_id="operator", payload="A secret for Ana.", visibility="private",
                                               target={"strategy": "direct", "agent_id": "asker"})["handoff_id"]
        fake = world.send("asker", agent, json.dumps({"kind": "handoff.directed", "handoff_id": secret}), no_reply=True)
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE message_deliveries SET status='read', read_at=created_at WHERE message_id = ?", (fake,))
        world.messages.create_message(**root, from_agent_id="asker", body="Nobody read this.", no_reply=True,
                                      target={"strategy": "mixed", "rules": [{"strategy": "direct", "agent_id": agent}]})
        assert unread(world, agent) == 1
        found = [entry for entry in reversed(entries(world, agent)) if "secret" not in (entry.body or "") or pytest.fail(entry.body)]
        said = [(entry.sender and entry.sender[0], entry.body, entry.state, entry.result) for entry in found]
        assert said[0] == ("asker", "Is it safe?", None, None) and found[0].files == ("plan one.csv",) and found[0].subject == "Review"
        assert found[0].sender == ("asker", "Ana") and found[1].recipients == (("asker", "Ana"),)
        assert said[1][0] is None and said[1][1].startswith("Answer 1 to: ")
        assert ("asker", "Check the cart.", "COMPLETED", "The cart is fine.") in said and (None, "I wrote first.", None, None) in said
        text = json.dumps(said)
        for missing in ("read_receipt", "separate", "Nobody read this", "secret", "handoff."):
            assert missing not in text, missing
        [only] = sizes(client, agent)
        assert only["messages"] == len(found) and only["all"]


def test_a_rejected_work_says_why_and_the_words_of_the_person_are_plain(world, launches):  # noqa: F811
    root = {"project_root": str(world.project)}
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        place = item(client, agent)["workspace_id"]
        given = data(client.post(f"/api/v1/consoles/{agent}/ask", json={
            "text": "Pack the cart.", "work": True, "artifact_ids": [upload(client, place)]}))["handoff_id"]
        world.wait(lambda: world.turns() == ["answered"])
        world.handoffs.handoff_claim(**root, handoff_id=given, agent_id=agent)
        world.handoffs.handoff_reject(**root, handoff_id=given, agent_id=agent, reason="No box.")
        work = next(entry for entry in entries(world, agent) if entry.state)
        assert (work.body, work.files, work.state, work.result) == ("Pack the cart.", ("report.csv",), "REJECTED", "No box.")
        assert work.sender[0] == "operator"


def test_the_newest_messages_come_first_and_the_list_has_a_limit(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", answers_messages=False)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        for number in range(13):
            world.send("asker", agent, f"to {number}", no_reply=True)
            world.send(agent, "asker", f"from {number}", no_reply=True)
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE message_deliveries SET status='read', read_at=created_at")
        assert [entry.body for entry in entries(world, agent, 4)] == ["from 12", "to 12", "from 11", "to 11"]
        assert [(size["id"], size["messages"], size["all"]) for size in sizes(client, agent)] == [("short", 20, False), ("medium", 26, True)]


def test_a_long_chat_does_not_become_slow(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        ask(client, "Where is the cart?", agent)
        seen = []
        with world.deps.connection_factory.unit_of_work(write=False) as uow:
            class Connection:
                def execute(self, text, given=()):
                    seen.append((text, given))
                    return uow.connection.execute(text, given)

            SqliteAgentConsoleRepository().history(type("Uow", (), {"connection": Connection()}), agent, limit=501)
            plan = [row[3] for text, given in seen for row in uow.connection.execute("EXPLAIN QUERY PLAN " + text, given)]
        assert any("idx_messages_agent_time (from_agent_id=?" in line for line in plan), plan
        assert any("idx_deliveries_history (recipient_agent_id=? AND status=?" in line for line in plan), plan
        # Both indexes give the order, so only the chosen messages are sorted. No table is read from its start.
        assert not [line for line in plan if line.startswith("SCAN") and not line.startswith(("SCAN json_each", "SCAN n", "SCAN (subquery"))], plan


# -- the address, and who may use it --------------------------------------------------------


def test_the_sizes_need_the_access_of_the_other_console_pages(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "outside"})
        for unknown in ("nobody", "outside"):
            answer = client.get(f"/api/v1/consoles/{unknown}/history")
            assert answer.status_code == 404 and answer.json()["error"]["code"] == "NOT_FOUND"
        path = f"/api/v1/consoles/{agent}/history"
        assert client.get(path, headers={"x-forwarded-for": "10.0.0.9"}).status_code == 401
        account, page = {"username": "ana", "password": "a-long-password-1"}, {"x-nexus-ui": "1", "origin": "https://nexus.example"}
        assert client.post("/api/v1/operator-auth/account", json=account, headers={"x-nexus-ui": "1"}).status_code == 200
        world.deps.config.dashboard_local_only = False
        remote = TestClient(client.app, base_url="https://nexus.example", client=("10.0.0.9", 50000))
        assert remote.get(path).status_code == 401
        assert remote.post("/api/v1/operator-auth/login", json=account, headers=page).status_code == 200
        assert (remote.get(path).status_code, remote.get(f"/api/v1/consoles/{agent}/answers/x").status_code) == (403, 403)


def test_a_new_agent_has_no_choice(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", history="long")
        assert kept(world, agent) == []


def records(root):
    return [path.read_text(encoding="utf-8") for path in root.rglob("history.md")]


@pytest.mark.parametrize("keep", [True, False])
def test_the_file_goes_with_the_terminal_and_with_a_reset(world, launches, keep):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "claude_code", history="short")
        start(client, agent)
        assert "> Where is the cart?" in records(world.root)[0]
        end(client, agent)
        assert records(world.root) == []
        start(client, agent)
        reset(client, keep)
        assert records(world.root) == []


def test_the_file_of_an_earlier_nexus_has_no_messages(world, launches):  # noqa: F811
    """Its terminals ended with it, and nobody removed the file."""
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "claude_code", history="short")
        start(client, agent)
    world.start_again()
    with world.client() as client:
        assert not any(records(world.root))
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?" and records(world.root) == []


def test_antigravity_has_nothing_of_it_in_its_workspace(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "antigravity", history="long")
        start(client, agent)
        file, folder = Path(launches[-1].readable[-1]), client.app.state.console_machines.get(None).reports.folder(agent)
        assert file.exists() and not file.is_relative_to(os.path.realpath(folder))
        end(client, agent)
        change(client, agent, "codex", history="none")
        change(client, agent, "antigravity", history="none")
        start(client, agent)
        assert "history.md" not in launches[-1].system and records(world.root) == []
        end(client, agent)


def test_nothing_is_left_of_an_erased_agent(world, launches):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", harness="codex")
        ask(client, "Where is the cart?", agent)
        change(client, agent, "claude_code", history="short")
        start(client, agent)
        file = Path(launches[-1].readable[-1])
        assert file.exists()
        data(client.delete(f"/api/v1/agents/{agent}"))
        world.wait(lambda: not file.exists())


# -- another computer ------------------------------------------------------------------------


def test_an_agent_on_another_computer_reads_it_there(lan, launches):  # noqa: F811
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        assert ask(client, "Where is the cart?", agent) == "Answer 1 to: Where is the cart?"
        start(client, agent)
        change(client, agent, "pi", history="medium")
        assert item(client, agent)["open_conversation"] is None  # The terminal there ended.
        start(client, agent)
        first = Path(launches[-1].readable[-1])
        place = item(client, agent)["workspace_id"]
        assert first.is_relative_to(lan.root / "computer-0") and first.parents[1].name.startswith("history-") and place not in str(first)
        text = first.read_text()
        assert stat.S_IMODE(first.stat().st_mode) == 0o600 and text.startswith(RECORD)
        assert f"\n{first}\n" in launches[-1].system
        end(client, agent)
        assert first.read_text() == NO_RECORD and not any(text != NO_RECORD for text in records(lan.root))
        # A new text replaces it, also when it has the same size.
        size = len(text)
        with lan.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE messages SET body = replace(body, 'cart', 'tart'), subject = replace(subject, 'cart', 'tart')")
        start(client, agent)
        assert launches[-1].readable[-1] == str(first)
        assert len(first.read_text()) == size and "tart" in first.read_text()
        end(client, agent)
        # Without a terminal it is in front of the message, also there.
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert ask(client, "And then?", agent) == "Answer 2 to: And then?"
        assert [text.startswith(RECORD) for text in prompts(lan.root, "pi")] == [True, False]


def test_nothing_is_left_of_an_erased_agent_on_another_computer(lan, launches):  # noqa: F811
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        ask(client, "Where is the cart?", agent)
        change(client, agent, "pi", history="medium")
        start(client, agent)
        file = Path(launches[-1].readable[-1])
        assert "> Where is the cart?" in file.read_text()
        data(client.delete(f"/api/v1/agents/{agent}"))
        lan.wait(lambda: file.read_text() == NO_RECORD)


def test_a_message_that_waits_never_gets_the_new_harness_on_the_old_computer(lan, launches, monkeypatch):  # noqa: F811
    seen, run = [], ConsoleHost.run_turn

    async def turn(self, launch, prompt):
        seen.append((isinstance(self, LocalMachine), launch.harness))
        return await run(self, launch, prompt)

    monkeypatch.setattr(ConsoleHost, "run_turn", turn)
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = lan.agent(client, "Builder")
        lan.send("operator", agent, "This one will take long")
        lan.wait(lambda: lan.turns() == ["running"] and seen)
        lan.send("operator", agent, "Second")
        change(client, agent, "codex", machine_id=machine_id, project_root=str(lan.root / "there"), history="medium")
        lan.wait(lambda: lan.turns()[-1] == "answered")
        assert ask(client, "Third", agent).endswith(" to: Third")
        # The old harness can still take the second one before the change is saved.
        assert set(seen) == {(True, "claude_code"), (False, "codex")}


def test_a_terminal_here_ends_while_an_earlier_computer_is_away(lan, launches):  # noqa: F811
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        _, second = joined(lan, client, "second")
        agent = remote_agent(lan, client, machine_id)
        start(client, agent)
        computer.cut()
        lan.wait(lambda: not item(client, agent)["machine"]["online"])
        change(client, agent, "codex", history="none", machine_id=second)
        for harness in ("pi", "claude_code"):
            start(client, agent)
            began = time.monotonic()
            change(client, agent, harness, history="none")
            assert item(client, agent)["open_conversation"] is None and time.monotonic() - began < 4
        start(client, agent)
        end(client, agent)
        computer.back()


def test_all_steps_of_a_change_wait_once_for_a_computer_that_says_nothing(lan, launches, monkeypatch):  # noqa: F811
    monkeypatch.setattr("okto_nexus.application.agent_console._LEAVE_SECONDS", 2)
    silent = []

    def hang(name):
        real = getattr(ConsoleHost, name)

        async def call(self, *given, **more):
            if silent and not isinstance(self, LocalMachine):
                await asyncio.sleep(30)
            return await real(self, *given, **more)

        monkeypatch.setattr(ConsoleHost, name, call)

    hang("inspect")
    hang("close")
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        start(client, agent)
        silent.append(True)
        began = time.monotonic()
        change(client, agent, "pi", history="none", machine_id=None, project_root=str(lan.project))
        assert time.monotonic() - began < 3.5


@pytest.mark.parametrize("changes", [["pi"], ["pi", "codex"]])
def test_a_change_during_the_first_answer_and_a_restart_do_not_mix_the_conversations(lan, launches, changes):  # noqa: F811
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id, harness="codex")
        lan.send("operator", agent, "Look for the cart slowly")
        lan.wait(lambda: lan.turns() == ["running"])
        time.sleep(0.4)
        for harness in changes:
            change(client, agent, harness, history="medium")
    lan.start_again()
    with lan.client() as client:
        lan.wait(lambda: lan.turns() == ["answered"])
        assert kept(lan, agent) == [(harness, "medium") for harness in reversed(changes)] + [("codex", None)]
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert prompts(lan.root, changes[-1])[-1].startswith(RECORD)
        # The conversation of the answer has the name that Codex gave to it, so it can be opened again.
        with lan.deps.connection_factory.unit_of_work(write=False) as uow:
            first = SqliteAgentConsoleRepository().sessions(uow, agent)[-1]
        assert list((lan.root / "codex").glob(f"sessions/*/*/*/*{first.native_session_id}*"))


def test_a_change_is_saved_when_the_computer_that_the_agent_leaves_is_away(lan, launches, monkeypatch):  # noqa: F811
    monkeypatch.setattr("okto_nexus.application.agent_console._LEAVE_SECONDS", 0.3)
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        ask(client, "Where is the cart?", agent)
        start(client, agent)
        computer.cut()
        lan.wait(lambda: not item(client, agent)["machine"]["online"])
        began = time.monotonic()
        change(client, agent, "pi", history="short", machine_id=None, project_root=str(lan.project))
        assert time.monotonic() - began < 5
        assert ask(client, "And now?", agent) == "Answer 1 to: And now?"
        assert prompts(lan.root, "pi")[0].startswith(RECORD)
        computer.back()
        lan.wait(lambda: not computer.machine.host.running())  # It ends the terminal when it returns.


# -- the database --------------------------------------------------------------------------------


def test_a_database_of_the_version_before_gets_the_column(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    for path in _default_migrations_dir().glob("*.sql"):
        if int(path.name[:3]) <= 202:
            shutil.copy(path, old)
    factory = ConnectionFactory(NexusConfig(home_dir=tmp_path / "home"))
    assert MigrationRunner(factory, migrations_dir=old).apply()[-1] == 202
    with factory.unit_of_work() as uow:
        uow.connection.execute("PRAGMA defer_foreign_keys = ON")
        uow.connection.execute("INSERT INTO workspaces (workspace_id, display_name, root_realpath, last_seen_at, created_at) VALUES ('w','w','/','x','x')")
        uow.connection.execute("INSERT INTO agents (agent_id, created_at) VALUES ('ana', 'x')")
        uow.connection.execute("INSERT INTO agent_native_sessions (native_session_id, agent_id, workspace_id, harness, created_at, last_opened_at) "
                               "VALUES ('one', 'ana', 'w', 'codex', 'x', 'x')")
    assert MigrationRunner(factory).apply() == [203]
    repository = SqliteAgentConsoleRepository()
    with factory.unit_of_work() as uow:
        assert [(found.native_session_id, found.history) for found in repository.sessions(uow, "ana")] == [("one", None)]
        profile = ConsoleProfile("ana", "w", "pi")
        repository.add_session(uow, native_session_id="two", profile=profile, now="y", history="long")
        repository.renew_session(uow, "two", identity="three")
        assert [(found.native_session_id, found.history) for found in repository.sessions(uow, "ana")] == [("three", "long"), ("one", None)]
        with pytest.raises(Exception, match="CHECK constraint failed"):
            repository.add_session(uow, native_session_id="four", profile=profile, now="z", history="none")
