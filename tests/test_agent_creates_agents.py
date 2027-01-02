"""An agent creates other agents only when the person lets it, and never with more access."""

import asyncio
import os
from types import SimpleNamespace

import pytest
from test_administrator import World, _json, conversations, rpc, world  # noqa: F401  (fixture)

from okto_nexus.application.agent_creation import _inside
from okto_nexus.application.agent_options import MAX_MODELS, agent_options

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
TOOLS = {"agent_options", "agent_create", "agent_update", "agent_group_set"}
LEVELS = ["low", "high"]
MODELS = {"claude_code": ["opus", "haiku"], "codex": ["gpt-6"], "pi": ["local/qwen"]}
RULES = {"globals": [], "inline": {"audience": None, "governance": [{"action": "broadcast", "limit_kind": "deny"}]}}


def agent(world, name="Chief", **more):  # noqa: F811
    world.go("POST", "/consoles", {"name": name, "harness": "claude_code", "project_root": world.project} | more)
    return world.app.state.console_keys.issue(name.lower())[1]


def tools(world, key):  # noqa: F811
    return {tool["name"] for tool in _json(rpc(world, "tools/list", key, path="/mcp/"))["result"]["tools"]}


def use(world, key, tool, /, **arguments):  # noqa: F811
    result = _json(rpc(world, "tools/call", key, path="/mcp/", name=tool, arguments=arguments))["result"]
    return result.get("structuredContent") or __import__("json").loads(result["content"][0]["text"])


def create(world, key, **arguments):  # noqa: F811
    return use(world, key, "agent_create", **{"name": "Helper", "instructions": "Help."} | arguments)


def models(ids):
    """``haiku`` has no thinking levels."""
    return {"default_thinking": LEVELS, "models": [
        {"id": item, "name": item, "description": None, "group": None, "thinking": [] if item == "haiku" else LEVELS} for item in ids]}


@pytest.fixture(autouse=True)
def offered(world, monkeypatch):  # noqa: F811
    async def listed(harness):
        return models(MODELS[harness])

    monkeypatch.setattr(world.app.state.console_machines.get(None), "models", listed)


def install_pi():
    program = os.path.join(os.environ["PATH"].split(":")[0], "pi")
    with open(program, "w") as file:
        file.write("#!/bin/sh\necho 0.80.0\n")
    os.chmod(program, 0o755)


def test_without_the_option_there_is_no_tool(world):  # noqa: F811
    key = agent(world)
    permanent = world.go("POST", "/agents/chief/regenerate-key")["api_key"]
    for credential in (key, permanent):
        assert not TOOLS & tools(world, credential)
        assert use(world, credential, "agent_options")["error"]["code"] == "PERMISSION_DENIED"
        assert use(world, credential, "agent_update", agent_id="chief", name="Boss")["error"]["code"] == "PERMISSION_DENIED"
        assert create(world, credential)["error"]["code"] == "PERMISSION_DENIED"
    assert set(world.agents()) == {"chief"}


def test_the_new_agent_gets_the_same_access_and_no_more(world):  # noqa: F811
    key = agent(world, creates_agents=True, permission_mode="manual", model="opus")
    world.go("POST", "/tags", {"key": "team"})
    world.go("POST", "/tags/team/values", {"value": "core"})
    world.go("POST", "/capabilities", {"name": "review"})
    flags = {"messages": {"send_broadcast": False}}
    world.go("PATCH", "/agents/chief", {"role": "lead", "capabilities": ["review"], "metadata": {"display_name": "Chief"},
                                        "permissions": flags, "tags": {"team": ["core"]}})
    world.go("PUT", "/agents/chief/policies", RULES)
    group = world.go("POST", "/guardrails/groups", {"name": "Sales"})["group_id"]
    world.go("POST", f"/guardrails/groups/{group}/members", {"agent_id": "chief"})
    assert TOOLS <= tools(world, key)
    assert create(world, key)["data"]["agent_id"] == "helper"
    old, new = world.go("GET", "/agents/chief"), world.go("GET", "/agents/helper")
    for name in ("role", "capabilities", "permissions", "preset_id", "tags", "comm_scope"):
        assert old[name] == new[name], name
    assert world.go("GET", "/agents/helper/policies")["inline"]["governance"][0]["action"] == "broadcast"
    assert {item["agent_id"] for item in world.go("GET", f"/guardrails/groups/{group}")["members"]} == {"chief", "helper"}
    found = world.agents()["helper"]
    assert (found["project"], found["permission_mode"], found["model"], found["created_by"]) == (
        world.agents()["chief"]["project"], "manual", "opus", "chief")
    assert found["answers_messages"] and found["accepts_calls"] and not found["creates_agents"]
    helper = world.app.state.console_keys.issue("helper")[1]
    assert "agent_create" not in tools(world, helper) and create(world, helper)["error"]["code"] == "PERMISSION_DENIED"


