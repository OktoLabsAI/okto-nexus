"""Antigravity works like every other persistent agent, with a companion program beside it."""

from __future__ import annotations

import asyncio
import http.server
import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from antigravity_harness import ANTIGRAVITY
from console_harness import harness_arguments
from nexus_connector_core import console
from nexus_connector_core.console.harness import antigravity_model
from test_agent_console import create, item, posix_only, read_until, say, stream
from test_agent_console_answers import world  # noqa: F401
from test_harness_sessions import ask, listed

from okto_nexus.application.agent_console import AgentConsoleService
from okto_nexus.domain.agent_console import ConsoleProfile

pytestmark = posix_only
COMPANIONS = Path(console.__file__).with_name("companions")
OPEN = "/api/v1/consoles/code-reviewer/open"
END = "/api/v1/consoles/code-reviewer/end"


@pytest.fixture
def agy(world, tmp_path, monkeypatch):  # noqa: F811
    program = tmp_path / "bin" / "agy"
    program.write_text(ANTIGRAVITY.format(python=sys.executable), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "parent")
    monkeypatch.setenv("DEMO_LOG", str(tmp_path / "turns.log"))
    # A Unix socket needs a short path.
    monkeypatch.setenv("TMPDIR", "/tmp")
    with world.client() as client:
        yield client, world.project, tmp_path


def make(client, project, **changes):
    definition = {"harness": "antigravity", "model": "gemini-4-neon", "thinking": "low", "answers_messages": True}
    reply = create(client, project, **definition | changes)
    assert reply.status_code == 200, reply.text


def turns(root):
    path = root / "turns.log"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def home(root):
    return root / "person" / ".gemini" / "antigravity-cli"


def until(check, seconds=10):
    deadline = time.monotonic() + seconds
    while not (value := check()):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    return value


def processes(root):
    lines = subprocess.run(["/bin/ps", "-axwwo", "command"], capture_output=True, text=True).stdout.splitlines()
    return [line for line in lines if str(root / "bin" / "agy") in line]


def state(client):
    return item(client)["activity"]["state"]


def ready(client, ws):
    """The companion finished its own steps before the first message."""
    seen = read_until(ws, "ESC")
    until(lambda: state(client) == "idle")
    time.sleep(0.6)
    return seen


def test_answers_and_the_terminal_share_the_conversation(agy):
    client, project, root = agy
    make(client, project)
    assert ask(client, "Is it green?") == "Answer 1 to: Is it green?"
    [conversation] = item(client)["conversations"]
    assert (home(root) / "conversations" / f"{conversation['id']}.db").exists()
    assert ask(client, "And now?") == "Answer 2 to: And now?"
    first, second = turns(root)
    assert first["args"][-4:] == ["--effort", "low", "--mode", "plan"] and first["leaked"] == []
    assert "You are the agent code-reviewer" in first["rule"] and "trigger: always_on" in first["rule"]
    # The key is only in the environment, and the added folder stays the same.
    assert first["key"] and first["key"] not in json.dumps([first["args"], first["servers"]])
    assert first["args"][first["args"].index("--add-dir") + 1] == second["args"][second["args"].index("--add-dir") + 1]

    assert client.post(OPEN, json={}).json()["data"]["conversation"] == conversation["id"]
    with stream(client) as ws:
        ready(client, ws)
        assert item(client)["open_conversation"] == conversation["id"]
        say(ws, "Typed by the person")
        read_until(ws, "Answer 3 to: Typed by the person")
        until(lambda: state(client) == "idle")
        client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "Live words"})
        read_until(ws, "Answer 4 to: Live words")
        client.post(END)
    until(lambda: not processes(root))


def test_a_message_enters_the_work_and_never_a_draft_or_a_question(agy):
    client, project, _root = agy
    make(client, project)
    client.post(OPEN, json={})

    def send(text):
        client.post("/api/v1/consoles/code-reviewer/ask", json={"text": text})

    with stream(client) as ws:
        ready(client, ws)
        say(ws, "work slowly")
        busy = until(lambda: state(client) == "working" and (item(client)["activity"]["tasks"] or [{}])[0].get("text"))
        assert busy == "work slowly"
        send("Into the work")
        read_until(ws, "INJECTED")
        read_until(ws, "to: Into the work")
        until(lambda: state(client) == "idle")

        ws.send_text(json.dumps({"type": "input", "data": "half a sen"}))
        time.sleep(0.5)
        send("After the draft")
        time.sleep(1.5)
        assert item(client)["waiting_messages"] == 1 and state(client) == "idle"
        say(ws, "tence")
        seen = read_until(ws, "to: After the draft")
        assert 'USER "half a sentence"' in seen
        until(lambda: state(client) == "idle")

        ws.send_text(json.dumps({"type": "input", "data": "ab"}))
        time.sleep(0.3)
        ws.send_text(json.dumps({"type": "input", "data": "\x7f\x7f"}))
        send("After the words went away")
        read_until(ws, "to: After the words went away")
        until(lambda: state(client) == "idle")

        say(ws, "ask me first")
        read_until(ws, "ALLOW?")
        until(lambda: state(client) == "asks")
        send("While it asks")
        time.sleep(1.5)
        assert state(client) == "asks"
        ws.send_text(json.dumps({"type": "input", "data": "y"}))
        assert "ALLOWED y" in read_until(ws, "to: While it asks")
        client.post(END)


