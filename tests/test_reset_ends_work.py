"""A database reset ends the terminals and the answers that run, and nothing of them comes back."""
import os
import time

import pytest

pytest.importorskip("fastapi")
from test_agent_console import create, posix_only, read_until, say, setup, stream  # noqa: E402, F401

UI = {"x-nexus-ui": "1"}


def reset(client, keep):
    client.post(f"/api/v1/admin/reset?keep_agents={'true' if keep else 'false'}", headers=UI)
    deadline = time.monotonic() + 40
    while (state := client.get("/api/v1/admin/reset")).json()["data"].get("pending"):
        assert time.monotonic() < deadline, state.text
        time.sleep(0.1)


def ask(client, text):
    return client.post("/api/v1/consoles/code-reviewer/ask", json={"text": text}).json()["data"]["message_id"]


def answer(client, message, *states):
    deadline = time.monotonic() + 15
    while (found := client.get(f"/api/v1/consoles/code-reviewer/answers/{message}").json()["data"])["state"] not in states:
        assert time.monotonic() < deadline, found
        time.sleep(0.05)
    return found


@posix_only
@pytest.mark.parametrize("keep", [True, False])
def test_a_reset_ends_the_answer_that_runs_and_the_next_question_gets_its_own(setup, keep):  # noqa: F811
    client, _, project = setup
    create(client, project)
    answer(client, ask(client, "take long"), "running")
    reset(client, keep)
    if not keep:
        create(client, project)
    found = answer(client, ask(client, "Is the build green?"), "answered", "failed")
    assert found["state"] == "answered" and "Is the build green?" in found["answer"], found


@posix_only
@pytest.mark.parametrize("erase", ["reset", "delete"])
def test_a_new_agent_with_an_old_name_has_no_past(setup, erase):  # noqa: F811
    client, _, project = setup
    create(client, project)
    first = client.post("/api/v1/consoles/code-reviewer/open", json={}).json()["data"]["conversation"]
    with stream(client) as ws:
        say(ws, "remember the old work")
        read_until(ws, "SAID remember the old work")
    host = client.app.state.console_machines.get(None)
    terminal = host.terminals._live("code-reviewer")
    if erase == "reset":
        reset(client, False)
    else:
        assert client.delete("/api/v1/agents/code-reviewer").status_code == 200
    assert terminal.ended.is_set()
    with pytest.raises(ProcessLookupError):
        os.kill(terminal._process.pid, 0)
    create(client, project)
    second = client.post("/api/v1/consoles/code-reviewer/open", json={}).json()["data"]["conversation"]
    with stream(client) as ws:
        started = read_until(ws, "READY {")
    assert second != first and first not in started and "old work" not in started
