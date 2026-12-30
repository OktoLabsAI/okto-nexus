"""Agents on another computer: how it connects, what works there, and what a lost connection changes."""

from __future__ import annotations

import json
import os
import socket
import time

import pytest
from console_computer import Computer
from test_agent_console import ORIGIN, read_until
from test_agent_console_answers import World, item, world  # noqa: F401
from test_agent_console_calls import hand, handoff
from test_message_files import ask, path_in, upload

pytestmark = pytest.mark.skipif(os.name != "posix", reason="A console needs a POSIX terminal.")


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.fixture
def lan(world, tmp_path):  # noqa: F811
    """``world`` with a port for computers, and a way to make one."""
    world.deps.config.machine_port, world.deps.config.machine_host = free_port(), "127.0.0.1"
    computers = []

    def computer(name=None):
        computers.append(Computer(tmp_path / f"computer-{len(computers)}", world.deps.config.machine_port, name))
        return computers[-1]

    world.computer = computer
    (tmp_path / "there").mkdir()
    yield world
    for item_ in computers:
        item_.stop()


def data(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def listed(client):
    return data(client.get("/api/v1/consoles/machines"))


def joined(world, client, name="studio"):  # noqa: F811
    computer = world.computer(name)
    data(client.post("/api/v1/consoles/machines/connect"))
    waiting = computer.start(computer.join())
    [pending] = world.wait(lambda: listed(client)["pending"])
    assert pending["code"] == computer.code
    machine_id = data(client.post(f"/api/v1/consoles/machines/pending/{pending['id']}/allow"))["id"]
    waiting.result(5)
    computer.connect()
    world.wait(lambda: listed(client)["machines"][-1]["online"])
    return computer, machine_id


def remote_agent(world, client, machine_id, name="Builder", **changes):  # noqa: F811
    return world.agent(client, name, machine_id=machine_id, project_root=str(world.root / "there"), **changes)


def test_the_port_opens_only_when_the_person_expects_a_computer(lan):
    with lan.client() as client:
        def is_open():
            with socket.socket() as probe:
                return probe.connect_ex(("127.0.0.1", lan.deps.config.machine_port)) == 0

        time.sleep(0.3)
        assert not is_open()
        data(client.post("/api/v1/consoles/machines/connect"))
        assert is_open() and listed(client)["address"] == f"127.0.0.1:{lan.deps.config.machine_port}"
        computer, machine_id = joined(lan, client)
        [found] = listed(client)["machines"]
        assert (found["name"], found["host_name"], found["platform"], found["online"], found["agents"]) == (
            "studio", "studio.local", "macOS", True, 0)
        assert listed(client)["pending"] == [] and listed(client)["expects_seconds"] == 0
        # The person did not ask for another one.
        with pytest.raises(Exception, match="does not expect"):
            lan.computer("other").run(lan.computer("other").join())
        # The list is empty until the computer told what it has.
        found = lan.wait(lambda: listed(client)["machines"][0]["harnesses"])
        assert next(row for row in found if row["id"] == "claude_code")["available"]


def test_names_do_not_repeat_and_one_is_given_when_the_person_chose_none(lan):
    with lan.client() as client:
        joined(lan, client)
        data(client.post("/api/v1/consoles/machines/connect"))
        same = lan.computer("Studio")
        with pytest.raises(Exception, match="already has the name studio"):
            same.run(same.join())
        unnamed, machine_id = joined(lan, client, None)
        assert unnamed.name and unnamed.name != "studio"
        refused = client.patch(f"/api/v1/consoles/machines/{machine_id}", json={"name": "STUDIO"})
        assert refused.status_code == 409
        data(client.patch(f"/api/v1/consoles/machines/{machine_id}", json={"name": "laptop"}))
        assert sorted(row["name"] for row in listed(client)["machines"]) == ["laptop", "studio"]


def test_a_refused_computer_does_not_enter(lan):
    with lan.client() as client:
        data(client.post("/api/v1/consoles/machines/connect"))
        computer = lan.computer("studio")
        waiting = computer.start(computer.join())
        [pending] = lan.wait(lambda: listed(client)["pending"])
        data(client.post(f"/api/v1/consoles/machines/pending/{pending['id']}/refuse"))
        with pytest.raises(Exception, match="did not allow"):
            waiting.result(5)
        computer.connect()
        lan.wait(lambda: computer.refused == "removed")
        assert listed(client)["machines"] == []


def test_an_agent_works_on_the_other_computer_as_on_this_one(lan):
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        there = lan.root / "there"
        folders = data(client.get("/api/v1/consoles/folders", params={"path": str(lan.root), "machine": machine_id}))
        assert "there" in {row["name"] for row in folders["folders"]}
        assert data(client.get("/api/v1/consoles/harnesses/claude_code/models", params={"machine": machine_id}))["models"]
        assert "sessions" in data(client.get("/api/v1/consoles/harnesses/claude_code/sessions", params={"machine": machine_id}))
        agent = remote_agent(lan, client, machine_id)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        row = item(client, agent)
        assert row["project"] == str(there) and row["machine"] == {"id": machine_id, "name": "studio", "online": True}
        # The same folder on this computer is another project.
        here = lan.agent(client, "Local", project_root=str(there))
        assert item(client, here)["workspace_id"] != row["workspace_id"] and item(client, here)["machine"] is None
        lan.send("asker", agent, "Is it green?")
        lan.wait(lambda: lan.answers("asker"))
        assert lan.answers("asker")[0][0] == "Answer 1 to: Is it green?"
        opened = data(client.post(f"/api/v1/consoles/{agent}/open", json={}))["conversation"]
        assert opened == item(client, agent)["conversations"][0]["id"]
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers=ORIGIN) as ws:
            assert ws.receive_json()["type"] == "start"
            read_until(ws, "SIZE")
            ws.send_text(json.dumps({"type": "input", "data": "hello\n"}))
            read_until(ws, "SAID hello")
        lan.send("asker", agent, "Now, live")
        lan.wait(lambda: lan.turns()[-1] == "answered")
        assert data(client.post(f"/api/v1/consoles/{agent}/end"))["ended"] is True
        assert item(client, agent)["open_conversation"] is None


