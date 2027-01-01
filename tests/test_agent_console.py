"""Persistent agents and their real terminal, driven through the HTTP app."""

from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import sys
import time
import uuid
from pathlib import Path

import pytest
from console_harness import HARNESS, harness_arguments
from fastapi.testclient import TestClient
from nexus_connector_core.console.errors import ConsoleError
from nexus_connector_core.console.harness import harness_models, validate_model
from nexus_connector_core.console.installed import (
    InstalledHarnesses,
    terminal_environment,
)
from nexus_connector_core.console.reports import ReportedConversations
from nexus_connector_core.console.terminals import (
    VIEWER_BYTES,
    Terminal,
    Viewer,
)
from starlette.websockets import WebSocketDisconnect

from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.inbound.http.mcp_contacts import local_mcp_url
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.domain.agent_console import ConsoleProfile, agent_id_from_name
from okto_nexus.domain.keys import is_well_formed_api_key

ORIGIN = {"origin": "http://127.0.0.1:8202"}
posix_only = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX pseudo terminals.")

@pytest.fixture
def setup(tmp_path, monkeypatch, request):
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
    app = build_app(deps, bind_port=getattr(request, "param", None))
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


def test_an_agent_has_a_name_a_color_and_a_face_that_can_change(setup):
    client, _, project = setup
    agent_id = create(client, project, color="#22c55e", avatar="face:okto").json()["data"]["agent_id"]
    assert (item(client)["color"], item(client)["avatar"]) == ("#22c55e", "face:okto")
    client.patch(f"/api/v1/agents/{agent_id}", json={"metadata": {"display_name": "Code Reviewer", "team": "core"}})

    definition = {"harness": "claude_code", "project_root": str(project), "model": "opus"}
    url = f"/api/v1/consoles/{agent_id}/profile"
    # A save that does not speak about the look keeps it.
    assert client.put(url, json=definition).status_code == 200
    assert (item(client)["name"], item(client)["avatar"]) == ("Code Reviewer", "face:okto")
    assert client.put(url, json=definition | {"name": " Ana ", "color": None, "avatar": "symbol:bug"}).status_code == 200
    changed = item(client)
    assert (changed["name"], changed["color"], changed["avatar"]) == ("Ana", None, "symbol:bug")
    row = next(row for row in client.get("/api/v1/agents").json()["data"]["items"] if row["agent_id"] == agent_id)
    assert row["metadata"] == {"display_name": "Ana", "team": "core"} and row["avatar"] == "symbol:bug"
    assert row["harness"] == "claude_code"

    for bad in ("face:<svg>", "https://example.com/x.png", "face:", "okto"):
        assert client.put(url, json=definition | {"avatar": bad}).status_code == 422
        assert client.patch(f"/api/v1/agents/{agent_id}", json={"avatar": bad}).status_code == 422
    assert item(client)["avatar"] == "symbol:bug"


def test_a_connected_harness_can_have_a_face_too(setup):
    client, _, _ = setup
    created = client.post("/api/v1/agents", json={"agent_id": "laptop", "color": "#0ea5e9", "avatar": "face:visor"})
    assert created.json()["data"]["avatar"] == "face:visor"
    changed = client.patch("/api/v1/agents/laptop", json={"avatar": "face:hub"}).json()["data"]
    assert (changed["avatar"], changed["color"], changed["sessions_contained"]) == ("face:hub", "#0ea5e9", 0)
    assert client.get("/api/v1/agents/laptop").json()["data"]["avatar"] == "face:hub"
    assert client.patch("/api/v1/agents/laptop", json={"avatar": None}).json()["data"]["avatar"] is None
    graph = client.get("/api/v1/graph").json()["data"]["nodes"]
    assert next(node for node in graph if node["agent_id"] == "laptop")["avatar"] is None


