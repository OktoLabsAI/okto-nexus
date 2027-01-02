"""The Administrator: exclusive tools, one chat, and the person allows what matters."""

from __future__ import annotations

import asyncio
import json
import os
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from okto_nexus.adapters.inbound.administration.operations import OPERATIONS
from okto_nexus.adapters.inbound.http.app import build_app
from okto_nexus.adapters.outbound.sqlite.agent_console import (
    SqliteAgentConsoleRepository,
)
from okto_nexus.bootstrap.dependencies import bootstrap
from okto_nexus.domain.administrator import SYSTEM
from okto_nexus.errors import OktoNexusError

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
ADMINISTRATION, HEADERS = "/administration/mcp/", {"accept": "application/json, text/event-stream"}


class Harness:
    """Stands for the harness of one turn. It has the key and calls the tools over HTTP."""

    def __init__(self, app):
        self.app, self.script, self.seen, self.keys, self.wait = app, [], [], [], None

    async def run_turn(self, launch, prompt):
        import anyio

        address, key = self.app.state.administrator_keys.issue(launch.agent_id)
        self.seen.append((launch, prompt, address))
        self.keys.append(key)
        results = []
        try:
            transport = httpx.ASGITransport(app=self.app, client=("127.0.0.1", 5))
            async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8202") as http:
                for name, arguments in self.script.pop(0) if self.script else []:
                    if callable(arguments):
                        arguments = arguments(results)
                    answer = await http.post(ADMINISTRATION, headers=HEADERS | {"x-api-key": key}, json={
                        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}})
                    result = answer.json()["result"]
                    text = result["content"][0]["text"]
                    try:
                        text = json.loads(text)
                    except ValueError:
                        pass
                    results.append({"error": text} if result.get("isError") else text)
            if self.wait is not None:
                await anyio.sleep(self.wait)
        finally:
            self.app.state.administrator_keys.revoke(key)
        self.results = results
        return {"session": None, "answer": "Ready."}


class World:
    def __init__(self, tmp_path):
        self.deps = bootstrap({}, ["--home", str(tmp_path / "home"), "--embedding-mode", "off"])
        self.app = build_app(self.deps, bind_port=8202)
        self.http = TestClient(self.app, base_url="http://127.0.0.1:8202", client=("127.0.0.1", 50000))
        self.harness = self.app.state.administrator._machine = Harness(self.app)
        self.project = str(tmp_path / "shop")
        os.mkdir(self.project)

    def go(self, method, path, body=None, status=200):
        answer = self.http.request(method, "/api/v1" + path, json=body)
        assert answer.status_code == status, answer.text
        return answer.json().get("data") if status == 200 else answer.json().get("error")

    def chat(self):
        return self.go("GET", "/administrator")

    def settled(self):
        deadline = time.monotonic() + 10
        while (chat := self.chat())["working"]:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        return chat

    def ask(self, *calls, text="Do it."):
        self.harness.script.append(list(calls))
        self.go("POST", "/administrator/messages", {"text": text})
        return self.settled()["messages"][-1]

    def decide(self, actions, allow=True, status=200):
        return self.go("POST", "/administrator/decisions", {"action_ids": [item["id"] for item in actions], "allow": allow}, status)

    def agents(self):
        return {item["agent_id"]: item for item in self.go("GET", "/consoles")["items"]}