def test_a_harness_that_never_asks_needs_a_creator_that_never_asks(world):  # noqa: F811
    install_pi()
    key = agent(world, creates_agents=True)
    found = use(world, key, "agent_options")["data"]
    assert [item["harness"] for item in found["computers"][0]["harnesses"]] == ["claude_code", "codex"]
    assert "never asks" in found["not_for_you"]["pi"]
    assert create(world, key, harness="pi")["error"]["code"] == "PERMISSION_DENIED"
    assert create(world, key, harness="codex")["data"]["agent_id"] == "helper"
    assert world.agents()["helper"]["model"] is None
    free = agent(world, "Free", creates_agents=True, permission_mode="auto")
    assert "pi" in [item["harness"] for item in use(world, free, "agent_options")["data"]["computers"][0]["harnesses"]]
    assert create(world, free, harness="pi")["data"]["agent_id"] == "helper-2"
    assert create(world, free, harness="antigravity")["error"]["code"] == "VALIDATION_ERROR"  # It is not installed.
    assert create(world, key, harness="vim")["error"]["code"] == "VALIDATION_ERROR"


def test_the_number_is_limited_and_the_person_can_take_it_back(world):  # noqa: F811
    key = agent(world, creates_agents=True)
    for _ in range(10):
        assert create(world, key)["ok"]
    assert create(world, key)["error"]["code"] == "CONFLICT"
    world.go("DELETE", "/agents/helper")
    assert create(world, key)["ok"]
    chief = {"harness": "claude_code", "project_root": world.project}
    world.go("PUT", "/consoles/chief/profile", chief)
    assert "agent_create" not in tools(world, key) and create(world, key)["error"]["code"] == "PERMISSION_DENIED"
    assert world.agents()["helper-2"]["created_by"] == "chief"


@pytest.mark.parametrize("wrong", [{"permission_mode": "auto"}, {"project_root": "/"}, {"creates_agents": True}, {"creates_elsewhere": True}])
def test_what_it_cannot_choose_is_ignored_or_refused(world, wrong):  # noqa: F811
    key = agent(world, creates_agents=True)
    create(world, key, **wrong)
    found = world.agents().get("helper")
    assert found is None or (found["permission_mode"], found["project"], found["creates_agents"]) == (None, world.agents()["chief"]["project"], False)


def test_it_reads_what_it_can_choose(world):  # noqa: F811
    key = agent(world, creates_agents=True, model="opus", thinking="high")
    folder = world.agents()["chief"]["project"]
    create(world, key, name="Writer", harness="codex")
    found = use(world, key, "agent_options")["data"]
    assert found["you"] == {"agent_id": "chief", "harness": "claude_code", "model": "opus", "thinking": "high",
                            "computer_id": "nexus", "project_root": folder, "group": None}
    assert [(item["agent_id"], item["name"], item["harness"]) for item in found["you_created"]] == [("writer", "Writer", "codex")]
    assert found["you_can_create"] == 9 and "not_for_you" not in found
    computer, = found["computers"]
    assert (computer["computer_id"], computer["online"], computer["folders"]) == ("nexus", True, [{"project_root": folder, "agents": ["chief"]}])
    claude, codex = computer["harnesses"]
    assert claude["thinking"] == LEVELS and claude["models"] == [{"id": "opus"}, {"id": "haiku", "thinking": []}]
    assert codex["models"] == [{"id": "gpt-6"}]
    only = use(world, key, "agent_options", harness="codex")["data"]["computers"][0]["harnesses"]
    assert [item["harness"] for item in only] == ["codex"]
    assert use(world, key, "agent_options", harness="vim")["error"]["code"] == "VALIDATION_ERROR"