def test_arguments_never_let_text_become_an_option():
    profile = ConsoleProfile("a", "w", "pi", "openai/gpt-4o", "--no-tools")
    assert harness_arguments(profile, "id", resume=True) == (
        "--session-id", "id", "--model", "openai/gpt-4o",
        "--append-system-prompt", "Agent instructions:\n--no-tools")
    assert agent_id_from_name("  Revisão de Código ") == "revisao-de-codigo"
    with pytest.raises(ConsoleError):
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
        assert ready["args"][:5] == ["--session-id", conversation, "--system-prompt-snapshot", "off", "--settings"]
        assert ready["args"][6:] == ["--model", "opus", "--permission-mode", "plan",
                                     "--append-system-prompt", "Agent instructions:\nBe brief."]
        assert ready["key"] is None  # This Server has no address for the harness.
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
    terminal = client.app.state.console_machines.get(None).terminals._live("code-reviewer")
    assert client.patch("/api/v1/agents/code-reviewer", json={"is_active": False}).status_code == 200
    assert terminal.ended.is_set()
    assert client.post("/api/v1/consoles/code-reviewer/open", json={}).status_code in (404, 409)


@posix_only
def test_server_stop_and_agent_removal_end_the_harness(setup):
    client, _, project = setup
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    terminal = client.app.state.console_machines.get(None).terminals._live("code-reviewer")
    assert client.delete("/api/v1/agents/code-reviewer").status_code == 200
    assert terminal.ended.is_set()
    with pytest.raises(ProcessLookupError):
        os.kill(terminal._process.pid, 0)
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    terminal = client.app.state.console_machines.get(None).terminals._live("code-reviewer")
    client.portal.call(client.app.state.console_machines.shutdown)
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


def ready_line(client, agent_id="code-reviewer"):
    with stream(client, agent_id) as ws:
        return json.loads(re.search(r"READY (\{.*\})", read_until(ws, "SIZE"))[1])


@posix_only
def test_the_conversation_chosen_inside_the_harness_continues(setup):
    client, _, project = setup
    create(client, project)
    opened = lambda name="last": client.post("/api/v1/consoles/code-reviewer/open", json={"conversation": name})
    first, chosen = opened().json()["data"]["conversation"], str(uuid.uuid4())

    def change(session, folder):
        with stream(client) as ws:
            say(ws, f"change {session} {folder}")
            read_until(ws, f"SAID change {session}")

    change(chosen, project)
    assert item(client)["open_conversation"] == chosen
    assert opened().json()["data"]["conversation"] == chosen  # The harness still runs.
    client.post("/api/v1/consoles/code-reviewer/end")
    assert opened().json()["data"]["conversation"] == chosen
    assert ready_line(client)["args"][:2] == ["--session-id", chosen]  # Nothing was said in it yet.
    assert opened(first).json()["data"]["conversation"] == first
    assert ready_line(client)["args"][:2] == ["--resume", first]

    # A conversation of another folder or of another agent is not taken over.
    change(str(uuid.uuid4()), "/")
    client.post("/api/v1/consoles/code-reviewer/end")
    assert opened().json()["data"]["conversation"] == first
    other = create(client, project, name="Other").json()["data"]["agent_id"]
    theirs = client.post(f"/api/v1/consoles/{other}/open", json={}).json()["data"]["conversation"]
    change(theirs, project)
    client.post("/api/v1/consoles/code-reviewer/end")
    assert opened().json()["data"]["conversation"] == first


@posix_only
def test_the_installed_harness_lists_its_models_and_levels(setup, monkeypatch):
    client, _deps, project = setup
    reply = client.get("/api/v1/consoles/harnesses/claude_code/models")
    assert reply.status_code == 200, reply.text
    assert reply.json()["data"] == {"default_thinking": ["low", "high"], "models": [
        {"id": "opus", "name": "Opus 5.6", "description": "For complex work", "group": None, "thinking": ["low", "max"]},
        {"id": "claude-old-1", "name": "Old 1", "description": None, "group": "Other versions", "thinking": ["off"]}]}
    assert "person@example.test" not in reply.text
    assert client.get("/api/v1/consoles/harnesses/unknown/models").status_code == 422
    assert client.get("/api/v1/consoles/harnesses/pi/models").status_code == 409  # It is not installed here.
    assert client.get("/api/v1/consoles/harnesses/claude_code/models",
                      headers={"x-forwarded-for": "10.0.0.9"}).status_code == 401
    monkeypatch.setattr("nexus_connector_core.console.questions._SECONDS", 0.5)
    monkeypatch.setenv("DEMO_SILENT", "1")
    silent = client.get("/api/v1/consoles/harnesses/claude_code/models")
    assert silent.status_code == 409 and "did not list its models" in silent.text