def test_the_terminal_continues_after_a_lost_connection(lan):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        data(client.post(f"/api/v1/consoles/{agent}/open", json={}))
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers=ORIGIN) as ws:
            read_until(ws, "SIZE")
            ws.send_text(json.dumps({"type": "input", "data": "slowly\n"}))
            computer.cut()
            read_until(ws, '"waiting"')
            assert item(client, agent)["machine"]["online"] is False
            time.sleep(0.5)
            computer.back()
            seen = read_until(ws, "SAID slowly")
            assert '"resumed"' in seen and "READY" not in seen  # Nothing came twice.


def test_an_answer_runs_once_across_a_lost_connection(lan, monkeypatch):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        # Away: the message waits, and starts when the computer returns.
        computer.cut()
        lan.wait(lambda: not listed(client)["machines"][0]["online"])
        lan.send("asker", agent, "First")
        time.sleep(0.6)
        assert lan.turns() == ["waiting"]
        computer.back()
        lan.wait(lambda: lan.answers("asker"))
        # The connection goes while the harness works.
        lan.send("asker", agent, "Second, take a moment")
        lan.wait(lambda: lan.turns()[-1] == "running")
        computer.cut()
        time.sleep(2)
        computer.back()
        lan.wait(lambda: len(lan.answers("asker")) == 2)
        assert [text for text, _ in lan.answers("asker")] == ["Answer 1 to: First", "Answer 2 to: Second, take a moment"]


def test_a_separate_session_runs_there_and_survives_a_lost_connection(lan):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id, answers_messages=False, accepts_calls=True)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        asked = lan.send("asker", agent, "Is this safe?", stateless=True)
        lan.wait(lambda: lan.answers("asker") == [("Answer 0 to: Is this safe?", asked)])
        work = hand(lan, "asker", agent, "Check the cart, take a moment.")
        lan.wait(lambda: item(client, agent)["calls"] == 1)
        computer.cut()
        time.sleep(1.5)
        computer.back()
        lan.wait(lambda: handoff(lan, work)["status"] == "COMPLETED")
        assert handoff(lan, work)["result"] == "Answer 0 to: Check the cart, take a moment."
        assert item(client, agent)["conversations"] == []


