"""What a persistent agent reads from Nexus, and how the person asks several agents."""

from __future__ import annotations

import json
import os

import pytest
from test_agent_console_answers import World, item, world  # noqa: F401

from okto_nexus.adapters.inbound.mcp.console_surface import CONSOLE_TOOLS
from okto_nexus.domain.handoff import work_text

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


def rpc(client, key, method, params=None):
    answer = client.post("/mcp/", headers={"x-api-key": key, "accept": "application/json, text/event-stream"},
                         json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})
    assert answer.status_code == 200, answer.text
    line = next(line for line in answer.text.splitlines() if line.startswith("data:"))
    return json.loads(line[5:])["result"]


def call(client, key, tool, **arguments):
    return json.loads(rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})["content"][0]["text"])


HELLO = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}


def test_a_persistent_agent_reads_a_small_surface(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        _, own = client.app.state.console_keys.issue(agent)
        other = client.post("/api/v1/agents", json={"agent_id": "laptop"}).json()["data"]["api_key"]
        small, full = (rpc(client, key, "tools/list")["tools"] for key in (own, other))
        names = {tool["name"] for tool in small}
        assert names == {tool["name"] for tool in full} & CONSOLE_TOOLS and CONSOLE_TOOLS - names <= {
            "memory_put", "memory_get", "memory_search"}
        assert {"session_open", "event_wait", "poll_token_issue"} <= {tool["name"] for tool in full} - names
        short, long = (rpc(client, key, "initialize", HELLO)["instructions"] for key in (own, other))
        assert "session_open" not in short and "session_open" in long and len(short) < 1_500
        assert len(json.dumps(small)) + len(short) < (len(json.dumps(full)) + len(long)) * 0.55
        # The list is shorter, but no permission changed. A list does not change the next one.
        assert call(client, own, "nexus_info")["ok"] and call(client, own, "agent_whoami")["data"]["agent_id"] == agent
        assert len(rpc(client, other, "tools/list")["tools"]) == len(full)


def test_every_tool_that_the_texts_name_is_in_the_small_list(world):  # noqa: F811
    from console_harness import harness_arguments

    from okto_nexus.adapters.inbound.mcp.console_surface import CONSOLE_INSTRUCTIONS
    from okto_nexus.domain.agent_console import (
        ConsoleProfile,
        ConsoleTurn,
        live_prompt,
        turn_prompt,
    )
    turn = ConsoleTurn(1, "a", False, "m", "w", "b", None, "x" * 9_000)
    notice = ConsoleTurn(1, "a", False, "m", "w", "b", None, json.dumps({"kind": "handoff.directed"}))
    texts = [CONSOLE_INSTRUCTIONS, *(show(value, sender="b") for show in (live_prompt, turn_prompt) for value in (turn, notice))]
    for harness in ("claude_code", "pi"):
        for session in ("s", None):
            texts += harness_arguments(ConsoleProfile("a", "w", harness), session, turn=session is None, tools=True)
    with world.client() as client:
        key = client.post("/api/v1/agents", json={"agent_id": "laptop"}).json()["data"]["api_key"]
        every = {tool["name"] for tool in rpc(client, key, "tools/list")["tools"]}
    named = {name for name in every if any(name in text for text in texts)}
    assert {"message_create", "handoff_create", "inbox_history"} <= named <= CONSOLE_TOOLS


def test_a_message_to_several_agents_brings_one_answer_from_each(world):  # noqa: F811
    with world.client() as client:
        world.agent(client, "Reviewer")
        other = world.root / "site"
        other.mkdir()
        world.agent(client, "Writer", project_root=str(other))
        client.post("/api/v1/agents", json={"agent_id": "laptop"})
        sent = client.post("/api/v1/messages/group", json={"agent_ids": ["writer", "reviewer", "laptop"], "text": "Ready?"})
        assert sent.status_code == 200, sent.text
        assert len(sent.json()["data"]["message_ids"]) == 1 and not sent.json()["data"]["approval_required"]
        world.wait(lambda: len(world.answers("operator")) == 2)
        rows = client.get("/api/v1/messages?agent=operator&include_body=true").json()["data"]["items"]
        assert {row["from_agent_id"] for row in rows if row["body"].endswith("to: Ready?")} == {"reviewer", "writer"}
        asked = next(row for row in rows if row["from_agent_id"] == "operator")
        assert {row["recipient_agent_id"] for row in asked["deliveries"]} == {"reviewer", "writer", "laptop"}
        for wrong in (["nobody"], ["operator"]):
            assert client.post("/api/v1/messages/group", json={"agent_ids": wrong, "text": "x"}).status_code == 404


def test_a_broadcast_reaches_the_persistent_agents_of_the_project(world):  # noqa: F811
    with world.client() as client:
        world.agent(client, "Reviewer")
        world.agent(client, "Reader", answers_messages=False)
        world.agent(client, "Alone", answers_messages=False, nexus_tools=False)
        elsewhere = world.root / "site"
        elsewhere.mkdir()
        world.agent(client, "Writer", project_root=str(elsewhere))
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        sent = world.messages.create_message(project_root=str(world.project), from_agent_id="asker", body="News",
                                             target={"strategy": "broadcast"})
        with world.deps.connection_factory.unit_of_work(write=False) as uow:
            got = {row[0] for row in uow.connection.execute(
                "SELECT recipient_agent_id FROM message_deliveries WHERE message_id = ?", (sent["message_id"],))}
        assert got == {"reviewer", "reader"}


def test_the_person_asks_for_recorded_work(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer", answers_messages=False)
        ask = f"/api/v1/consoles/{agent}/ask"
        assert client.post(ask, json={"text": "Check the cart.", "work": True}).status_code == 409
        asked = client.post(ask, json={"text": "Check the cart.", "work": True, "stateless": True}).json()["data"]
        assert asked["handoff_id"] and asked["message_id"] is None and not asked["approval_required"]
        world.wait(lambda: world.answers("operator"))
        rows = client.get(f"/api/v1/messages?agent={agent}&include_body=true").json()["data"]["items"]
        assert [row["handoff"] for row in rows] == [
            {"handoff_id": asked["handoff_id"], "status": "COMPLETED", "text": "Check the cart."}] * 2
        # The history reads the notice too, and it does not ask for whole messages.
        listed = client.get(f"/api/v1/messages?agent={agent}").json()["data"]["items"]
        assert [row["handoff"]["text"] for row in listed] == ["Check the cart."] * 2
        assert all(json.loads(row["body"])["kind"].startswith("handoff.") for row in listed)
        alone = world.agent(client, "Alone", nexus_tools=False)
        refused = client.post(f"/api/v1/consoles/{alone}/ask", json={"text": "x", "work": True})
        assert refused.status_code == 409 and "outside its conversation" in refused.json()["error"]["message"]


def test_the_person_sees_what_a_new_session_answers(world):  # noqa: F811
    with world.client() as client:
        agent, asker = world.agent(client, "Reviewer", accepts_calls=True), client.post("/api/v1/agents", json={"agent_id": "asker"})
        assert asker.status_code == 200
        ask = f"/api/v1/consoles/{agent}/ask"

        def rows(who="operator"):
            found = client.get(f"/api/v1/messages?agent={who}&include_body=true").json()["data"]["items"]
            return {row["message_id"]: row for row in found}

        asked = client.post(ask, json={"text": "take long", "stateless": True}).json()["data"]["message_id"]
        world.wait(lambda: rows()[asked]["separate"] == {"asked": [{"agent_id": agent, "state": "running"}]})
        plain = client.post(ask, json={"text": "Hello"}).json()["data"]["message_id"]
        world.wait(lambda: len(world.answers("operator")) == 1)
        assert not any("separate" in row for row in rows().values() if row["message_id"] != asked)
        assert client.post(f"/api/v1/consoles/{agent}/end").status_code == 200
        world.wait(lambda: rows()[asked]["separate"]["asked"][0]["state"] == "failed")
        assert [row["separate"] for row in rows().values() if row["from_agent_id"] == agent and "separate" in row] == [
            {"answers": asked}]
        assert "separate" not in rows()[plain]
        # The result of recorded work names the work, and not the message.
        client.post(ask, json={"text": "Check the cart.", "work": True, "stateless": True})
        world.wait(lambda: any(row.get("handoff", {}).get("status") == "COMPLETED" and row["from_agent_id"] == agent
                               for row in rows().values()))
        work = [row for row in rows().values() if "handoff" in row]
        question = next(row for row in work if row["from_agent_id"] == "operator")
        assert question["separate"]["asked"][0]["agent_id"] == agent
        assert next(row for row in work if row["from_agent_id"] == agent)["separate"] == {"answers": question["message_id"]}
        # A session that one agent asks of another is marked too.
        between = world.send("asker", agent, "Is this safe?", stateless=True)
        world.wait(lambda: world.answers("asker"))
        seen = rows(agent)
        assert "asked" in seen[between]["separate"]
        assert any(row.get("separate") == {"answers": between} for row in seen.values())


def test_the_work_of_a_handoff_in_words():
    assert work_text("  Check the cart. ", 100) == "Check the cart."
    assert work_text('{"subject": "Cart", "body": "Check it.", "kind": "x", "title": "Cart"}', 100) == "Cart\n\nCheck it."
    assert work_text('{"count": 3}', 100) == '{"count": 3}' and work_text("{broken", 100) == "{broken"
    assert work_text(None, 10) == "" and work_text("a" * 20, 10) == "a" * 9 + "…"
