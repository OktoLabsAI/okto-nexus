"""An agent creates other agents only when the person lets it, and never with more access."""

import pytest
from test_administrator import World, _json, rpc, world  # noqa: F401  (fixture)

RULES = {"globals": [], "inline": {"audience": None, "governance": [{"action": "broadcast", "limit_kind": "deny"}]}}


def agent(world, name="Chief", **more):  # noqa: F811
    world.go("POST", "/consoles", {"name": name, "harness": "claude_code", "project_root": world.project} | more)
    return world.app.state.console_keys.issue(name.lower())[1]


def tools(world, key):  # noqa: F811
    return {tool["name"] for tool in _json(rpc(world, "tools/list", key, path="/mcp/"))["result"]["tools"]}


def create(world, key, **arguments):  # noqa: F811
    result = _json(rpc(world, "tools/call", key, path="/mcp/", name="agent_create",
                       arguments={"name": "Helper", "instructions": "Help."} | arguments))["result"]
    return result.get("structuredContent") or __import__("json").loads(result["content"][0]["text"])


def test_without_the_option_there_is_no_tool(world):  # noqa: F811
    key = agent(world)
    permanent = world.go("POST", "/agents/chief/regenerate-key")["api_key"]
    for credential in (key, permanent):
        assert "agent_create" not in tools(world, credential)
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
    assert "agent_create" in tools(world, key)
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
    key = agent(world, creates_agents=True)
    assert create(world, key, harness="pi")["error"]["code"] == "PERMISSION_DENIED"
    assert create(world, key, harness="codex")["data"]["agent_id"] == "helper"
    assert world.agents()["helper"]["model"] is None
    free = agent(world, "Free", creates_agents=True, permission_mode="auto")
    assert create(world, free, harness="pi")["data"]["agent_id"] == "helper-2"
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


@pytest.mark.parametrize("wrong", [{"permission_mode": "auto"}, {"project_root": "/"}, {"creates_agents": True}])
def test_what_it_cannot_choose_is_ignored_or_refused(world, wrong):  # noqa: F811
    key = agent(world, creates_agents=True)
    create(world, key, **wrong)
    found = world.agents().get("helper")
    assert found is None or (found["permission_mode"], found["project"], found["creates_agents"]) == (None, world.agents()["chief"]["project"], False)
