"""Codex works like every other persistent agent, with a companion program beside it."""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest
from codex_harness import CODEX
from console_harness import harness_arguments
from nexus_connector_core import console
from nexus_connector_core.console.harness import turn_session
from nexus_connector_core.console.sessions import StoredSessions
from test_agent_console import (
    create,
    item,
    posix_only,
    read_until,
    say,
    stream,
)
from test_agent_console_answers import world  # noqa: F401
from test_harness_sessions import ask, listed, write

from okto_nexus.domain.agent_console import ConsoleProfile

pytestmark = posix_only
COMPANIONS = Path(console.__file__).with_name("companions")


@pytest.fixture
def codex(world, tmp_path, monkeypatch):  # noqa: F811
    program = tmp_path / "bin" / "codex"
    program.write_text(CODEX.format(python=sys.executable, companions=str(COMPANIONS)), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setenv("CODEX_THREAD_ID", "parent")
    monkeypatch.setenv("DEMO_LOG", str(tmp_path / "turns.log"))
    # A Unix socket needs a short path.
    monkeypatch.setenv("TMPDIR", "/tmp")
    with world.client() as client:
        yield client, world.project, tmp_path


def make(client, project, **changes):
    reply = create(client, project, **{"harness": "codex", "model": "small", "answers_messages": True} | changes)
    assert reply.status_code == 200, reply.text
    return reply.json()["data"]["agent_id"]


def turns(root):
    path = root / "turns.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def until(check, seconds=8):
    deadline = time.monotonic() + seconds
    while not (value := check()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return value


def processes(root):
    """The programs of this test, without the ones of a parallel test."""
    lines = subprocess.run(["/bin/ps", "-axwwo", "command"], capture_output=True, text=True).stdout.splitlines()
    return [line for line in lines if str(root / "bin" / "codex") in line]


def test_answers_and_the_terminal_share_the_conversation_that_codex_named(codex):
    client, project, root = codex
    make(client, project)
    assert ask(client, "Is it green?") == "Answer 1 to: Is it green?"
    [conversation] = item(client)["conversations"]
    [saved] = (root / "codex").glob("sessions/*/*/*/*.jsonl")
    assert conversation["id"] in saved.name
    assert ask(client, "And now?") == "Answer 2 to: And now?"
    assert len(item(client)["conversations"]) == 1
    first = turns(root)[0]
    assert (first["model"], first["sandbox"], first["policy"], first["ephemeral"]) == ("small", "read-only", "never", False)
    assert "You are the agent code-reviewer" in first["text"] and "Be brief." in first["text"]
    assert first["key"] and first["key"] not in json.dumps(first["server"]) and first["leaked"] == []

    assert client.post("/api/v1/consoles/code-reviewer/open", json={}).json()["data"]["conversation"] == conversation["id"]
    with stream(client) as ws:
        assert f'"resume", "{conversation["id"]}"' in read_until(ws, '"foreground": true')
        until(lambda: item(client)["activity"]["state"] == "idle")
        say(ws, "Typed by the person")
        read_until(ws, "Answer 3 to: Typed by the person")
        client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "Live words"})
        read_until(ws, "Live words")
        assert item(client)["open_conversation"] == conversation["id"]
        client.post("/api/v1/consoles/code-reviewer/end")
    until(lambda: not processes(root))


