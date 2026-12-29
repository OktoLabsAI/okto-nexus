"""Persistent agents and their real terminal, driven through the HTTP app."""

from __future__ import annotations

import json
import os
import re
import sys
import time

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.outbound.console.harnesses import (
    InstalledHarnesses,
    terminal_environment,
)
from okto_nexus.adapters.outbound.console.terminals import (
    VIEWER_BYTES,
    Terminal,
    Viewer,
)
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.domain.agent_console import (
    ConsoleProfile,
    agent_id_from_name,
    harness_arguments,
    validate_model,
)
from okto_nexus.errors import OktoNexusError

ORIGIN = {"origin": "http://127.0.0.1:8202"}
posix_only = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX pseudo terminals.")

# Behaves like a harness: owns the terminal, keeps a history file after the
# first message, refuses to resume an unknown conversation.
HARNESS = r'''#!{python}
import json, os, pathlib, signal, sys
args = sys.argv[1:]
session = args[1]
history = pathlib.Path(os.environ["CLAUDE_CONFIG_DIR"], "projects", "demo", session + ".jsonl")
if args[0] == "--resume" and not history.exists():
    print("No conversation found"); sys.exit(1)
def size(*_):
    columns, rows = os.get_terminal_size(0)
    print("SIZE %dx%d" % (columns, rows), flush=True)
signal.signal(signal.SIGWINCH, size)
print("READY " + json.dumps(dict(args=args, tty=os.isatty(0), folder=os.getcwd(), term=os.environ["TERM"],
      leaked=[k for k in os.environ if k.startswith("OKTO_NEXUS_") or k == "CLAUDECODE"],
      foreground=os.tcgetpgrp(0) == os.getpgrp())), flush=True)
size()
for line in sys.stdin:
    history.parent.mkdir(parents=True, exist_ok=True)
    with history.open("a") as stream: stream.write(line)
    if line.strip() == "exit": print("BYE"); sys.exit(7)
    print("SAID " + line.strip(), flush=True)
'''


@pytest.fixture
def setup(tmp_path, monkeypatch):
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "claude"
    program.write_text(HARNESS.replace("{python}", sys.executable), encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("OKTO_NEXUS_LOG_LEVEL", "warning")
    project = tmp_path / "shop"
    project.mkdir()
    deps = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
    app = build_app(deps)
    with TestClient(app, base_url="http://127.0.0.1:8202", client=("127.0.0.1", 50000)) as client:
        yield client, deps, project


def create(client, project, **changes):
    body = {"name": "Code Reviewer", "harness": "claude_code", "project_root": str(project),
            "model": "opus", "instructions": "Be brief.", "permission_mode": "plan"} | changes
    return client.post("/api/v1/consoles", json=body)


def item(client, agent_id="code-reviewer"):
    data = client.get("/api/v1/consoles").json()["data"]
    return next(row for row in data["items"] if row["agent_id"] == agent_id)


def read_until(ws, text, seen=""):
    deadline = time.monotonic() + 15
    while text not in seen:
        assert time.monotonic() < deadline, seen
        message = ws.receive()
        if message["type"] == "websocket.close":
            raise AssertionError(f"closed with {message.get('code')} after {seen!r}")
        seen += (message.get("bytes") or b"").decode() + (message.get("text") or "")
    return seen


def stream(client, agent_id="code-reviewer", headers=ORIGIN):
    return client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent_id}/stream", headers=headers)


def say(ws, text):
    ws.send_text(json.dumps({"type": "input", "data": text + "\r"}))


# -- definition ------------------------------------------------------------


def test_one_request_creates_an_agent_ready_to_open(setup):
    client, _, project = setup
    created = create(client, project)
    assert created.status_code == 200, created.text
    assert created.json()["data"] == {"agent_id": "code-reviewer"}  # No key to copy.
    row = item(client)
    assert (row["name"], row["harness_label"], row["model"], row["instructions"], row["permission_mode"]) == (
        "Code Reviewer", "Claude Code", "opus", "Be brief.", "plan")
    assert row["project"] == os.path.realpath(project)
    assert row["conversations"] == [] and row["open_conversation"] is None
    assert create(client, project).json()["data"]["agent_id"] == "code-reviewer-2"


@pytest.mark.parametrize("changes", [
    {"harness": "vim"}, {"project_root": "relative"}, {"project_root": "/does/not/exist"},
    {"model": "--dangerous"}, {"permission_mode": "bypassPermissions"}, {"name": "!!!"},
])
def test_invalid_definition_creates_nothing(setup, changes):
    client, _, project = setup
    before = len(client.get("/api/v1/agents").json()["data"]["items"])
    assert create(client, project, **changes).status_code == 422
    assert len(client.get("/api/v1/agents").json()["data"]["items"]) == before