def test_a_new_nexus_finds_the_terminal_and_the_answer(lan):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent, other = remote_agent(lan, client, machine_id), remote_agent(lan, client, machine_id, "Tester")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        opened = data(client.post(f"/api/v1/consoles/{agent}/open", json={}))["conversation"]
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers=ORIGIN) as ws:
            read_until(ws, "SIZE")
            ws.send_text(json.dumps({"type": "input", "data": "before\n"}))
            read_until(ws, "SAID before")
        asked = lan.send("asker", other, "Take your time, take long")
        lan.wait(lambda: (lan.root / "claude" / "started").exists())
    computer.start(_answer_now(computer))  # The harness ends while no Nexus runs.
    lan.start_again()
    with lan.client() as client:
        lan.wait(lambda: listed(client)["machines"][0]["online"])
        assert item(client, agent)["open_conversation"] == opened
        with client.websocket_connect(f"ws://127.0.0.1:8202/api/v1/consoles/{agent}/stream", headers=ORIGIN) as ws:
            assert ws.receive_json() == {"type": "start", "replay": True}
            read_until(ws, "SAID before")
            ws.send_text(json.dumps({"type": "input", "data": "after\n"}))
            read_until(ws, "SAID after")
        lan.wait(lambda: lan.answers("asker"))
        assert lan.answers("asker")[0][1] == asked and "started" not in lan.turns()


async def _answer_now(computer):
    """End the harness of every answer, as if it finished by itself."""
    for turn in list(computer.machine._turns):
        await computer.machine._turn_stop(turn)


def test_a_removed_computer_leaves_and_needs_a_new_approval(lan):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        data(client.delete(f"/api/v1/consoles/machines/{machine_id}"))
        lan.wait(lambda: computer.machine.removed.is_set())
        assert item(client, agent)["machine"] == {"id": machine_id, "name": None, "online": False}
        refused = client.post(f"/api/v1/consoles/{agent}/open", json={})
        assert refused.status_code == 409 and "was removed" in refused.json()["error"]["message"]
        [found] = listed(client)["machines"]
        assert found["removed"] and found["agents"] == 1
        # The same computer comes back to its agents.
        data(client.post("/api/v1/consoles/machines/connect"))
        waiting = computer.start(computer.join())
        [pending] = lan.wait(lambda: listed(client)["pending"])
        assert data(client.post(f"/api/v1/consoles/machines/pending/{pending['id']}/allow"))["id"] == machine_id
        waiting.result(5)
        computer.connect()
        lan.wait(lambda: listed(client)["machines"][0]["online"])
        assert client.post(f"/api/v1/consoles/{agent}/open", json={}).status_code == 200


def test_the_tools_work_for_the_agents_of_that_computer_only(lan):
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        local = lan.agent(client, "Local")

        def call(agent_id, tool, **arguments):
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": tool, "arguments": arguments}})
            return computer.run(computer.machine.peer.ask("tools", {"agent_id": agent_id, "body": body}))

        def result(answer):
            assert answer["status"] == 200, answer
            line = next(line for line in answer["body"].splitlines() if line.startswith("data:"))
            return json.loads(json.loads(line[5:])["result"]["content"][0]["text"])

        assert result(call(agent, "agent_whoami"))["data"]["agent_id"] == agent
        assert call(local, "agent_whoami")["status"] == 403
        # A folder of that computer is its project, and never a folder of this one.
        sent = result(call(agent, "message_create", project_root=str(lan.root / "there"), body="Done", from_agent_id=agent,
                           target={"strategy": "direct", "agent_id": local}))
        assert sent["ok"], sent
        with lan.deps.connection_factory.unit_of_work(write=False) as uow:
            [row] = uow.connection.execute("SELECT workspace_id FROM messages WHERE message_id = ?",
                                           (sent["data"]["message_id"],)).fetchall()
        assert row[0] == item(client, agent)["workspace_id"]
        (lan.root / "there" / "secret.txt").write_text("of this computer")
        refused = result(call(agent, "artifact_put", project_root=str(lan.root / "there"), artifact_type="file",
                              path=str(lan.root / "there" / "secret.txt")))
        assert not refused["ok"]
        assert agent not in client.app.state.console_keys._agents.values()


def test_the_files_of_a_message_are_copied_to_that_computer(lan, tmp_path):
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        file = upload(client, item(client, agent)["workspace_id"], data=b"port\n" * 100_000)
        ask(client, agent, artifact_ids=[file])
        copy = path_in(lan.wait(lambda: lan.answers("operator"))[0][0])
        assert copy.is_relative_to(tmp_path / "computer-0") and copy.read_bytes() == b"port\n" * 100_000