def test_a_conversation_started_inside_codex_continues(codex):
    client, project, root = codex
    make(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        read_until(ws, "READY")
        first = until(lambda: item(client)["open_conversation"])
        say(ws, "one")
        read_until(ws, "Answer 1 to: one")
        say(ws, "/new")
        read_until(ws, "NEW")
        second = until(lambda: (now := item(client)["open_conversation"]) != first and now)
        say(ws, "two")
        read_until(ws, "Answer 1 to: two")
        say(ws, "/resume " + first)
        read_until(ws, "RESUMED")
        say(ws, "three")
        read_until(ws, "Answer 2 to: three")
        until(lambda: item(client)["open_conversation"] == first)
        client.post("/api/v1/consoles/code-reviewer/end")
    until(lambda: not processes(root))
    assert ask(client, "four") == "Answer 3 to: four"
    assert item(client)["conversations"][0]["id"] == first != second


def test_codex_tells_what_it_does_and_the_person_answers_its_questions(codex):
    client, project, _root = codex
    make(client, project, permission_mode="acceptEdits")
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        read_until(ws, "READY")
        until(lambda: item(client)["activity"]["state"] == "idle")
        say(ws, "work slowly")
        busy = until(lambda: (now := item(client)["activity"])["state"] == "working" and now["tasks"][0]["text"] and now)
        assert busy["tasks"][0]["text"] == "work slowly"
        client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "ask me first"})
        read_until(ws, "ALLOW?")
        until(lambda: item(client)["activity"]["state"] == "asks")
        say(ws, "y")
        read_until(ws, "(allowed: accept)")
        until(lambda: item(client)["activity"]["state"] == "idle")
        client.post("/api/v1/consoles/code-reviewer/end")
    assert "(allowed: decline)" in ask(client, "ask me now")  # Nobody is there to say yes.


def test_the_terminal_ends_when_the_server_of_codex_stops(codex):
    client, project, root = codex
    make(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        read_until(ws, "READY")
        lines = subprocess.run(["/bin/ps", "-axwwo", "pid,command"], capture_output=True, text=True).stdout.splitlines()
        [server] = [int(line.split()[0]) for line in lines if str(root / "bin" / "codex") + " app-server --listen" in line]
        os.kill(server, signal.SIGKILL)
        read_until(ws, "The server of Codex stopped.")
    until(lambda: item(client)["open_conversation"] is None and not processes(root))


def test_a_separate_session_keeps_nothing(codex):
    client, project, root = codex
    make(client, project)
    ask(client, "Remember this")
    before = sorted((root / "codex").glob("sessions/*/*/*/*"))
    sent = client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "One task", "stateless": True}).json()["data"]
    until(lambda: client.get(f"/api/v1/consoles/code-reviewer/answers/{sent['message_id']}").json()["data"]["state"] == "answered")
    assert turns(root)[-1]["ephemeral"] is True and "This session does one task" in turns(root)[-1]["text"]
    assert sorted((root / "codex").glob("sessions/*/*/*/*")) == before
    assert len(item(client)["conversations"]) == 1


def test_changed_settings_reach_the_same_conversation(codex):
    client, project, root = codex
    make(client, project, thinking="high")
    ask(client, "one")
    body = {"harness": "codex", "project_root": str(project), "answers_messages": True, "model": None,
            "instructions": "Be long.", "permission_mode": "auto"}
    assert client.put("/api/v1/consoles/code-reviewer/profile", json=body).status_code == 200
    assert ask(client, "two") == "Answer 2 to: two"
    last = turns(root)[-1]
    assert (last["model"], last["effort"], last["sandbox"]) == ("usual-model", None, "workspace-write")
    assert (last["policy"], last["reviewer"]) == ("on-request", "auto_review")
    assert "Be long." in last["text"] and "They replace earlier ones" in last["text"]


def test_the_sender_learns_why_codex_failed(codex, monkeypatch):
    client, project, _root = codex
    make(client, project)
    assert "Your account has no credit." in ask(client, "break it")
    monkeypatch.setenv("DEMO_BROKEN", "1")
    assert "the configuration is not valid" in ask(client, "again")


def person(root, folder, text="Fix the basket", *rows, source="vscode", policy="on-request", session=None):
    session = session or str(uuid.uuid4())
    write(root / "codex" / "sessions" / "2026" / "01" / "02" / f"rollout-2026-01-02T03-04-05-{session}.jsonl",
          {"type": "session_meta", "payload": {"id": session, "cwd": str(folder), "source": source}},
          {"type": "turn_context", "payload": {"model": "big", "effort": "high", "approval_policy": policy,
                                               "sandbox_policy": {"type": "workspace-write"}}},
          {"type": "event_msg", "payload": {"type": "item_completed", "item": {
              "type": "UserMessage", "content": [{"type": "text", "text": text}]}}}, *rows)
    return session