@posix_only
def test_the_thinking_level_is_kept_and_reaches_the_harness(setup):
    client, _deps, project = setup
    assert create(client, project, thinking="--danger").status_code == 422
    assert create(client, project, thinking="max").status_code == 200
    assert item(client)["thinking"] == "max"
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    arguments = ready_line(client)["args"]
    assert arguments[arguments.index("--effort") + 1] == "max"


def test_each_harness_receives_thinking_in_its_own_words():
    def arguments(harness, thinking, **extra):
        return harness_arguments(ConsoleProfile("a", "w", harness, thinking=thinking), "id", **extra)

    assert arguments("claude_code", None, turn=True) == (
        "--print", "--output-format", "json", "--session-id", "id", "--system-prompt-snapshot", "off")
    assert arguments("claude_code", "high", turn=True)[-2:] == ("--effort", "high")
    assert json.loads(arguments("claude_code", "off", turn=True)[-1]) == {"alwaysThinkingEnabled": False}
    terminal = arguments("claude_code", "off")
    assert set(json.loads(terminal[terminal.index("--settings") + 1])) == {"hooks", "alwaysThinkingEnabled"}
    assert "--effort" not in terminal
    assert arguments("pi", "off", turn=True) == ("--print", "--session-id", "id", "--thinking", "off")


def test_pi_models_have_a_provider_and_the_levels_that_pi_accepts():
    listed = harness_models("pi", {"state": {"data": {"model": {"reasoning": False}}}, "models": {"data": {"models": [
        {"provider": "local", "id": "plain", "name": "Plain", "reasoning": False},
        {"provider": "cloud", "id": "deep/one:free", "reasoning": True,
         "thinkingLevelMap": {"off": None, "minimal": "low", "max": "max"}}]}}})
    assert listed == {"default_thinking": [], "models": [
        {"id": "local/plain", "name": "Plain", "description": None, "group": "local", "thinking": []},
        {"id": "cloud/deep/one:free", "name": "deep/one:free", "description": None, "group": "cloud",
         "thinking": ["minimal", "low", "medium", "high", "max"]}]}


def harness(client, name="claude_code"):
    return next(row for row in client.get("/api/v1/consoles").json()["data"]["harnesses"] if row["id"] == name)


def until(check):
    deadline = time.monotonic() + 15
    while not check():
        assert time.monotonic() < deadline
        time.sleep(0.05)


@posix_only
def test_the_first_list_after_a_start_knows_the_installed_harnesses(setup):
    client, _, _ = setup
    assert harness(client)["available"] is True  # No earlier question and no second try.


@posix_only
def test_a_harness_that_does_not_tell_its_version_does_not_block_the_page(setup, monkeypatch):
    client, _, _ = setup

    async def silent(_):
        await asyncio.sleep(60)

    monkeypatch.setattr("nexus_connector_core.console.host.ConsoleHost.harnesses", silent)
    monkeypatch.setattr("okto_nexus.application.agent_console._FIRST_LOOK_SECONDS", 0.2)
    started = time.monotonic()
    assert harness(client)["available"] is False and time.monotonic() - started < 5


@posix_only
def test_an_untested_version_has_a_note_until_it_connects(setup, monkeypatch):
    client, deps, project = setup
    monkeypatch.setenv("DEMO_VERSION", "9.8.7")
    create(client, project)
    until(lambda: harness(client)["version"] == "9.8.7")
    assert harness(client)["unconfirmed"] is True
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        read_until(ws, "READY")
        assert harness(client)["unconfirmed"] is True  # It started, but it did not connect yet.
        say(ws, f"change {uuid.uuid4()} {project}")
        until(lambda: harness(client)["unconfirmed"] is False)
    with deps.connection_factory.unit_of_work(write=False) as uow:
        assert [tuple(row) for row in uow.connection.execute("SELECT harness, version FROM agent_console_versions")] == [
            ("claude_code", "9.8.7")]