def test_only_the_tools_of_nexus_need_no_question(agy):
    client, project, _root = agy
    make(client, project)
    client.post(OPEN, json={})
    with stream(client) as ws:
        ready(client, ws)
        say(ws, "use tools")
        lines = [line for line in read_until(ws, "Answer 1").splitlines() if line.startswith("TOOL")]
        assert [line.endswith('{"decision": "auto_approve"}') for line in lines] == [True, True, False]
        assert lines[2].endswith("{}")
        client.post(END)


def test_a_file_of_the_person_needs_no_question(agy):
    client, project, _root = agy
    make(client, project)
    place = item(client)["workspace_id"]
    sent = client.post("/api/v1/meta-harness/artifacts", params={"workspace": place, "filename": "note.txt"}, content=b"one")
    detail = sent.json()["data"]
    folder = Path(client.app.state.deps.repos.artifact_store.folder(workspace_id=place, agent_id="operator"))
    file = folder / detail["artifact_id"] / "note.txt"
    assert file.read_bytes() == b"one"
    client.post(OPEN, json={})
    with stream(client) as ws:
        ready(client, ws)
        say(ws, f"use tools {file} {folder}/../../secret.txt /etc/hosts")
        lines = [line for line in read_until(ws, "Answer 1").replace("\r", "").splitlines() if line.startswith("TOOL read_file")]
        assert [line.endswith('{"decision": "auto_approve"}') for line in lines] == [True, False, False]
        client.post(END)


def test_the_companion_waits_until_the_person_trusts_the_folder(agy, monkeypatch):
    client, project, _root = agy
    monkeypatch.setenv("DEMO_TRUST", "1")
    make(client, project)
    client.post(OPEN, json={})
    with stream(client) as ws:
        read_until(ws, "Do you trust this folder?")
        until(lambda: state(client) == "asks")
        client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "Too early"})
        time.sleep(1.5)
        assert state(client) == "asks" and item(client)["waiting_messages"] == 1
        ws.send_text(json.dumps({"type": "input", "data": "\r"}))
        read_until(ws, "to: Too early")
        client.post(END)


@pytest.mark.parametrize("late", [False, True])
def test_a_conversation_started_inside_antigravity_continues(agy, monkeypatch, late):
    client, project, _root = agy
    make(client, project)
    learn, named, allowed, learned = AgentConsoleService._learn, *(threading.Event() for _ in range(3))

    async def record(self, *names):
        """A slow computer writes the name of the first conversation when the second one is already open."""
        named.set()
        await asyncio.to_thread(allowed.wait, 30)
        await learn(self, *names)
        learned.set()

    monkeypatch.setattr(AgentConsoleService, "_learn", record)
    if not late:
        allowed.set()
    client.post(OPEN, json={})
    with stream(client) as ws:
        ready(client, ws)
        say(ws, "one")
        read_until(ws, "Answer 1 to: one")
        first = until(lambda: item(client)["open_conversation"])
        until(lambda: state(client) == "idle")
        assert not late or named.wait(10)
        say(ws, "/clear")
        read_until(ws, "CLEARED")
        say(ws, "two")
        read_until(ws, "Answer 1 to: two")
        second = until(lambda: (now := item(client)["open_conversation"]) != first and now)
        until(lambda: state(client) == "idle")
        allowed.set()
        assert learned.wait(10)
        client.post(END)
    assert ask(client, "three") == "Answer 2 to: three"
    assert item(client)["conversations"][0]["id"] == second


def test_a_separate_session_keeps_nothing(agy):
    client, project, root = agy
    make(client, project)
    ask(client, "Remember this")

    def kept():
        return sorted(path.name for name in ("conversations", "brain") for path in (home(root) / name).iterdir())

    before = kept()
    sent = client.post("/api/v1/consoles/code-reviewer/ask", json={"text": "One task", "stateless": True}).json()["data"]
    until(lambda: client.get(f"/api/v1/consoles/code-reviewer/answers/{sent['message_id']}").json()["data"]["state"] == "answered")
    assert "This session does one task" in turns(root)[-1]["rule"] and "--conversation" not in turns(root)[-1]["args"]
    assert kept() == before


def test_the_sender_learns_why_antigravity_failed(agy):
    client, project, _root = agy
    make(client, project)
    assert "Your account has no credit." in ask(client, "break it")