def test_sessions_of_the_person_can_be_continued_or_copied(codex):
    import fcntl  # Not on Windows.
    client, project, root = codex
    session = person(root, project)
    person(root, project, source="exec")
    person(root, project, source={"subagent": "review"})
    index = root / "codex" / "session_index.jsonl"
    index.write_text(json.dumps({"id": session, "thread_name": "Guess"}) + "\n" + json.dumps({"id": session, "thread_name": "Basket"}) + "\n")
    [found] = listed(client, "codex")
    assert (found["id"], found["name"], found["request"], found["open"]) == (session, "Basket", "Fix the basket", False)
    assert (found["model"], found["thinking"], found["permission_mode"]) == ("big", "high", "acceptEdits")

    lock = root / "codex" / "thread-writer-locks" / f"{session}.lock"
    lock.parent.mkdir()
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert listed(client, "codex")[0]["open"] is True
        refused = create(client, project, harness="codex", session={"id": session, "copy": False})
        assert refused.status_code == 409 and "for some time after its terminal closed" in refused.text
        make(client, project, name="Copy", session={"id": session, "copy": True})
        assert ask(client, "In the copy", "copy") == "Answer 2 to: In the copy"
    [copy] = item(client, "copy")["conversations"]
    assert copy["id"] != session and "In the copy" not in next((root / "codex").glob(f"sessions/*/*/*/*{session}.jsonl")).read_text()

    make(client, project, session={"id": session, "copy": False})
    assert ask(client, "In the original") == "Answer 2 to: In the original"
    assert [row["id"] for row in item(client)["conversations"]] == [session]
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert "open in another Codex terminal" in ask(client, "Now it is open there")


def test_a_renamed_session_is_read_again(codex):
    _client, project, root = codex
    reader, session = StoredSessions(), person(root, project)
    assert reader.find("codex", session).name is None
    (root / "codex" / "session_index.jsonl").write_text(json.dumps({"id": session, "thread_name": "Basket"}) + "\n")
    assert reader.find("codex", session).name == "Basket"


def test_codex_lists_its_models(codex):
    client, _project, _root = codex
    answer = client.get("/api/v1/consoles/harnesses/codex/models")
    assert answer.json()["data"] == {"default_thinking": ["low", "high"], "models": [
        {"id": "big", "name": "Big", "description": "For complex work", "group": None, "thinking": ["low", "high"]},
        {"id": "small", "name": "Small", "description": None, "group": None, "thinking": []}]}


def test_only_the_companion_reads_the_request():
    profile = ConsoleProfile("one", "ws", "codex", permission_mode="manual", thinking="low", instructions="-x")
    [text] = harness_arguments(profile, "abc", resume=False, copied_from="old", turn=True, tools=True)
    request = json.loads(text)
    assert (request["session"], request["copy"], request["turn"], request["keep"]) == (None, "old", True, True)
    assert request["settings"] == {"sandbox_mode": "read-only", "approval_policy": "on-request", "approvals_reviewer": "user",
                                   "model_reasoning_effort": "low"}
    assert turn_session("codex", '{"session_id": "abc"}') == "abc"
    assert turn_session("claude_code", '{"session_id": "abc"}') is None and turn_session("codex", "text") is None


def test_the_companions_use_only_the_standard_library():
    for path in COMPANIONS.glob("*.py"):
        names = set(re.findall(r"^\s*(?:from|import) (\w+)", path.read_text(encoding="utf-8"), re.MULTILINE))
        assert names - {"common", "__future__"} <= sys.stdlib_module_names, path
        assert os.access(path, os.R_OK)