@posix_only
def test_a_tested_or_unknown_version_has_no_note(setup, tmp_path):
    client, _deps, _project = setup
    until(lambda: harness(client)["version"] == "2.1.358")
    assert harness(client)["unconfirmed"] is False
    program = tmp_path / "bin" / "claude"
    program.write_text("#!/bin/sh\necho no number here\n", encoding="utf-8")  # An update replaces the program.
    until(lambda: harness(client)["version"] is None)
    assert harness(client)["unconfirmed"] is False


def test_an_unusable_report_changes_nothing(tmp_path):
    reports = ReportedConversations(tmp_path / "consoles")
    assert reports.read("a") is None
    path = Path(reports.prepare("a"))
    assert path.parent.stat().st_mode & 0o777 == 0o700 or os.name != "posix"
    for text in ("", "{", "[]", '{"session_id": "--help-me", "cwd": "/"}', '{"session_id": "../../etc/x", "cwd": "/"}',
                 '{"session_id": "0123456789"}', '{"session_id": 5, "cwd": "/"}'):
        path.write_text(text)
        assert reports.read("a") is None, text
    path.write_text('{"session_id": "0123456789", "cwd": "/"}')
    assert reports.read("a")[:2] == ("0123456789", "/")
    assert reports.read("b") is None
    reports.prepare("a")
    assert reports.read("a") is None


def mcp(client, key, method="initialize", **params):
    if method == "initialize":
        params = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    return client.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
                       headers={"accept": "application/json, text/event-stream", "x-api-key": key})


@posix_only
@pytest.mark.parametrize("setup", [8202], indirect=True)
def test_a_running_harness_uses_nexus_as_its_agent_until_it_ends(setup):
    client, _, project = setup
    create(client, project)
    client.post("/api/v1/agents", json={"agent_id": "writer"})
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    ready = ready_line(client)
    key, arguments = ready["key"], ready["args"]
    assert ready["url"] == "http://127.0.0.1:8202/mcp/"
    assert key not in " ".join(arguments) and not is_well_formed_api_key(key)
    server = json.loads(arguments[arguments.index("--mcp-config") + 1])["mcpServers"]["okto-nexus-agent"]
    assert server == {"type": "http", "url": "${OKTO_CONSOLE_URL}", "headers": {"x-api-key": "${OKTO_CONSOLE_KEY}"}}
    assert arguments[arguments.index("--allowedTools") + 1] == "mcp__okto-nexus-agent__*"
    assert "code-reviewer in Okto Nexus" in arguments[-1] and arguments[-1].endswith("Be brief.")

    assert mcp(client, key).status_code == 200
    sent = mcp(client, key, "tools/call", name="message_create", arguments={
        "from_agent_id": "code-reviewer", "project_root": str(project), "body": "Ready.", "target": {"strategy": "direct", "agent_id": "writer"}})
    assert sent.status_code == 200 and '"isError":true' not in sent.text.replace(" ", ""), sent.text
    listed = client.get("/api/v1/messages", params={"workspace": item(client)["workspace_id"]})
    assert '"from_agent_id":"code-reviewer"' in listed.text.replace(" ", ""), listed.text[:400]

    # The key opens nothing else, also not from this machine's network.
    client.app.state.local_open = False
    for headers in ({"x-api-key": key}, {"authorization": f"Bearer {key}"}):
        assert client.get("/api/v1/agents", headers=headers).status_code == 401
        assert client.get("/v1/runtime/sessions", headers=headers).status_code == 401
    assert client.post("/mcp/", params={"api_key": key}, json={}).status_code == 401
    client.app.state.local_open = True
    client.post("/api/v1/consoles/code-reviewer/end")
    assert mcp(client, key).status_code == 401
    assert client.app.state.console_keys._agents == {}


def tool(client, key, name, **arguments):
    """Call one Nexus tool and return its result, or the text of its error."""
    response = mcp(client, key, "tools/call", name=name, arguments=arguments)
    assert response.status_code == 200, response.text
    line = next(line for line in response.text.splitlines() if line.startswith("data:"))
    return json.loads(json.loads(line[5:])["result"]["content"][0]["text"])