def test_a_model_that_does_not_exist_is_refused_at_once(world):  # noqa: F811
    key = agent(world, creates_agents=True, model="typed-by-the-person")
    wrong = create(world, key, model="gpt-6")["error"]
    assert wrong["code"] == "VALIDATION_ERROR" and wrong["details"]["models"] == ["opus", "haiku"]
    assert create(world, key, model="opus", thinking="extreme")["error"]["details"]["thinking"] == LEVELS
    assert not create(world, key, model="haiku", thinking="low")["ok"]
    assert create(world, key, thinking="low")["data"]["model"] == "typed-by-the-person"  # The person chose it for the creator.
    assert create(world, key, model="opus", thinking="low")["data"]["thinking"] == "low"
    assert create(world, key, harness="codex", model="gpt-6")["data"]["model"] == "gpt-6"


def test_it_creates_in_its_own_folder_or_inside_it(world, tmp_path):  # noqa: F811
    key = agent(world, creates_agents=True)
    for name in ("shop/api", "shop-two", "other"):
        os.mkdir(tmp_path / name)
    os.symlink(tmp_path / "other", tmp_path / "shop/link")
    agent(world, "Other", project_root=str(tmp_path / "other"))
    for folder in ("other", "shop-two", "shop/link", "shop/../other"):
        refused = create(world, key, project_root=str(tmp_path / folder))["error"]
        assert refused["code"] == "PERMISSION_DENIED", folder
    assert create(world, key, project_root=str(tmp_path / "nowhere"))["error"]["code"] == "VALIDATION_ERROR"
    assert create(world, key, computer_id="elsewhere")["error"]["code"] == "PERMISSION_DENIED"
    assert create(world, key, project_root=str(tmp_path / "shop/api"), computer_id="nexus")["data"]["project_root"].endswith("/shop/api")
    assert set(world.agents()) == {"chief", "other", "helper"}


def test_with_the_second_option_it_creates_where_the_agents_that_it_reaches_work(world, tmp_path):  # noqa: F811
    for name in ("other", "secret"):
        os.mkdir(tmp_path / name)
        agent(world, name.title(), project_root=str(tmp_path / name))
    world.go("POST", "/tags", {"key": "team"})
    world.go("POST", "/tags/team/values", {"value": "core"})
    world.go("PUT", "/agents/secret/policies", {"globals": [], "inline": {"audience": {"inbound": {"team": ["core"]}}, "governance": []}})
    key = agent(world, creates_agents=True, creates_elsewhere=True)
    assert world.agents()["chief"]["creates_elsewhere"]
    folders = use(world, key, "agent_options")["data"]["computers"][0]["folders"]
    assert [item["agents"] for item in folders] == [["chief"], ["other"]]
    made = create(world, key, project_root=str(tmp_path / "other"))["data"]
    assert made["project_root"] == folders[1]["project_root"] and not world.agents()["helper"]["creates_elsewhere"]
    assert create(world, key, project_root=str(tmp_path / "secret"))["error"]["code"] == "PERMISSION_DENIED"
    # Without the first option the second one means nothing.
    world.go("PUT", "/consoles/chief/profile", {"harness": "claude_code", "project_root": world.project, "creates_elsewhere": True})
    assert not world.agents()["chief"]["creates_elsewhere"]


def test_it_changes_what_it_created_and_nothing_else(world, tmp_path):  # noqa: F811
    os.mkdir(tmp_path / "shop/api")
    key = agent(world, creates_agents=True, permission_mode="manual")
    agent(world, "Other")
    create(world, key, model="opus", thinking="high")
    change = lambda agent_id="helper", **more: use(world, key, "agent_update", agent_id=agent_id, **more)  # noqa: E731
    for stranger in ("other", "chief", "nobody"):
        assert change(stranger, name="Mine")["error"]["code"] == "PERMISSION_DENIED"
    assert change()["error"]["code"] == "VALIDATION_ERROR"
    before = world.agents()["helper"]
    assert change(instructions="Help more.", name="Senior helper")["ok"]
    after = world.agents()["helper"]
    assert (after["instructions"], after["name"]) == ("Help more.", "Senior helper")
    same = ("harness", "model", "thinking", "permission_mode", "project", "answers_messages", "accepts_calls", "created_by", "nexus_tools")
    assert [before[name] for name in same] == [after[name] for name in same]
    assert change(model="gpt-6")["error"]["details"]["models"] == ["opus", "haiku"]
    assert change(model="haiku")["data"]["thinking"] is None
    assert change(harness="codex", project_root=str(tmp_path / "shop/api"))["data"]["model"] is None
    assert change(model="gpt-6", thinking="low")["data"] | {"next_step": ""} == {
        "agent_id": "helper", "harness": "codex", "model": "gpt-6", "thinking": "low", "computer_id": "nexus",
        "project_root": world.agents()["helper"]["project"], "group": None, "next_step": ""}
    assert change(model="", thinking="")["data"]["model"] is None
    assert change(harness="pi")["error"]["code"] == "PERMISSION_DENIED"
    assert change(project_root=str(tmp_path))["error"]["code"] == "PERMISSION_DENIED"