def test_an_existing_agent_can_receive_a_console(setup):
    client, _, project = setup
    client.post("/api/v1/agents", json={"agent_id": "older"})
    body = {"harness": "claude_code", "project_root": str(project)}
    assert client.put("/api/v1/consoles/older/profile", json=body).status_code == 200
    assert item(client, "older")["harness"] == "claude_code"
    assert client.put("/api/v1/consoles/missing/profile", json=body).status_code == 404
    assert client.put("/api/v1/consoles/operator/profile", json=body).status_code == 404


def test_arguments_never_let_text_become_an_option():
    profile = ConsoleProfile("a", "w", "pi", "openai/gpt-4o", "--no-tools")
    assert harness_arguments(profile, "id", resume=True) == (
        "--session-id", "id", "--model", "openai/gpt-4o",
        "--append-system-prompt", "Agent instructions:\n--no-tools")
    assert agent_id_from_name("  Revisão de Código ") == "revisao-de-codigo"
    with pytest.raises(OktoNexusError):
        validate_model("-x")


# -- terminal --------------------------------------------------------------


@posix_only
def test_terminal_is_real_and_the_conversation_survives(setup):
    client, _, project = setup
    create(client, project)
    first = client.post("/api/v1/consoles/code-reviewer/open", json={"columns": 90, "rows": 25})
    assert first.status_code == 200, first.text
    conversation = first.json()["data"]["conversation"]
    with stream(client) as ws:
        assert ws.receive_json() == {"type": "start", "replay": False}
        seen = read_until(ws, "SIZE")
        ready = json.loads(re.search(r"READY (\{.*\})", seen)[1])
        assert ready["args"] == ["--session-id", conversation, "--model", "opus", "--permission-mode", "plan",
                                 "--append-system-prompt", "Agent instructions:\nBe brief."]
        assert ready["tty"] and ready["foreground"] and ready["term"] == "xterm-256color"
        assert ready["folder"] == os.path.realpath(project) and ready["leaked"] == []
        assert "SIZE 90x25" in read_until(ws, "SIZE 90x25", seen)
        ws.send_text(json.dumps({"type": "resize", "columns": 120, "rows": 40}))
        read_until(ws, "SIZE 120x40")
        say(ws, "olá")
        read_until(ws, "SAID olá")
    # Closing the window keeps the harness. A new window sees the recent output.
    assert item(client)["open_conversation"] == conversation
    with stream(client) as ws:
        assert ws.receive_json() == {"type": "start", "replay": True}
        assert "READY" in read_until(ws, "SAID olá")
        say(ws, "exit")
        assert '"code": 7' in read_until(ws, '"ended"')
    assert item(client)["open_conversation"] is None
    assert [row["id"] for row in item(client)["conversations"]] == [conversation]
    # Opening again resumes the same native session.
    again = client.post("/api/v1/consoles/code-reviewer/open", json={}).json()["data"]
    assert again["conversation"] == conversation
    with stream(client) as ws:
        assert f'"--resume", "{conversation}"' in read_until(ws, "SIZE")


@posix_only
def test_new_conversation_keeps_the_previous_one(setup):
    client, _, project = setup
    create(client, project)
    opened = lambda name: client.post("/api/v1/consoles/code-reviewer/open", json={"conversation": name})
    first = opened("last").json()["data"]["conversation"]
    assert opened("new").json()["data"]["conversation"] == first  # Still empty, so it is reused.
    with stream(client) as ws:
        say(ws, "one")
        read_until(ws, "SAID one")
    second = opened("new").json()["data"]["conversation"]
    assert second != first and item(client)["open_conversation"] == second
    assert opened(first).json()["data"]["conversation"] == first
    assert opened("not-mine").status_code == 404
    with stream(client) as ws:
        read_until(ws, "SIZE")
        assert client.post("/api/v1/consoles/code-reviewer/end").json()["data"]["ended"] is True
        assert '"ended", "code": null' in read_until(ws, '"ended"')
    assert item(client)["open_conversation"] is None


@posix_only
def test_an_inactive_agent_has_no_running_harness(setup):
    client, _, project = setup
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    terminal = client.app.state.agent_console._terminals._live("code-reviewer")
    assert client.patch("/api/v1/agents/code-reviewer", json={"is_active": False}).status_code == 200
    assert terminal.ended.is_set()
    assert client.post("/api/v1/consoles/code-reviewer/open", json={}).status_code in (404, 409)