@pytest.fixture
def world(tmp_path, monkeypatch):
    programs = tmp_path / "bin"
    programs.mkdir()
    for name in ("claude", "codex"):
        (programs / name).write_text("#!/bin/sh\necho '2.1.358 (Claude Code)'\n")
        (programs / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{programs}:/usr/bin:/bin")
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    world = World(tmp_path)
    with world.http:
        world.go("PUT", "/administrator", {"harness": "claude_code", "model": "opus"})
        yield world


def shop(world, **more):
    return "agent_create", {"name": "Shop", "harness": "claude_code", "project_root": world.project} | more


# -- only the Administrator ----------------------------------------------------

def rpc(world, method, key=None, *, path=ADMINISTRATION, headers=None, **params):
    return world.http.post(path, headers=HEADERS | ({"x-api-key": key} if key else {}) | (headers or {}),
                           json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def test_no_other_credential_opens_the_administration_tools(world):
    world.go("POST", "/consoles", {"name": "Shop", "harness": "claude_code", "project_root": world.project})
    permanent = world.go("POST", "/agents/shop/regenerate-key")["api_key"]
    operator = world.go("POST", "/agents/operator/regenerate-key")["api_key"]
    _address, console = world.app.state.console_keys.issue("shop")
    for key in (None, permanent, operator, console, "nxs_administrator_" + "0" * 48):
        assert rpc(world, "tools/list", key).status_code == 401
    # The keyless trust of this machine is for the dashboard only.
    _address, valid = world.app.state.administrator_keys.issue("administrator")
    assert rpc(world, "tools/list", valid).status_code == 200
    assert rpc(world, "tools/list", headers={"authorization": f"Bearer {valid}"}).status_code == 401
    assert rpc(world, "tools/list", valid, headers={"authorization": f"Bearer {permanent}"}).status_code == 401
    assert rpc(world, "tools/list", valid, path=ADMINISTRATION + "?api_key=x").status_code == 401
    far = TestClient(world.app, base_url="http://127.0.0.1:8202", client=("192.168.0.9", 5))
    assert far.post(ADMINISTRATION, headers=HEADERS | {"x-api-key": valid}, json={}).status_code == 401
    world.app.state.administrator_keys.revoke(valid)
    assert rpc(world, "tools/list", valid).status_code == 401


def test_the_key_of_the_administrator_opens_nothing_else(world):
    _address, key = world.app.state.administrator_keys.issue("administrator")
    assert rpc(world, "tools/list", key, path="/mcp/").status_code == 401
    for path in ("/api/v1/agents", "/api/v1/administrator", "/api/v1/settings"):
        assert world.http.get(path, headers={"x-api-key": key}).status_code == 401
        assert world.http.get(path, headers={"authorization": f"Bearer {key}"}).status_code == 401


def test_an_agent_sees_no_administration_tool_and_no_administrator(world):
    world.ask(shop(world))
    permanent = world.go("POST", "/agents/shop/regenerate-key")["api_key"]
    listed = {tool["name"] for tool in _json(rpc(world, "tools/list", permanent, path="/mcp/"))["result"]["tools"]}
    assert "message_create" in listed
    assert not listed & (set(OPERATIONS) - {"agent_get", "agent_create"}) and "agent_create" not in listed
    called = _json(rpc(world, "tools/call", permanent, path="/mcp/", name="policy_create", arguments={"name": "x"}))["result"]
    assert called["isError"]
    assert "administrator" not in {item["agent_id"] for item in world.go("GET", "/agents")["items"]} | set(world.agents())
    home = json.dumps(world.go("GET", "/home/overview")) if world.http.get("/api/v1/home/overview").status_code == 200 else ""
    assert "administrator" not in home.lower()


def _json(answer):
    text = answer.text
    return json.loads(text.split("data: ", 1)[1].splitlines()[0]) if "data: " in text else answer.json()


def test_the_harness_gets_only_the_nexus_tools_and_an_empty_folder(world):
    world.ask()
    launch, prompt, address = world.harness.seen[0]
    assert launch.only_nexus and launch.turn and launch.session is None and launch.model == "opus" and not launch.readable
    assert os.listdir(launch.folder) == [] and address == "http://127.0.0.1:8202/administration/mcp/"
    assert prompt.endswith("Do it.")
    assert not world.app.state.administrator_keys.valid(world.harness.keys[0])


def test_the_tools_say_what_they_need(world):
    _address, key = world.app.state.administrator_keys.issue("administrator")
    tools = rpc(world, "tools/list", key).json()["result"]["tools"]
    assert {tool["name"] for tool in tools} == set(OPERATIONS)
    assert all(tool["description"] and tool["inputSchema"]["additionalProperties"] is False for tool in tools)
    assert not {name for name in OPERATIONS if any(word in name for word in ("key", "message", "handoff", "approval", "_reset"))}


# -- the chat -------------------------------------------------------------------

def test_it_creates_an_agent_at_once(world):
    message = world.ask(shop(world, instructions="Sell.", answers_messages=True), text="Create a seller")
    assert message["text"] == "Ready." and [item["state"] for item in message["actions"]] == ["done"]
    assert message["actions"][0]["title"] == "Create the agent “Shop”" and message["actions"][0]["reason"] is None
    agent = world.agents()["shop"]
    assert agent["instructions"] == "Sell." and agent["answers_messages"] and not agent["creates_agents"]
    world.ask(text="And now?")
    assert "Person: Create a seller" in world.harness.seen[1][1] and "Create the agent “Shop” - done" in world.harness.seen[1][1]


def test_its_new_agent_receives_messages_at_once_unless_the_person_wants_another_thing(world):
    for name, sent in (("Open", {}), ("Quiet", {"answers_messages": False})):
        message = world.ask(shop(world, name=name, **sent), text="Create it")
        assert ("Receive messages at once" in str(message["actions"][0])) is bool(sent)
        assert world.agents()[name.lower()]["answers_messages"] is not bool(sent)


def test_it_knows_what_an_agent_can_have_and_uses_only_that(world, monkeypatch):
    async def listed(harness):
        names = {"claude_code": ["opus", "haiku"], "codex": ["gpt-6"]}[harness]
        return {"default_thinking": ["high"], "models": [{"id": name, "name": name.title(), "description": None, "group": None,
                                                          "thinking": ["high"]} for name in names]}

    monkeypatch.setattr(world.app.state.console_machines.get(None), "models", listed)
    world.ask(shop(world, model="opus", thinking="high"), ("agent_options", {}), ("agent_options", {"harness": "codex"}),
              shop(world, name="Two", model="gpt-6"), shop(world, name="Two", harness="pi"), shop(world, name="Two", thinking="low"))
    _, every, codex, model, harness, thinking = world.harness.results
    [computer] = every["computers"]
    assert computer["computer_id"] is None and computer["folders"] == [{"project_root": world.agents()["shop"]["project"], "agents": ["shop"]}]
    assert [item["harness"] for item in computer["harnesses"]] == ["claude_code", "codex"]
    assert computer["harnesses"][0]["models"][0] == {"id": "opus", "name": "Opus"} and "plan" in computer["harnesses"][0]["permission_modes"]
    assert [item["harness"] for item in codex["computers"][0]["harnesses"]] == ["codex"]
    assert "opus" in model["error"]["details"]["models"] and "not installed" in harness["error"]["message"] and "low" in thinking["error"]["message"]
    assert set(world.agents()) == {"shop"} and "agent_options" in world.harness.seen[0][0].system
    # Another harness has other models, so the earlier one does not stay.
    world.ask(("agent_update", {"agent_id": "shop", "harness": "codex"}))
    assert (world.agents()["shop"]["harness"], world.agents()["shop"]["model"], world.agents()["shop"]["thinking"]) == ("codex", None, None)


def test_a_deletion_waits_for_the_person(world):
    world.ask(shop(world))
    message = world.ask(("agent_delete", {"agent_id": "shop"}), ("agent_delete", {"agent_id": "shop"}))
    assert [result["state"] for result in world.harness.results] == ["waiting_for_person"] * 2
    [action] = message["actions"]  # The same question does not appear twice.
    assert action["state"] == "waiting" and action["reason"] == "This deletes something." and "shop" in world.agents()
    world.decide([action])
    assert "shop" not in world.agents()
    chat = world.settled()  # It goes on by itself after the decision.
    assert len(world.harness.seen) == 3 and "Delete the agent “Shop” - done" in world.harness.seen[2][1]
    assert chat["messages"][-1]["author"] == "administrator" and chat["messages"][-2]["author"] == "administrator"
    world.decide([action], status=409)


def test_a_refused_change_does_not_happen(world):
    world.ask(shop(world))
    message = world.ask(("agent_delete", {"agent_id": "shop"}))
    world.decide(message["actions"], allow=False)
    assert "shop" in world.agents() and world.settled()["messages"][-1]["actions"][0]["state"] == "refused"
    assert len(world.harness.seen) == 2


def test_an_allowed_change_must_still_mean_the_same(world):
    world.ask(shop(world))
    message = world.ask(("agent_update", {"agent_id": "shop", "permission_mode": "auto"}))
    agent = world.agents()["shop"]
    world.go("PUT", "/consoles/shop/profile", {"harness": "claude_code", "project_root": world.project, "instructions": "New."})
    world.decide(message["actions"])
    action = world.settled()["messages"][-2]["actions"][0]
    assert action["state"] == "failed" and "changed after this question" in action["problem"]
    assert world.agents()["shop"]["instructions"] == "New." and agent["permission_mode"] is None


@pytest.mark.parametrize("changes, reason", [
    ({"permission_mode": "auto"}, "without a question"), ({"permission_mode": "acceptEdits"}, "without a question"),
    ({"creates_agents": True}, "create other agents"), ({"creates_agents": True, "creates_elsewhere": True}, "in other projects"),
    ({"permission_mode": "plan"}, None), ({"permission_mode": "manual"}, None)])
def test_more_freedom_for_a_new_agent_waits(world, changes, reason):
    [action] = world.ask(shop(world, **changes))["actions"]
    assert (action["state"], "shop" in world.agents()) == (("done", True) if reason is None else ("waiting", False))
    assert reason is None or reason in action["reason"]


@pytest.mark.parametrize("before, changes, waits", [
    ({"permission_mode": "plan"}, {"permission_mode": "manual"}, True), ({"permission_mode": "manual"}, {"permission_mode": None}, True),
    ({}, {"permission_mode": "manual"}, False), ({}, {"harness": "codex"}, False), ({}, {"harness": "pi"}, True)])
def test_a_change_to_more_freedom_waits(world, before, changes, waits):
    pi = os.path.join(os.environ["PATH"].split(":")[0], "pi")
    with open(pi, "w") as program:  # Pi has no modes: it never asks.
        program.write("#!/bin/sh\necho 0.80.0\n")
    os.chmod(pi, 0o755)
    world.go("POST", "/consoles", {"name": "Shop", "harness": "claude_code", "project_root": world.project} | before)
    [action] = world.ask(("agent_update", {"agent_id": "shop"} | changes))["actions"]
    assert (action["state"] == "waiting") is waits, action
    if "harness" in changes:
        assert action["details"][0]["value"] == f"Claude Code → {'Pi' if waits else 'Codex'}"


def conversations(world, agent="shop"):
    """``(harness, history)`` of each one, the last one first."""
    with world.deps.connection_factory.unit_of_work(write=False) as uow:
        return [(found.harness, found.history) for found in SqliteAgentConsoleRepository().sessions(uow, agent)]


def test_another_harness_says_what_happens_with_the_history(world):
    def update(**changes):
        [action] = world.ask(("agent_update", {"agent_id": "shop"} | changes))["actions"]
        assert action["state"] == "done", action
        return {line["name"]: line["value"] for line in action["details"]}

    world.ask(shop(world))
    assert update(harness="codex", history="medium") == {
        "Harness": "Claude Code → Codex", "Conversation": "Takes the history along, up to the last 100 messages"}
    assert conversations(world) == [("codex", "medium")]
    # It counts only with another harness, and it is no change by itself.
    assert update(harness="codex", history="long", color="#22c55e") == {"Color": "#22c55e"}
    assert world.ask(("agent_update", {"agent_id": "shop", "history": "long"}))["actions"] == []
    assert conversations(world) == [("codex", "medium")]
    # Without it, the new harness starts empty. An open terminal ends, and the person reads that too.
    with open(os.path.join(os.environ["PATH"].split(":")[0], "codex"), "w") as program:
        program.write("#!/bin/sh\n[ \"$1\" = --version ] && echo 1.0.0 && exit\nexec sleep 60\n")
    world.go("POST", "/consoles/shop/open", {})
    assert world.agents()["shop"]["open_conversation"]
    assert update(harness="claude_code") == {
        "Harness": "Codex → Claude Code", "Conversation": "Starts without the history", "Open terminal": "The terminal of Codex ends"}
    assert conversations(world)[0] == ("claude_code", None) and world.agents()["shop"]["open_conversation"] is None


def test_the_administrator_knows_that_the_history_is_a_choice_of_the_person():
    assert "its history is one too: ask" in SYSTEM
    assert OPERATIONS["agent_update"].schema["properties"]["history"]["enum"] == ["none", "short", "medium", "long"]
    assert "history" not in OPERATIONS["agent_create"].schema["properties"]


def test_a_change_of_a_stopped_turn_does_not_enter_the_next_one(world):
    service = world.app.state.administrator
    world.harness.wait = 30
    world.go("POST", "/administrator/messages", {"text": "Think"})
    plan, name, arguments = service._administration.plan, *shop(world)

    async def late():
        async def slow(*given):  # The person stops it and writes again while Nexus prepares the change.
            await service.stop()
            await service.send("Something else")
            return await plan(*given)

        service._administration.plan = slow
        await service.call(name, arguments)

    with pytest.raises(OktoNexusError, match="This turn has ended"):
        world.http.portal.call(late)
    assert world.chat()["messages"][-1]["actions"] == [] and world.agents() == {}


def test_an_allowed_change_ends_when_the_page_goes_away(world):
    world.ask(shop(world))
    [action] = world.ask(("agent_delete", {"agent_id": "shop"}))["actions"]
    service = world.app.state.administrator

    async def leave():
        decision = asyncio.create_task(service.decide([action["id"]], allow=True))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        decision.cancel()
        await asyncio.gather(*service._changes)

    world.http.portal.call(leave)
    assert "shop" not in world.agents() and world.settled()["messages"][-2]["actions"][0]["state"] == "done"


def test_less_access_is_direct_and_more_access_waits(world):
    flags = {"messages": {"send_direct": True, "send_broadcast": False}}
    world.ask(shop(world))
    first = world.ask(("agent_access_set", {"agent_id": "shop", "permissions": flags}))["actions"][0]
    second = world.ask(("agent_access_set", {"agent_id": "shop", "preset_id": None}))["actions"][0]
    assert first["state"] == "done" and second["state"] == "waiting"
    assert {"name": "New permissions", "value": "messages.send_broadcast"} in second["details"]
    assert world.go("GET", "/agents/shop")["permissions"]["messages"]["send_broadcast"] is False


def test_policies_from_creation_to_removal(world):
    rules = [{"action": "broadcast", "limit_kind": "deny"}]
    world.ask(shop(world))
    message = world.ask(("policy_create", {"name": "Quiet", "rules": rules}), ("policies_list", {}),
                        ("agent_policies_set", lambda results: {"agent_id": "shop", "policies": [results[1]["policies"][0]["policy_id"]]}))
    assert [item["state"] for item in message["actions"]] == ["done", "done"]
    [bound] = world.go("GET", "/agents/shop/policies")["globals"]
    policy = {"policy_id": bound["policy_id"]}
    more = world.ask(("policy_update", policy | {"rules": [*rules, {"action": "artifact_put", "limit_kind": "deny"}]}),
                     ("policy_update", policy | {"rules": []}), ("agent_policies_set", {"agent_id": "shop", "policies": []}),
                     ("policy_delete", policy))["actions"]
    assert [item["state"] for item in more] == ["done", "waiting", "waiting", "waiting"]
    world.decide(more[2:])
    states = [item["state"] for item in world.chat()["messages"][-1]["actions"]]
    assert states == ["done", "waiting", "done", "done"] and world.go("GET", "/policies")["items"] == []
    assert not world.chat()["working"]  # One question is still open.


def test_guardrails_tags_styles_and_settings(world):
    world.ask(shop(world))
    check = {"config": {"kind": "regex", "patterns": ["sk-[a-z]+"]}, "surfaces": ["message"], "fields": ["body"]}
    message = world.ask(
        ("guardrail_create", {"name": "No keys"} | check), ("guardrails_list", {}),
        ("guardrail_assign", lambda results: {"guardrail_id": results[1]["guardrails"][0]["guardrail_id"], "mode": "enforce"}),
        ("group_create", {"name": "Sales", "agent_ids": ["shop"]}), ("tag_create", {"key": "team", "values": ["core", "web"]}),
        ("tag_create", {"key": "team", "values": ["core", "ops"]}), ("capability_create", {"name": "review"}),
        ("agent_access_set", {"agent_id": "shop", "capabilities": ["review"]}),
        ("style_create", {"name": "Brief", "content": {"tone": "short"}}), ("styles_list", {}),
        ("agent_style_set", lambda results: {"agent_id": "shop", "style_id": next(item["style_id"] for item in results[-1]["styles"] if item["name"] == "Brief")}),
        ("preset_create", {"name": "Readers", "flags": {"messages": {"send_direct": False}}}), ("agent_get", {"agent_id": "shop"}))
    assert [item["state"] for item in message["actions"]] == ["done"] * 10, world.harness.results
    seen = world.harness.results[-1]
    assert seen["capabilities"] == ["review"] and seen["communication"]["content"] == {"tone": "short"}
    listed = world.go("GET", "/guardrails/assignments")["items"][0]
    more = world.ask(("guardrail_assignment_update", {"assignment_id": listed["assignment_id"], "mode": "audit"}),
                     ("settings_list", {}), ("settings_set", {"values": {"max_relay_depth": 3, "dashboard_local_only": False}}),
                     ("agent_access_set", {"agent_id": "shop", "tags": {"team": ["core"]}}), ("tag_delete", {"key": "team", "value": "ops"}),
                     ("settings_set", {"values": {"nothing": 1}}))
    assert [item["state"] for item in more["actions"]] == ["waiting"] * 4
    assert "do not exist" in world.harness.results[-1]["error"]["message"]
    assert {"name": "max_relay_depth", "value": "4 → 3"} in more["actions"][1]["details"]
    world.decide(more["actions"])
    settings = {item["key"]: item["value"] for item in world.go("GET", "/settings")["items"]}
    assert settings["max_relay_depth"] == 3 and settings["dashboard_local_only"] is False
    assert world.go("GET", "/agents/shop")["tags"] == {"team": ["core"]}


def test_wrong_values_do_not_change_anything(world):
    for call in [("agent_create", {"name": "X", "harness": "codex"}), shop(world, api_key="x"), shop(world, project_root="/does/not/exist"),
                 ("agent_get", {"agent_id": "../settings"}), ("agent_delete", {"agent_id": "operator"}), ("agent_create", {
                     "name": "X", "harness": "pi", "project_root": world.project}), ("unknown", {})]:
        message = world.ask(call)
        assert "error" in world.harness.results[0], call
        assert all(item["state"] == "failed" for item in message["actions"])
    assert world.agents() == {}


def test_the_person_can_stop_it_and_ask_again(world):
    world.harness.wait = 30
    world.go("POST", "/administrator/messages", {"text": "Think"})
    world.go("POST", "/administrator/messages", {"text": "Again"}, 409)
    world.go("POST", "/administrator/conversation", status=409)
    world.go("POST", "/administrator/stop")
    assert world.chat()["messages"][-1]["state"] == "stopped" and not world.app.state.administrator_keys._valid
    world.harness.wait = None
    assert world.ask()["state"] == "done"


def test_a_new_conversation_refuses_what_waited(world):
    world.ask(shop(world))
    message = world.ask(("agent_delete", {"agent_id": "shop"}))
    world.go("POST", "/administrator/conversation")
    assert world.chat()["messages"] == []
    world.decide(message["actions"], status=409)
    world.ask(text="Hello")
    assert "Shop" not in world.harness.seen[-1][1] and "shop" in world.agents()


def test_a_stopped_nexus_leaves_nothing_open(world, tmp_path):
    with world.deps.connection_factory.unit_of_work() as uow:
        repository = world.app.state.administrator._repository
        repository.add_message(uow, conversation=1, author="administrator", state="working", body="", now="2026-01-01T00:00:00Z")
    world.http.portal.call(world.app.state.administrator.start)
    assert world.chat()["messages"][-1]["state"] == "failed" and world.ask()["state"] == "done"


def test_only_a_harness_that_can_be_isolated(world):
    assert {item["id"]: item["supported"] for item in world.chat()["harnesses"]} == {
        "claude_code": True, "codex": True, "pi": True, "antigravity": False}
    assert "cannot be the Administrator" in world.go("PUT", "/administrator", {"harness": "antigravity"}, 422)["message"]
    world.go("PUT", "/administrator", {"harness": "codex", "permission_mode": "auto"}, 422)
    world.go("PUT", "/administrator", {"harness": "codex"})
    assert world.ask()["state"] == "done" and world.harness.seen[-1][0].harness == "codex"


def test_another_machine_and_other_pages_get_nothing(world):
    world.ask(shop(world))
    key = world.go("POST", "/agents/shop/regenerate-key")["api_key"]
    for headers in ({"x-api-key": key}, {"origin": "https://example.com"}, {"host": "example.com"}):
        assert world.http.post("/api/v1/administrator/messages", json={"text": "x"}, headers=headers).status_code in (401, 403)
    assert len(world.chat()["messages"]) == 2


def test_the_audit_names_the_administrator(world):
    world.ask(shop(world))
    with world.app.state.operator_auth.db() as db:
        rows = db.execute("SELECT username, path FROM audit").fetchall()
    assert ("administrator", "/api/v1/consoles") in [tuple(row) for row in rows]