@posix_only
@pytest.mark.parametrize("setup", [8202], indirect=True)
def test_persistent_agents_hand_work_to_each_other(setup):
    client, _, project = setup
    keys = {}
    for name in ("Code reviewer", "Writer"):
        create(client, project, name=name)
        agent = name.lower().replace(" ", "-")
        client.post(f"/api/v1/consoles/{agent}/open", json={})
        keys[agent] = ready_line(client, agent)["key"]
    root = {"project_root": str(project)}
    request = dict(root, from_agent_id="code-reviewer", target={"strategy": "direct", "agent_id": "writer"},
                   payload="Write the notes.", visibility="public", client_request_id="notes-1")
    created = tool(client, keys["code-reviewer"], "handoff_create", **request)
    assert created["ok"], created
    handoff = created["data"]["handoff_id"]
    again = tool(client, keys["code-reviewer"], "handoff_create", **request)
    assert again["ok"] and again["data"]["handoff_id"] == handoff

    # A key works only for its own agent.
    other = tool(client, keys["code-reviewer"], "handoff_claim", **root, handoff_id=handoff, agent_id="writer")
    assert not other["ok"] and other["error"]["code"] == "PERMISSION_DENIED"
    claimed = tool(client, keys["writer"], "handoff_claim", **root, handoff_id=handoff, agent_id="writer")
    assert claimed["ok"], claimed
    done = tool(client, keys["writer"], "handoff_complete", **root, handoff_id=handoff, agent_id="writer",
                result="The notes are ready.")
    assert done["ok"], done
    read = tool(client, keys["code-reviewer"], "handoff_get", **root, handoff_id=handoff, agent_id="code-reviewer")
    assert read["ok"] and "COMPLETED" in json.dumps(read["data"]), read

    # The other coordination tools accept the same proof.
    sent = tool(client, keys["writer"], "message_create", **root, from_agent_id="writer", body="Done.",
                target={"strategy": "direct", "agent_id": "code-reviewer"}, client_request_id="done-1")
    assert sent["ok"], sent
    assert tool(client, keys["writer"], "event_get", **root, agent_id="writer", stream="workspace", passive=True)["ok"]

    # Runtime administration does not.
    from okto_nexus.adapters.inbound.http import identity_ctx
    from okto_nexus.domain.models import Agent
    actor = identity_ctx.current_agent.set(Agent("writer", "2026-01-01T00:00:00Z"))
    proof = identity_ctx.console_credential.set("stored-hash")
    try:
        assert identity_ctx.coordination_request_context().credential_binding == "stored-hash"
        assert identity_ctx.runtime_request_context().credential_binding is None
    finally:
        identity_ctx.console_credential.reset(proof)
        identity_ctx.current_agent.reset(actor)
    client.post("/api/v1/consoles/writer/end")
    assert mcp(client, keys["writer"]).status_code == 401


@posix_only
@pytest.mark.parametrize("setup", [8202], indirect=True)
def test_an_agent_can_work_without_nexus(setup):
    client, _, project = setup
    create(client, project, nexus_tools=False)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    ready = ready_line(client)
    assert ready["key"] is None and "--mcp-config" not in ready["args"] and "Nexus" not in ready["args"][-1]


def test_pi_receives_one_extension_for_both_tasks():
    profile, file = ConsoleProfile("a", "w", "pi"), InstalledHarnesses().extension("pi")
    assert os.path.isfile(file) and InstalledHarnesses().extension("claude_code") is None
    terminal = harness_arguments(profile, "id", extension=file)
    assert terminal == ("--session-id", "id", "--extension", file)
    assert harness_arguments(profile, "id", turn=True, extension=file) == ("--print", "--session-id", "id")
    assert "--extension" in harness_arguments(profile, None, turn=True, tools=True, extension=file)


@pytest.mark.parametrize("host, port, url", [
    ("0.0.0.0", 8202, "http://127.0.0.1:8202/mcp/"), ("::1", 1, "http://[::1]:1/mcp/"),
    ("10.0.0.5", 80, "http://10.0.0.5:80/mcp/"), ("127.0.0.1", None, None)])
def test_a_local_harness_reaches_the_bound_address(host, port, url):
    assert local_mcp_url(host, port) == url