@posix_only
def test_server_stop_and_agent_removal_end_the_harness(setup):
    client, _, project = setup
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    terminal = client.app.state.agent_console._terminals._live("code-reviewer")
    assert client.delete("/api/v1/agents/code-reviewer").status_code == 200
    assert terminal.ended.is_set()
    with pytest.raises(ProcessLookupError):
        os.kill(terminal._process.pid, 0)
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    terminal = client.app.state.agent_console._terminals._live("code-reviewer")
    client.portal.call(client.app.state.agent_console.shutdown)
    assert terminal.ended.is_set()


def test_a_missing_harness_or_folder_is_explained(setup, monkeypatch):
    client, _, project = setup
    create(client, project, harness="pi", permission_mode=None)
    monkeypatch.setattr(InstalledHarnesses, "executable", lambda self, harness: None)
    refused = client.post("/api/v1/consoles/code-reviewer/open", json={})
    assert refused.status_code == 409 and "Pi was not found" in refused.json()["error"]["message"]
    project.rmdir()
    refused = client.post("/api/v1/consoles/code-reviewer/open", json={})
    assert refused.status_code == 409 and "folder" in refused.json()["error"]["message"]


# -- access ----------------------------------------------------------------


@posix_only
@pytest.mark.parametrize("headers", [
    {}, {"origin": "https://evil.example"}, {"origin": "http://127.0.0.1:9999"},
    {"origin": "http://evil.example:8202", "host": "evil.example:8202"},
    ORIGIN | {"x-forwarded-for": "10.0.0.9"},
])
def test_stream_refuses_other_pages_rebound_names_and_proxies(setup, headers):
    client, _, project = setup
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with pytest.raises(WebSocketDisconnect) as refused, stream(client, headers=headers):
        pass
    assert refused.value.code == 4403


def test_another_machine_needs_the_switch_https_and_a_login(setup):
    client, deps, project = setup
    create(client, project)
    account = {"username": "ana", "password": "a-long-password-1"}
    remote = TestClient(client.app, base_url="https://nexus.example", client=("10.0.0.9", 50000))
    ui = {"x-nexus-ui": "1", "origin": "https://nexus.example"}
    created = client.post("/api/v1/operator-auth/account", json=account, headers={"x-nexus-ui": "1"})
    assert created.status_code == 200, created.text
    assert remote.get("/api/v1/consoles").status_code == 401
    login = remote.post("/api/v1/operator-auth/login", json=account, headers=ui)
    assert login.status_code == 200, login.text
    listing = remote.get("/api/v1/consoles").json()["data"]
    assert listing["allowed"] is False
    assert listing["items"][0]["project"] == "shop" and listing["items"][0]["instructions"] is None
    refused = remote.post("/api/v1/consoles/code-reviewer/open", json={}, headers=ui)
    assert refused.status_code == 403, refused.text
    deps.config.console_remote_enabled = True
    assert remote.get("/api/v1/consoles").json()["data"]["allowed"] is True
    plain = TestClient(client.app, base_url="http://nexus.example", client=("10.0.0.9", 50000),
                       cookies=dict(remote.cookies))
    assert plain.post("/api/v1/consoles/code-reviewer/open", json={},
                      headers=ui | {"origin": "http://nexus.example"}).status_code == 403


def test_an_agent_key_cannot_open_a_console(setup):
    client, _, project = setup
    create(client, project)
    key = client.post("/api/v1/agents", json={"agent_id": "worker"}).json()["data"]["api_key"]
    for method, path in (("GET", ""), ("POST", "/code-reviewer/open"), ("POST", "/code-reviewer/end")):
        answer = client.request(method, "/api/v1/consoles" + path, headers={"authorization": f"Bearer {key}"},
                                json={} if method == "POST" else None)
        assert answer.status_code == 403, (method, path, answer.text)


# -- limits ----------------------------------------------------------------


def test_a_slow_window_is_released_instead_of_holding_memory():
    viewer = Viewer(Terminal("s"))
    viewer.offer(b"x" * VIEWER_BYTES)
    viewer.offer(b"y")
    viewer.offer(b"z")
    assert viewer.lagged and viewer.pending == VIEWER_BYTES and viewer.queue.qsize() == 2


def test_the_harness_does_not_inherit_a_parent_session():
    result = terminal_environment({"PATH": "/usr/bin:relative", "CLAUDE_CODE_SESSION_ID": "x", "CLAUDECODE": "1",
                                   "CLAUDE_CODE_USE_BEDROCK": "1", "OKTO_NEXUS_HOME": "/x", "HOME": "/me"})
    assert result["CLAUDE_CODE_USE_BEDROCK"] == "1" and result["HOME"] == "/me"
    assert not {"CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "OKTO_NEXUS_HOME"} & set(result)
    assert result["PATH"].startswith("/usr/bin" + os.pathsep) and "relative" not in result["PATH"]