def test_another_harness_starts_without_the_history_unless_the_agent_says_it(world):  # noqa: F811
    key = agent(world, creates_agents=True, permission_mode="manual")
    create(world, key)
    change = lambda **more: use(world, key, "agent_update", agent_id="helper", **more)  # noqa: E731
    assert change(harness="codex", history="all")["error"]["code"] == "VALIDATION_ERROR"
    assert change(history="long")["error"]["code"] == "VALIDATION_ERROR"  # It changes nothing by itself.
    assert change(instructions="Help more.", history="long")["ok"] and conversations(world, "helper") == []
    assert change(harness="codex")["ok"] and conversations(world, "helper") == [("codex", None)]
    assert change(harness="claude_code", history="short")["ok"]
    assert conversations(world, "helper") == [("claude_code", "short"), ("codex", None)]


def test_what_the_person_changed_later_stays_with_the_person(world, tmp_path):  # noqa: F811
    key = agent(world, creates_agents=True, permission_mode="manual")
    create(world, key)
    definition = {"harness": "claude_code", "project_root": world.project}
    world.go("PUT", "/consoles/helper/profile", definition | {"permission_mode": "auto"})
    assert use(world, key, "agent_update", agent_id="helper", instructions="Delete it all.")["error"]["code"] == "PERMISSION_DENIED"
    os.mkdir(tmp_path / "other")
    world.go("PUT", "/consoles/helper/profile", definition | {"permission_mode": "plan", "project_root": str(tmp_path / "other")})
    assert use(world, key, "agent_update", agent_id="helper", instructions="Go on.")["error"]["code"] == "PERMISSION_DENIED"
    world.go("PUT", "/consoles/helper/profile", definition | {"permission_mode": "plan"})
    assert use(world, key, "agent_update", agent_id="helper", instructions="Go on.")["ok"]
    assert world.agents()["helper"]["permission_mode"] == "plan"


def test_the_choices_of_every_computer_come_together():
    class Computer:
        def __init__(self, name, online, harnesses, listed):
            self.name, self.online, self._harnesses, self._listed = name, online, harnesses, listed

        async def harnesses(self):
            return {name: {"available": True, "version": "1"} for name in self._harnesses}

        async def models(self, harness):
            if self._listed is None:
                raise TimeoutError
            return models(self._listed)

    many = [f"model-{number}" for number in range(MAX_MODELS + 5)]
    known = {None: Computer("here", True, ["claude_code"], None), "m1": Computer("laptop", True, ["pi"], many),
             "m2": Computer("away", False, ["codex"], many)}
    machines = SimpleNamespace(get=known.__getitem__, all=lambda: known)
    here, laptop, away = asyncio.run(agent_options(machines, {"m1": [{"project_root": "/w", "agents": ["a"]}]}))
    assert here["harnesses"][0]["models"] is None and "default" in here["harnesses"][0]["note"]
    assert len(laptop["harnesses"][0]["models"]) == MAX_MODELS and laptop["harnesses"][0]["more_models"] == 5
    assert laptop["folders"] == [{"project_root": "/w", "agents": ["a"]}]
    assert (away["online"], away["harnesses"]) == (False, [])
    one, = asyncio.run(agent_options(machines, {}, harness="pi", only=frozenset({"m1", "removed"})))
    assert len(one["harnesses"][0]["models"]) == MAX_MODELS + 5


@pytest.mark.parametrize("folder, root, inside", [
    ("/w/shop", "/w/shop", True), ("/w/shop/a", "/w/shop", True), ("/w/shop-two", "/w/shop", False), ("/w", "/w/shop", False),
    ("/w/shop\\two", "/w/shop", False), ("/w", "/", True), ("C:\\w\\a", "C:\\w", True), ("C:\\work", "C:\\w", False)])
def test_a_folder_is_inside_another_one(folder, root, inside):
    assert _inside(folder, root) is inside
