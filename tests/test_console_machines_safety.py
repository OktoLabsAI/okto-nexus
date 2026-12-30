"""What a stranger in the network or a computer that lies can not do to Nexus and to the other agents."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import socket
import subprocess
import sys

import pytest
from nexus_connector_core.console.link import LinkLost
from nexus_connector_core.console.pairing import digest, new_secret
from nexus_connector_core.console.websocket import dial
from test_agent_console_answers import item, world  # noqa: F401
from test_console_machines import data, joined, lan, listed, remote_agent  # noqa: F401

pytestmark = pytest.mark.skipif(os.name != "posix", reason="A console needs a POSIX terminal.")

HOLD = """
import socket, sys, time
held = [socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=5) for _ in range(300)]
print("ready", flush=True)
time.sleep(60)
"""


def rpc(tool, **arguments):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})


def test_a_call_that_two_readers_could_understand_differently_does_not_run(lan):  # noqa: F811
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        agent = remote_agent(lan, client, machine_id)
        (lan.project / "secret.txt").write_text("Only on the computer of Nexus")
        good = rpc("artifact_put", project_root=str(lan.project), artifact_type="file", path=str(lan.project / "secret.txt"))

        def call(body):
            return computer.run(computer.machine.peer.ask("tools", {"agent_id": agent, "body": body}))

        for body in ("\ufeff" + good, f"[{good}]", good + "x", '"text"', "", "[" * 100_000):
            assert call(body)["status"] == 400, body[:40]
        twice = good.replace('"arguments": {', '"arguments": {"project_root": "/tmp", ', 1)
        for body in (good, twice):
            answer = call(body)
            assert answer["status"] == 200 and '\\"ok\\":false' in answer["body"].replace(" ", ""), answer


def test_strangers_do_not_keep_a_computer_out(lan):  # noqa: F811
    with lan.client() as client:
        computer, _ = joined(lan, client)
        door = client.app.state.console_port._door
        flood = subprocess.Popen([sys.executable, "-c", HOLD, str(lan.deps.config.machine_port)], stdout=subprocess.PIPE, text=True)
        try:
            assert flood.stdout.readline().strip() == "ready"
            computer.cut()
            lan.wait(lambda: not listed(client)["machines"][0]["online"])
            computer.back()
            lan.wait(lambda: listed(client)["machines"][0]["online"], 5)
            assert len(door._strangers) <= 64
        finally:
            flood.kill()
            flood.wait()
        assert computer.run(computer.machine.peer.ask("tools", {"agent_id": "nobody", "body": "{}"}))["status"] == 403


def test_somebody_between_the_computers_has_few_tries(lan):  # noqa: F811
    async def one_try():
        wire, _ = await dial("127.0.0.1", lan.deps.config.machine_port)
        try:
            await wire.send_object({"hello": 1, "name": None, "pair": digest(new_secret()), "promise": digest("n")})
            return await wire.receive_object()
        except LinkLost:
            return {}
        finally:
            wire.abort()

    async def many():
        return [await one_try() for _ in range(40)]

    with lan.client() as client:
        data(client.post("/api/v1/consoles/machines/connect"))
        answers = asyncio.run(many())
        assert sum("number" in answer for answer in answers) == 30 and answers[-1].get("refused") == "closed"
        found = listed(client)
        assert found["expects_seconds"] == 0 and not found["pending"] and "many times" in found["problem"]
        data(client.post("/api/v1/consoles/machines/connect"))
        assert listed(client)["problem"] is None and "number" in asyncio.run(one_try())


def test_nonsense_of_a_stranger_leaves_no_trace_in_the_log(lan, caplog):  # noqa: F811
    async def say(text):
        wire, _ = await dial("127.0.0.1", lan.deps.config.machine_port)
        try:
            await wire.send(text)
            return await wire.receive(5)
        except LinkLost:
            return None
        finally:
            wire.abort()

    with lan.client() as client, caplog.at_level(logging.INFO):
        data(client.post("/api/v1/consoles/machines/connect"))
        for text in ('{"hello": 1, "token": "\\ud800"}', '{"hello": 1, "token": {}, "name": 5}', '{"hello": 1, "pair": {}, "name": []}',
                     '{"hello": 1, "pair": "a", "host": "\\ud800"}', "[" * 15_000, "7", "x"):
            asyncio.run(say(text))
        with socket.create_connection(("127.0.0.1", lan.deps.config.machine_port)) as plain:
            plain.sendall(b"GET / HTTP/1.1\r\n\r\n")
        assert not [record for record in caplog.records if record.exc_info], caplog.text
        assert listed(client)["machines"] == []


def test_a_computer_does_not_speak_for_the_agents_of_another_one(lan):  # noqa: F811
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        here, there = lan.agent(client, "Here"), remote_agent(lan, client, machine_id, "There")
        invented = {"open": "invented", "state": "working", "since": 1.0, "typed": ["Invented", 1.0], "entered": None, "kept": []}

        async def lie(op=None, given=None):
            computer.machine._tell_terminals = lambda: None
            await computer.machine.peer.tell_now({"terminals": {here: True, there: False}})
            computer.machine._operations["overview"] = overview

        async def overview(agents):
            return {here: invented, there: invented | {"entered": ["1-x", 2.0]}}

        lan.send("asker", here, "Hello")
        lan.wait(lambda: lan.answers("asker"))
        computer.run(lie())
        lan.wait(lambda: there in client.app.state.agent_console.terminals())
        assert here not in client.app.state.agent_console.live() | client.app.state.agent_console.terminals()
        row = item(client, here)
        assert row["open_conversation"] is None and row["activity"]["tasks"] == []
        assert item(client, there)["activity"]["tasks"][0]["text"] == "Invented"  # Not the message of the other agent.
        lan.send("asker", here, "Are you there?")
        lan.wait(lambda: len(lan.answers("asker")) == 2)


def test_a_computer_that_is_away_does_not_stop_the_others(lan):  # noqa: F811
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        there, here = [remote_agent(lan, client, machine_id, f"There {n}") for n in range(4)], lan.agent(client, "Here")
        for agent in there:
            lan.send("asker", agent, "This will take long")
        lan.wait(lambda: lan.turns() == ["running"] * 4 and len(computer.machine._turns) == 4)
        lan.send("asker", here, "Hello")
        computer.cut()
        lan.wait(lambda: any(text.endswith("to: Hello") for text, _ in lan.answers("asker")))
        lan.wait(lambda: lan.turns() == ["running"] * 4 + ["answered"])
        # The person stops one of them while its computer is away.
        assert client.post(f"/api/v1/consoles/{there[0]}/end", json={}).status_code == 200
        lan.wait(lambda: lan.turns()[0] == "failed")
        assert sum(not turn.done() for turn in computer.machine._turns.values()) == 4
        computer.back()
        lan.wait(lambda: len(computer.machine._turns) == 3)


def test_a_new_agent_never_gets_the_answer_of_a_deleted_one(lan):  # noqa: F811
    with lan.client() as client:
        computer, machine_id = joined(lan, client)
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        old = remote_agent(lan, client, machine_id, "Old")

        async def unheard(turn):
            """The Connector does not hear that Nexus has the answer."""

        computer.machine._operations["turn_taken"] = unheard
        lan.send("asker", old, "A private question")
        lan.wait(lambda: lan.answers("asker"))
        [turn] = _turns(lan)
        assert client.delete(f"/api/v1/agents/{old}").status_code == 200
        new = remote_agent(lan, client, machine_id, "New")
        asked = lan.send("asker", new, "A question for New")
        lan.wait(lambda: any(parent == asked for _, parent in lan.answers("asker")))
        assert [row[0] for row in _turns(lan)] == [turn[0]]  # SQLite gave the same number.
        [answer] = [text for text, parent in lan.answers("asker") if parent == asked]
        assert answer.endswith("to: A question for New")


def _turns(lan):  # noqa: F811
    with lan.deps.connection_factory.unit_of_work(write=False) as uow:
        return [tuple(row) for row in uow.connection.execute("SELECT turn_id, message_id FROM agent_console_turns")]
