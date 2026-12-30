"""A person continues a session that they started in their own terminal."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid

import pytest
from console_harness import harness_arguments
from nexus_connector_core.console import sessions as stored
from nexus_connector_core.console.sessions import StoredSessions
from test_agent_console import (  # noqa: F401
    create,
    item,
    posix_only,
    read_until,
    say,
    setup,
    stream,
)

from okto_nexus.domain.agent_console import ConsoleProfile


def write(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    return path


def asked(text, folder, **more):
    return {"type": "user", "cwd": str(folder), "entrypoint": "cli", "message": {"role": "user", "content": text}} | more


def asked_in_terminal(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def answered(model="claude-opus-5-6", **more):
    return {"type": "assistant", "message": {"role": "assistant", "model": model, "content": []}} | more


def claude(root, folder, *rows, session=None, kept_in="demo"):
    session = session or str(uuid.uuid4())
    write(root / "projects" / kept_in / f"{session}.jsonl", *rows)
    return session


def listed(client, harness="claude_code"):
    answer = client.get(f"/api/v1/consoles/harnesses/{harness}/sessions")
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]["sessions"]


def ask(client, text, agent="code-reviewer"):
    message = client.post(f"/api/v1/consoles/{agent}/ask", json={"text": text}).json()["data"]["message_id"]
    until = time.monotonic() + 8
    while time.monotonic() < until:
        answer = client.get(f"/api/v1/consoles/{agent}/answers/{message}").json()["data"]
        if answer["state"] in ("answered", "failed"):
            return answer["answer"]
        time.sleep(0.05)
    raise AssertionError(answer)


def ready(ws):
    seen = read_until(ws, "SIZE")
    return json.loads(re.search(r"READY (\{.*?\})\r?\n", seen).group(1))["args"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("PI_CODING_AGENT_DIR", str(tmp_path / "pi"))
    monkeypatch.delenv("PI_CODING_AGENT_SESSION_DIR", raising=False)
    (tmp_path / "shop").mkdir()
    return tmp_path


def test_a_session_brings_its_title_its_folder_and_its_settings(home):
    shop, inner = home / "shop", home / "shop" / "inner"
    inner.mkdir()
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(shop))
    session = claude(home / "claude", shop, {"type": "permission-mode", "permissionMode": "default"},
        asked("first", inner), asked("<command-name>/clear</command-name>", shop), {"type": "ai-title", "aiTitle": "A guess"},
        answered("<synthetic>"), answered(requestedModel="claude-sonnet-5-6", effort="high"),
        asked("a subagent", "/elsewhere", isSidechain=True), {"type": "custom-title", "customTitle": "Checkout"},
        asked([{"type": "tool_result", "content": "x"}], shop), asked("Fix the\n basket", shop), kept_in=slug)
    [(found, used)], more = StoredSessions().recent("claude_code")
    assert (found.session_id, found.folder, found.name, found.request) == (session, str(shop), "Checkout", "Fix the")
    assert (found.model, found.thinking, found.permission_mode) == ("claude-sonnet-5-6", "high", "manual")
    assert abs(used - time.time()) < 60 and more is False


def test_pi_sessions_are_read_too_and_a_changed_file_is_read_again(home):
    reader, session = StoredSessions(), str(uuid.uuid4())
    rows = [{"type": "session", "id": session, "cwd": str(home / "shop")},
            {"type": "model_change", "provider": "local", "modelId": "small"}, {"type": "thinking_level_change", "thinkingLevel": "low"},
            {"type": "message", "message": {"role": "user", "content": [{"type": "text", "text": "Sort the shelves"}]}},
            {"type": "message", "message": {"role": "assistant", "provider": "local", "model": "large", "thinkingLevel": "high"}}]
    path = write(home / "pi" / "sessions" / "--shop--" / f"2026-01-02T03-04-05-678Z_{session}.jsonl", *rows)
    found = reader.recent("pi")[0][0][0]
    assert (found.session_id, found.name, found.request) == (session, None, "Sort the shelves")
    assert (found.model, found.thinking, found.permission_mode) == ("local/large", "high", None)
    write(path, *rows, {"type": "session_info", "name": "Shelves"})
    assert reader.recent("pi")[0][0][0].name == "Shelves" == reader.find("pi", session).name
    assert reader.open_now("pi") is None


def test_only_sessions_that_a_person_can_continue_are_listed(home, monkeypatch):
    root, shop = home / "claude", home / "shop"
    claude(root, shop, {"type": "mode", "mode": "normal"})  # Nobody wrote in it.
    claude(root, shop, asked("by a program", shop, entrypoint="sdk-cli"))
    claude(root, shop, asked("gone", home / "gone"))
    claude(root, shop, asked("inner", shop, isSidechain=True), session="agent-0123456789")
    broken = claude(root, shop, asked("half written", shop))
    with (root / "projects" / "demo" / f"{broken}.jsonl").open("a") as stream:
        stream.write('{"type": "custom-title", "customTi')
    assert [found.request for found, _ in StoredSessions().recent("claude_code")[0]] == ["half written"]
    old = claude(root, shop, asked("older", shop))
    os.utime(root / "projects" / "demo" / f"{old}.jsonl", (1, 1))
    monkeypatch.setattr(stored, "MAX_SESSIONS", 1)
    found, more = StoredSessions().recent("claude_code")
    assert [session.request for session, _ in found] == ["half written"] and more is True


def test_only_the_ends_of_a_large_file_are_read(home, monkeypatch):
    shop, noise = home / "shop", {"type": "noise", "text": "x" * 50_000}
    claude(home / "claude", shop, asked("the start", shop), *[noise] * 10, asked("the middle", shop), *[noise] * 10,
           answered(effort="low"), {"type": "last-prompt", "lastPrompt": "the end"})
    seen, load = [], json.loads
    monkeypatch.setattr(stored.json, "loads", lambda text: seen.append(len(text)) or load(text))
    found = StoredSessions().recent("claude_code")[0][0][0]
    assert (found.request, found.folder, found.thinking) == ("the end", str(shop), "low")
    assert sum(seen) <= stored._HEAD + stored._TAIL


@posix_only
def test_a_session_is_open_only_while_its_own_process_runs(home):
    reader, mine, reused, ended = StoredSessions(), *(str(uuid.uuid4()) for _ in range(3))
    started = reader._started([os.getpid()])[os.getpid()]
    entries = home / "claude" / "sessions"
    write(entries / "1.json", {"pid": os.getpid(), "sessionId": mine, "procStart": started})
    assert reader.open_now("claude_code") == {mine}
    write(entries / "2.json", {"pid": os.getppid(), "sessionId": reused, "procStart": "Thu Jan 1 00:00:01 2026"})
    write(entries / "3.json", {"pid": 2 ** 22 + 1, "sessionId": ended, "procStart": started})
    write(entries / "4.json", {"no": "pid"})
    child = subprocess.Popen([sys.executable, "-c", ""], stdout=subprocess.PIPE)
    child.stdout.read()  # It ended, and nobody collected it.
    write(entries / "5.json", {"pid": child.pid, "sessionId": ended, "procStart": "Thu Jan 1 00:00:01 2026"})
    until = time.monotonic() + 5
    while reader._started([child.pid]) != {child.pid: ""} and time.monotonic() < until:
        time.sleep(0.05)
    assert reader._started([child.pid]) == {child.pid: ""} and reader.open_now("claude_code") == {mine}
    child.wait()


def test_the_harness_receives_the_session_or_a_copy_of_it():
    for harness, copy in (("claude_code", ("--resume", "old", "--fork-session", "--session-id", "new")),
                          ("pi", ("--fork", "old", "--session-id", "new"))):
        profile = ConsoleProfile(agent_id="a", workspace_id="w", harness=harness)
        assert harness_arguments(profile, "new", copied_from="old")[:len(copy)] == copy


@posix_only
def test_an_agent_continues_the_session_itself(setup):  # noqa: F811
    client, _deps, project = setup
    root = project.parent / "claude"
    session = claude(root, project, asked("Fix the basket", project), answered(effort="high"))
    [row] = listed(client)
    assert (row["id"], row["request"], row["folder"], row["open"]) == (session, "Fix the basket", str(project), False)
    # The folder comes from the session, not from the request.
    made = create(client, project.parent, session={"id": session})
    assert made.status_code == 200, made.text
    agent = item(client)
    assert agent["project"] == str(project) and [c["id"] for c in agent["conversations"]] == [session]
    assert listed(client) == []
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        assert ready(ws)[:2] == ["--resume", session]
        say(ws, "go on")
        read_until(ws, "SAID go on")
    again = create(client, project, name="Second", session={"id": session})
    assert again.status_code == 409 and "Another agent" in again.text
    assert create(client, project, name="Third", session={"id": str(uuid.uuid4())}).status_code == 404
    assert {row["agent_id"] for row in client.get("/api/v1/consoles").json()["data"]["items"]} == {"code-reviewer"}


@posix_only
def test_an_open_session_continues_only_in_a_copy(setup, monkeypatch):  # noqa: F811
    client, _deps, project = setup
    root = project.parent / "claude"
    session = claude(root, project, asked("Fix the basket", project))
    before = (root / "projects" / "demo" / f"{session}.jsonl").read_text()
    write(root / "sessions" / "1.json", {"pid": os.getpid(), "sessionId": session})
    assert listed(client)[0]["open"] is True
    refused = create(client, project, session={"id": session})
    assert refused.status_code == 409 and "copy" in refused.text
    assert create(client, project, session={"id": session, "copy": True}).status_code == 200
    [copy] = item(client)["conversations"]
    assert copy["id"] != session and [row["id"] for row in listed(client)] == [session]
    for _ in range(2):  # Without a message the harness wrote no copy, so it makes it again.
        client.post("/api/v1/consoles/code-reviewer/open", json={})
        with stream(client) as ws:
            assert ready(ws)[:5] == ["--resume", session, "--fork-session", "--session-id", copy["id"]]
        client.post("/api/v1/consoles/code-reviewer/end")
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        say(ws, "in the copy")
        read_until(ws, "SAID in the copy")
    client.post("/api/v1/consoles/code-reviewer/end")
    copied = (root / "projects" / "demo" / f"{copy['id']}.jsonl").read_text()
    assert copied == before + json.dumps(asked_in_terminal("in the copy")) + "\n" and (root / "projects" / "demo" / f"{session}.jsonl").read_text() == before
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        assert ready(ws)[:2] == ["--resume", copy["id"]]
    client.post("/api/v1/consoles/code-reviewer/end")
    client.post("/api/v1/consoles/code-reviewer/open", json={"conversation": "new"})
    with stream(client) as ws:
        assert ready(ws)[0] == "--session-id"


@posix_only
def test_a_copy_that_has_only_a_mark_of_the_harness_is_made_again(setup):  # noqa: F811
    """Claude Code can write a file for the copy before its first message. It then
    refuses to resume that file, and also to use its identity again."""
    client, _deps, project = setup
    root = project.parent / "claude"
    session = claude(root, project, {"type": "history-suppression", "cause": "migration"}, asked("Fix the basket", project))
    create(client, project, session={"id": session, "copy": True}, answers_messages=True)
    first = item(client)["conversations"][0]["id"]
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        assert ready(ws)[:5] == ["--resume", session, "--fork-session", "--session-id", first]
    client.post("/api/v1/consoles/code-reviewer/end")
    assert (root / "projects" / "demo" / f"{first}.jsonl").exists()
    # A message with the terminal closed, and then the terminal again.
    assert ask(client, "Is it done?") == "Answer 2 to: Is it done?"  # It has the history of the original.
    [copy] = item(client)["conversations"]
    assert copy["id"] not in (first, session)
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        assert ready(ws)[:2] == ["--resume", copy["id"]]


@posix_only
def test_a_new_conversation_does_not_use_up_a_copy_that_waits(setup):  # noqa: F811
    client, _deps, project = setup
    session = claude(project.parent / "claude", project, asked("Fix the basket", project))
    create(client, project, session={"id": session, "copy": True})
    client.post("/api/v1/consoles/code-reviewer/open", json={"conversation": "new"})
    with stream(client) as ws:
        assert ready(ws)[0] == "--session-id"
    assert len(item(client)["conversations"]) == 1  # The copy stays in the list.


def test_the_sessions_of_this_machine_stay_on_it(setup):  # noqa: F811
    client, _deps, project = setup
    claude(project.parent / "claude", project, asked("private words", project))
    answer = client.get("/api/v1/consoles/harnesses/claude_code/sessions", headers={"x-forwarded-for": "10.0.0.9"})
    assert answer.status_code in (401, 403) and "private words" not in answer.text
    assert client.get("/api/v1/consoles/harnesses/other/sessions").status_code == 422