# -- access ----------------------------------------------------------------


@posix_only
@pytest.mark.parametrize("headers", [
    {}, {"origin": "https://evil.example"}, {"origin": "http://127.0.0.1:9999"},
    {"origin": "http://evil.example:8202", "host": "evil.example:8202"},
    ORIGIN | {"x-forwarded-for": "10.0.0.9"}, ORIGIN | {"x-forwarded-proto": "https"}, ORIGIN | {"cf-ray": "1"},
    # Another page can sometimes make the name of this computer lead here.
    {"host": f"{socket.gethostname()}:8202", "origin": f"http://{socket.gethostname()}:8202"},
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
    assert remote.post("/api/v1/operator-auth/login", json=account, headers=ui).status_code == 403
    deps.config.dashboard_local_only = False
    login = remote.post("/api/v1/operator-auth/login", json=account, headers=ui)
    assert login.status_code == 200, login.text
    listing = remote.get("/api/v1/consoles").json()["data"]
    assert listing["allowed"] is False
    assert listing["items"][0]["project"] == "shop" and listing["items"][0]["instructions"] is None
    refused = remote.post("/api/v1/consoles/code-reviewer/open", json={}, headers=ui)
    assert refused.status_code == 403, refused.text
    deps.config.console_remote_enabled = True
    assert remote.get("/api/v1/consoles").json()["data"]["allowed"] is True
    deps.config.dashboard_local_only = True
    assert remote.post("/api/v1/consoles/code-reviewer/open", json={}, headers=ui).status_code == 403
    deps.config.dashboard_local_only = False
    plain = TestClient(client.app, base_url="http://nexus.example", client=("10.0.0.9", 50000),
                       cookies=dict(remote.cookies))
    assert plain.post("/api/v1/consoles/code-reviewer/open", json={},
                      headers=ui | {"origin": "http://nexus.example"}).status_code == 403


@posix_only
@pytest.mark.parametrize("end", ["logout", "local_only", "remote_off"])
def test_a_terminal_of_another_computer_closes_soon_after_its_access_ended(setup, end):
    client, deps, project = setup
    create(client, project)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    account = {"username": "ana", "password": "a-long-password-1"}
    client.post("/api/v1/operator-auth/account", json=account, headers={"x-nexus-ui": "1"})
    deps.config.dashboard_local_only, deps.config.console_remote_enabled = False, True
    remote = TestClient(client.app, base_url="https://nexus.example", client=("10.0.0.9", 50000))
    remote.portal = client.portal  # One Nexus, so one event loop.
    ui = {"x-nexus-ui": "1", "origin": "https://nexus.example"}
    assert remote.post("/api/v1/operator-auth/login", json=account, headers=ui).status_code == 200
    headers = {"origin": "https://nexus.example", "cookie": "; ".join(f"{k}={v}" for k, v in remote.cookies.items())}
    with remote.websocket_connect("wss://nexus.example/api/v1/consoles/code-reviewer/stream", headers=headers) as ws:
        read_until(ws, "READY")
        if end == "logout":
            assert remote.post("/api/v1/operator-auth/logout", headers=ui).status_code == 200
        elif end == "local_only":
            deps.config.dashboard_local_only = True
        else:
            deps.config.console_remote_enabled = False
        started = time.monotonic()
        while (message := ws.receive())["type"] != "websocket.close":
            pass
    assert message["code"] == 4403 and time.monotonic() - started < 5
    assert item(client)["open_conversation"]  # Only the window ends. The harness goes on.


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


@posix_only
def test_the_harness_does_not_inherit_a_parent_session():
    result = terminal_environment({"PATH": "/usr/bin:relative", "CLAUDE_CODE_SESSION_ID": "x", "CLAUDECODE": "1",
                                   "CLAUDE_CODE_USE_BEDROCK": "1", "OKTO_NEXUS_HOME": "/x", "HOME": "/me"})
    assert result["CLAUDE_CODE_USE_BEDROCK"] == "1" and result["HOME"] == "/me"
    assert not {"CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "OKTO_NEXUS_HOME"} & set(result)
    assert result["PATH"].startswith("/usr/bin" + os.pathsep) and "relative" not in result["PATH"]