def person(client, project, root):
    """A session of the person: one that a terminal made and that no agent has."""
    make(client, project, name="Person")
    client.post("/api/v1/consoles/person/open", json={})
    with stream(client, "person") as ws:
        read_until(ws, "ESC")
        time.sleep(0.6)
        say(ws, "Fix the basket")
        read_until(ws, "Answer 1")
        session = until(lambda: item(client, "person")["open_conversation"])
        client.post("/api/v1/consoles/person/end")
    until(lambda: not processes(root))
    assert client.delete("/api/v1/agents/person").status_code == 200
    return session


def test_sessions_of_the_person_can_be_continued_or_copied(agy):
    import fcntl  # Not on Windows.
    client, project, root = agy
    session = person(client, project, root)
    [found] = listed(client, "antigravity")
    assert (found["id"], found["request"], found["model"], found["thinking"]) == (session, "Fix the basket", "gemini-4-neon", "low")
    assert found["open"] is False and found["folder"] == str(project.resolve())
    lock = home(root) / "presence" / f"{session}.lock"
    with lock.open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert listed(client, "antigravity")[0]["open"] is True

    original = {"id": session, "copy": True}
    make(client, project, name="Copy", session=original)
    assert ask(client, "In the copy", "copy") == "Answer 2 to: In the copy"
    make(client, project, name="Seen", session=original)
    client.post("/api/v1/consoles/seen/open", json={})
    with stream(client, "seen") as ws:
        read_until(ws, "FORKED")
        read_until(ws, "ESC")
        copy = until(lambda: item(client, "seen")["open_conversation"])
        client.post("/api/v1/consoles/seen/end")
    assert len({session, copy, item(client, "copy")["conversations"][0]["id"]}) == 3
    make(client, project, session={"id": session, "copy": False})
    assert ask(client, "In the original") == "Answer 2 to: In the original"


def test_a_copy_without_a_terminal_needs_a_trusted_folder(agy, monkeypatch):
    client, project, root = agy
    session = person(client, project, root)
    make(client, project, name="Copy", session={"id": session, "copy": True})
    monkeypatch.setenv("DEMO_TRUST", "1")
    sent = client.post("/api/v1/consoles/copy/ask", json={"text": "Hello"}).json()["data"]["message_id"]
    answer = until(lambda: (now := client.get(f"/api/v1/consoles/copy/answers/{sent}").json()["data"])["state"] == "failed" and now)
    assert "asks if you trust the project folder" in answer["answer"]


def test_antigravity_lists_its_models(agy):
    client, _project, _root = agy
    answer = client.get("/api/v1/consoles/harnesses/antigravity/models")
    assert answer.json()["data"] == {"default_thinking": ["low", "high"], "models": [
        {"id": "gemini-4-neon", "name": "Gemini Neon", "description": None, "group": None, "thinking": ["low", "high"]},
        {"id": "gemini-solo", "name": "Gemini Solo", "description": None, "group": None, "thinking": []}]}
    assert antigravity_model("gemini-4-neon-xhigh") == ("gemini-4-neon", "xhigh")
    assert antigravity_model("gemini-solo") == ("gemini-solo", None)


def test_the_mode_that_asks_is_a_setting():
    [text] = harness_arguments(ConsoleProfile("one", "ws", "antigravity", permission_mode="manual"), "abc", turn=True)
    assert json.loads(text)["settings"] == {"agentMode": "", "toolPermission": "request-review"}


def test_the_tools_of_nexus_reach_a_program(tmp_path, monkeypatch):
    seen = []

    class Nexus(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            message = json.loads(self.rfile.read(int(self.headers["content-length"])))
            seen.append((message["method"], self.headers["x-api-key"], self.headers["mcp-session-id"]))
            events = message["method"] == "tools/list"
            body = b"" if "id" not in message else json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"é": 1}}).encode()
            self.send_response(200 if body else 202)
            self.send_header("mcp-session-id", "one")
            self.send_header("content-type", "text/event-stream" if events else "application/json")
            self.end_headers()
            self.wfile.write(b"event: message\ndata: " + body + b"\n\n" if events else body)

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Nexus)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OKTO_CONSOLE_URL", f"http://127.0.0.1:{server.server_port}/mcp")
    monkeypatch.setenv("OKTO_CONSOLE_KEY", "secret")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    with subprocess.Popen([sys.executable, "-I", "-S", COMPANIONS / "nexus_tools.py"], stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, text=True) as process:
        def call(method, **more):
            process.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method, **more}) + "\n")
            process.stdin.flush()

        call("initialize", id=1)
        assert json.loads(process.stdout.readline()) == {"jsonrpc": "2.0", "id": 1, "result": {"é": 1}}
        call("notifications/initialized")
        call("tools/list", id=2)
        assert json.loads(process.stdout.readline())["id"] == 2
        server.shutdown()
        server.server_close()
        call("tools/call", id=3)
        assert "Nexus did not answer" in json.loads(process.stdout.readline())["error"]["message"]
        process.stdin.close()
    assert seen[0] == ("initialize", "secret", None) and ("tools/list", "secret", "one") in seen
