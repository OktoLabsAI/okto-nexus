"""Who knows the groups of agents: the Administrator and the agents that may create agents. All others do not."""

from __future__ import annotations

import json
import os

import pytest
from test_administrator import _json, rpc, shop, world  # noqa: F401  (fixture)
from test_agent_creates_agents import agent, offered, tools, use  # noqa: F401  (fixture)
from test_agent_creates_agents import create as agent_creates

from okto_nexus.domain.agent_console import ConsoleProfile, system_text

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")
# -- agents that may not create agents -------------------------------------

NAME = "Zebra crossing"
#: Tools that wait, end something or need more than an agent.
SKIPPED = {"event_wait", "message_wait", "handoff_wait", "session_close"}
CREATION = {"agent_options", "agent_create", "agent_update", "agent_group_set"}


def call_every_tool(world, key, me, other):  # noqa: F811
    """Each tool that needs no more than an agent and a project: ``(the names, all that they said)``."""
    known, listed, said = {"agent_id": other, "project_root": world.project}, _json(rpc(world, "tools/list", key, path="/mcp/"))["result"]["tools"], {}
    for tool in listed:
        schema = tool["inputSchema"]
        given = {name: known[name] for name in schema.get("properties", {}) if name in known}
        if tool["name"] not in SKIPPED and set(schema.get("required", ())) <= set(given):
            said[tool["name"]] = json.dumps(_json(rpc(world, "tools/call", key, path="/mcp/", name=tool["name"], arguments=given)))
    hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}}
    said["initialize"] = json.dumps(_json(rpc(world, "initialize", key, path="/mcp/", **hello)))
    assert other in said["agent_list"] and me in said["agent_whoami"]
    return listed, said


def test_an_agent_that_may_not_create_agents_does_not_know_groups(world):  # noqa: F811
    ana = agent(world, "Ana", group=NAME)
    permanent = world.go("POST", "/agents", {"agent_id": "laptop", "group": NAME})["api_key"]
    for key, me, other in ((ana, "ana", "laptop"), (permanent, "laptop", "ana")):
        listed, said = call_every_tool(world, key, me, other)
        assert {"agent_list", "agent_get", "agent_whoami", "capability_list"} <= set(said) and "zebra" not in json.dumps(said).lower()
        assert not CREATION & {tool["name"] for tool in listed}
        assert not [tool["name"] for tool in listed if "group" in tool["inputSchema"].get("properties", {})]
        for tool, arguments in (("agent_group_set", {"agent_ids": [me], "group": "Mine"}), ("agent_options", {}),
                                ("agent_update", {"agent_id": me, "group": "Mine"})):
            refused = use(world, key, tool, **arguments)
            assert refused["error"]["code"] == "PERMISSION_DENIED" and "ebra" not in json.dumps(refused)
    assert {item["group"] for item in world.agents().values()} == {NAME} and world.go("GET", "/agents/laptop")["group"] == NAME


def test_the_other_tools_of_an_agent_that_may_create_agents_stay_as_they_are(world):  # noqa: F811
    key = agent(world, "Ana", creates_agents=True, group=NAME)
    world.go("POST", "/agents", {"agent_id": "laptop", "group": NAME})
    listed, said = call_every_tool(world, key, "ana", "laptop")
    assert CREATION <= {tool["name"] for tool in listed}
    assert {tool for tool, text in said.items() if "zebra" in text.lower()} == {"agent_options"}


def test_over_http_the_key_of_an_agent_shows_no_group(world):  # noqa: F811
    """A connected harness has a permanent key, and the two lists of agents are open to it."""
    hide(world, "hidden", "Secret team")
    permanent = world.go("POST", "/agents", {"agent_id": "laptop", "group": NAME})["api_key"]
    for path in ("/agents", "/agents/hidden", "/agents/laptop"):
        said = world.http.get(f"/api/v1{path}", headers={"x-api-key": permanent}).json()["data"]
        assert {item["group"] for item in said.get("items", [said])} == {None}
    assert {row["agent_id"]: row["group"] for row in world.go("GET", "/agents")["items"]} == {"operator": None, "hidden": "Secret team", "laptop": NAME}


def test_only_such_an_agent_reads_how_to_use_groups():
    for creates in (False, True):
        said = system_text(ConsoleProfile("ana", "w", "claude_code", creates_agents=creates), stateless=False, turn=False, tools=True)
        assert ("agent_group_set" in said) is creates and ("the groups that the person made" in said) is creates
    assert "agent_group_set" not in system_text(ConsoleProfile("ana", "w", "pi", creates_agents=True), stateless=False, turn=False, tools=False)


# -- an agent that may create agents ---------------------------------------


def group_set(world, key, agents, group):  # noqa: F811
    return use(world, key, "agent_group_set", agent_ids=agents, group=group)


def seen(world, key):  # noqa: F811
    """``groups`` of ``agent_options``."""
    return {item["group"]: item["agents"] for item in use(world, key, "agent_options")["data"]["groups"]}


def hide(world, agent_id, group):  # noqa: F811
    """An agent in a group that nobody without the tag can reach."""
    if "team" not in {item["key"] for item in world.go("GET", "/tags")["items"]}:
        world.go("POST", "/tags", {"key": "team"})
        world.go("POST", "/tags/team/values", {"value": "core"})
    agent(world, agent_id.title(), group=group)
    world.go("PUT", f"/agents/{agent_id}/policies", {"globals": [], "inline": {"audience": {"inbound": {"team": ["core"]}}, "governance": []}})


def test_it_reads_its_groups(world):  # noqa: F811
    key = agent(world, creates_agents=True)
    empty = use(world, key, "agent_options")["data"]
    assert empty["groups"] == [] and empty["you"]["group"] is None
    agent(world, "Nova", group="Docs")
    world.go("POST", "/agents", {"agent_id": "laptop", "group": "Docs"})
    world.go("PUT", "/agents/group", {"agents": ["chief"], "group": "Backend"})
    agent_creates(world, key)
    found = use(world, key, "agent_options", harness="codex")["data"]
    assert found["you"]["group"] == "Backend" and [item["group"] for item in found["you_created"]] == ["Backend"]
    assert seen(world, key) == {"Backend": ["chief", "helper"], "Docs": ["nova", "laptop"]}


def test_a_new_agent_starts_in_the_group_of_its_creator(world):  # noqa: F811
    key = agent(world, creates_agents=True, group="Backend")
    assert agent_creates(world, key)["data"]["group"] == "Backend"
    assert agent_creates(world, key, name="Second", group=" New  team ")["data"]["group"] == "New team"
    assert agent_creates(world, key, name="Third", group="")["data"]["group"] is None
    assert agent_creates(world, key, name="Fourth", group="BACKEND")["data"]["group"] == "Backend"
    assert agent_creates(world, key, name="Fifth", group="a\nb")["error"]["code"] == "VALIDATION_ERROR"
    world.go("PUT", "/agents/group", {"agents": ["chief"], "group": None})
    assert agent_creates(world, key, name="Sixth")["data"]["group"] is None
    assert {name: item["group"] for name, item in world.agents().items()} == {
        "chief": None, "helper": "Backend", "second": "New team", "third": None, "fourth": "Backend", "sixth": None}


def test_it_changes_the_group_of_an_agent_that_it_created(world):  # noqa: F811
    key = agent(world, creates_agents=True, group="Backend")
    agent(world, "Nova", group="Docs")
    agent_creates(world, key)
    before = world.agents()["helper"]
    changed = use(world, key, "agent_update", agent_id="helper", group=" Web ")["data"]
    assert changed["group"] == "Web" and "next_step" not in changed
    assert world.agents()["helper"] == before | {"group": "Web"}
    assert use(world, key, "agent_update", agent_id="helper", group="x" * 41, name="Other")["error"]["code"] == "VALIDATION_ERROR"
    # A change of something else does not touch it, also after the person chose another one.
    world.go("PUT", "/agents/group", {"agents": ["helper"], "group": "Docs"})
    assert use(world, key, "agent_update", agent_id="helper", instructions="More.")["data"]["group"] == "Docs"
    both = use(world, key, "agent_update", agent_id="helper", group="", name="Senior")["data"]
    assert both["group"] is None and "next start" in both["next_step"]
    found = world.agents()
    assert (found["helper"]["name"], found["helper"]["group"]) == ("Senior", None)
    for stranger in ("nova", "chief", "nobody"):
        assert use(world, key, "agent_update", agent_id=stranger, group="Mine")["error"]["code"] == "PERMISSION_DENIED"
    assert (found["nova"]["group"], found["chief"]["group"]) == ("Docs", "Backend")


def test_only_the_group_changes_while_the_folder_is_away(world):  # noqa: F811
    key = agent(world, creates_agents=True, group="Backend")
    agent(world, "Nova", group="Docs")
    os.mkdir(f"{world.project}/api")
    agent_creates(world, key, project_root=f"{world.project}/api")
    os.rename(f"{world.project}/api", f"{world.project}/gone")
    changed = use(world, key, "agent_update", agent_id="helper", group="Docs")
    assert changed["data"]["group"] == "Docs" and changed["data"]["project_root"].endswith("/api")
    assert world.agents()["helper"]["group"] == "Docs"
    assert use(world, key, "agent_update", agent_id="nova", group="Mine")["error"]["code"] == "PERMISSION_DENIED"


def test_one_tool_makes_renames_and_dissolves_a_group(world):  # noqa: F811
    key = agent(world, creates_agents=True)
    agent(world, "Nova")
    permanent = world.go("POST", "/agents", {"agent_id": "laptop"})["api_key"]
    agent_creates(world, key)
    before = world.agents()
    everybody = _json(rpc(world, "tools/call", permanent, path="/mcp/", name="agent_list", arguments={}))
    team = ["chief", "helper", "nova", "laptop"]
    assert group_set(world, key, [*team, "nova"], " Back  end ")["data"] == {"agent_ids": team, "group": "Back end"}
    assert seen(world, key) == {"Back end": ["chief", "nova", "laptop", "helper"]}
    assert group_set(world, key, team, "Core")["ok"] and set(seen(world, key)) == {"Core"}
    assert group_set(world, key, ["nova"], "Docs")["ok"] and group_set(world, key, ["nova"], "CORE")["data"]["group"] == "Core"
    assert group_set(world, key, team, "core")["data"]["group"] == "core"  # All of them, so it is another spelling.
    assert group_set(world, key, ["laptop"], None)["data"]["group"] is None
    assert world.go("GET", "/agents/laptop")["group"] is None
    assert group_set(world, key, team, "")["ok"] and seen(world, key) == {}
    assert world.agents() == before  # Nothing else changed.
    after = _json(rpc(world, "tools/call", permanent, path="/mcp/", name="agent_list", arguments={}))
    assert [item | {"last_seen_at": None} for item in after["result"]["structuredContent"]["data"]["agents"]] == [
        item | {"last_seen_at": None} for item in everybody["result"]["structuredContent"]["data"]["agents"]]


@pytest.mark.parametrize("bad, code", [("nobody", "NOT_FOUND"), ("hidden", "NOT_FOUND"), ("administrator", "NOT_FOUND"), ("", "NOT_FOUND"),
                                       ("operator", "VALIDATION_ERROR")])
def test_it_changes_all_the_agents_or_none(world, bad, code):  # noqa: F811
    key = agent(world, creates_agents=True, group="Web")
    agent_creates(world, key)
    hide(world, "hidden", "Secret")
    for agents in ([bad], [bad, "chief", "helper"], ["chief", "helper", bad]):
        for group in ("Docs", ""):
            assert group_set(world, key, agents, group)["error"]["code"] == code
    assert {name: item["group"] for name, item in world.agents().items()} == {"chief": "Web", "helper": "Web", "hidden": "Secret"}


def test_the_list_of_the_tool_has_1_to_50_agents_and_always_says_the_group(world):  # noqa: F811
    key = agent(world, creates_agents=True)
    names = [f"a{number}" for number in range(50)]
    with world.deps.connection_factory.unit_of_work() as uow:
        for name in names:
            world.deps.repos.agents.upsert(uow, agent_id=name)
    for arguments in ({"agent_ids": [], "group": "Web"}, {"agent_ids": [*names, "chief"], "group": "Web"}, {"agent_ids": names},
                      {"group": "Web"}):
        assert _json(rpc(world, "tools/call", key, path="/mcp/", name="agent_group_set", arguments=arguments))["result"]["isError"]
    for wrong in ("x" * 41, "a\nb", "a\x1bb", "a\u202eb", "\u200b"):
        assert group_set(world, key, names, wrong)["error"]["code"] == "VALIDATION_ERROR"
    assert seen(world, key) == {}
    assert group_set(world, key, names, "Web")["ok"] and seen(world, key) == {"Web": names}


def test_it_does_not_change_the_name_of_a_group_that_it_does_not_see(world):  # noqa: F811
    """Also when it is the older agent and has more agents."""
    key = agent(world, creates_agents=True)
    agent_creates(world, key, group="")
    hide(world, "hidden", "Payments EU")
    for name in ("pAYMENTS eu", "PAYMENTS EU", "payments eu"):
        assert group_set(world, key, ["chief", "helper"], name)["data"]["group"] == name and set(seen(world, key)) == {name}
        assert {row["group"] for row in world.go("GET", "/agents")["items"] if row["agent_id"] != "operator"} == {"Payments EU"}
    # The person gives the whole group another spelling.
    world.go("PUT", "/agents/group", {"agents": ["hidden", "chief", "helper"], "group": "payments EU"})
    assert {item["group"] for item in world.agents().values()} == {"payments EU"}


def test_it_cannot_find_out_that_other_agents_or_groups_exist(world):  # noqa: F811
    key = agent(world, creates_agents=True)
    hide(world, "hidden", "Secret team")
    agent(world, "Nova", group="Docs")
    agent_creates(world, key)
    told = use(world, key, "agent_options")["data"]
    assert told["groups"] == [{"group": "Docs", "agents": ["nova"]}] and "ecret" not in json.dumps(told) and "hidden" not in json.dumps(told)
    there, nowhere = (group_set(world, key, ["chief", name], "Web") for name in ("hidden", "nobody"))
    assert json.dumps(there).replace("hidden", "nobody") == json.dumps(nowhere)
    # The name of a group that it does not see gets no other spelling, in no tool.
    other = "SECRET TEAM"
    assert group_set(world, key, ["chief"], other)["data"]["group"] == other
    assert use(world, key, "agent_update", agent_id="helper", group=other)["data"]["group"] == other
    assert agent_creates(world, key, name="Second", group=other)["data"]["group"] == other
    assert agent_creates(world, key, name="Third")["data"]["group"] == other
    assert seen(world, key) == {"Docs": ["nova"], other: ["chief", "helper", "second", "third"]}
    # For the person it is one group with one name, in every answer.
    team = {"chief", "helper", "second", "third", "hidden"}
    spelled = {row["group"] for row in world.go("GET", "/agents")["items"] if row["agent_id"] in team}
    assert len(spelled) == 1 and {world.agents()[name]["group"] for name in team} == spelled
    assert {world.go("GET", f"/agents/{name}")["group"] for name in team} == spelled
    assert world.go("PATCH", "/agents/hidden", {"role": "x"})["group"] in spelled
    # It takes its team out. The other agent stays, and nobody tells it.
    assert group_set(world, key, sorted(team - {"hidden"}), "")["ok"] and seen(world, key) == {"Docs": ["nova"]}
    assert world.agents()["hidden"]["group"] == "Secret team"
    # Now it may reach it.
    world.go("PUT", "/agents/hidden/policies", {"globals": [], "inline": None})
    assert seen(world, key) == {"Docs": ["nova"], "Secret team": ["hidden"]} and group_set(world, key, ["hidden"], "Docs")["ok"]


def test_an_agent_that_it_created_stays_known_without_a_way_to_it(world):  # noqa: F811
    key = agent(world, creates_agents=True, group="Web")
    agent_creates(world, key)
    hide(world, "other", None)
    definition = {"harness": "claude_code", "project_root": world.project, "permission_mode": "auto"}
    world.go("PUT", "/consoles/helper/profile", definition)  # More freedom: only the person changes its definition now.
    world.go("PUT", "/agents/helper/policies", {"globals": [], "inline": {"audience": {"inbound": {"team": ["core"]}}, "governance": []}})
    assert "helper" not in json.dumps(use(world, key, "agent_list"))
    before = world.agents()["helper"]
    assert seen(world, key) == {"Web": ["chief", "helper"]} and group_set(world, key, ["helper"], "Docs")["ok"]
    assert world.agents()["helper"] == before | {"group": "Docs"}
    assert use(world, key, "agent_update", agent_id="helper", group="Mine")["error"]["code"] == "PERMISSION_DENIED"
    with world.deps.connection_factory.unit_of_work() as uow:  # The person removed it, and the history still needs it.
        uow.connection.execute("UPDATE agents SET deleted_at = '2027-01-01' WHERE agent_id = 'helper'")
    assert group_set(world, key, ["helper", "chief"], "Web")["error"]["code"] == "NOT_FOUND" and seen(world, key) == {"Web": ["chief"]}


def test_without_the_permission_the_tools_are_gone_at_once(world):  # noqa: F811
    key = agent(world, creates_agents=True, group="Web")
    agent_creates(world, key)
    assert CREATION <= tools(world, key)
    definition = {"harness": "claude_code", "project_root": world.project}
    world.go("PUT", "/consoles/chief/profile", definition)
    assert not CREATION & tools(world, key)
    for agents in (["chief"], ["helper"], ["nobody"]):
        assert group_set(world, key, agents, "Docs")["error"]["code"] == "PERMISSION_DENIED"
    assert {item["group"] for item in world.agents().values()} == {"Web"}
    world.go("PUT", "/consoles/chief/profile", definition | {"creates_agents": True})
    assert group_set(world, key, ["helper"], "Docs")["ok"]
    world.go("PATCH", "/agents/chief", {"is_active": False})
    assert rpc(world, "tools/call", key, path="/mcp/", name="agent_group_set", arguments={"agent_ids": ["helper"], "group": "No"}).status_code == 401
    assert world.agents()["helper"]["group"] == "Docs"


# -- the Administrator -----------------------------------------------------


def test_the_administrator_reads_and_sets_it_without_a_question(world, tmp_path):  # noqa: F811
    world.go("POST", "/agents", {"agent_id": "laptop"})
    made = world.ask(shop(world, group=" Back  end "))
    assert made["actions"][0]["state"] == "done" and {"name": "Group", "value": "Back end"} in made["actions"][0]["details"]
    (tmp_path / "shop").rename(tmp_path / "away")  # A group needs no folder.
    done = world.ask(("agent_update", {"agent_id": "laptop", "group": "BACK END"}), ("agent_update", {"agent_id": "shop", "group": "Web"}),
                     ("agents_list", {}), ("agent_update", {"agent_id": "shop", "group": None}), ("agent_get", {"agent_id": "shop"}))
    assert [action["state"] for action in done["actions"]] == ["done"] * 3 and not any(action["reason"] for action in done["actions"])
    assert done["actions"][2]["details"] == [{"name": "Group", "value": "nothing"}]
    _, _, listed, _, one = world.harness.results
    assert {row["agent_id"]: row["group"] for row in listed["agents"]} == {"laptop": "Back end", "shop": "Web"} and one["group"] is None
    (tmp_path / "away").rename(tmp_path / "shop")
    both = world.ask(("agent_update", {"agent_id": "shop", "name": "Store", "group": "Web"}), ("agent_update", {"agent_id": "laptop", "name": "Mac", "group": None}))
    assert [action["state"] for action in both["actions"]] == ["done"] * 2
    assert (world.agents()["shop"]["name"], world.agents()["shop"]["group"]) == ("Store", "Web")
    assert world.go("GET", "/agents/laptop")["group"] is None
    world.ask(("agent_update", {"agent_id": "shop", "color": "#22c55e"}), ("agent_update", {"agent_id": "operator", "group": "Web"}))
    assert world.agents()["shop"]["group"] == "Web" and world.go("GET", "/agents/operator")["group"] is None


def test_the_administrator_changes_several_agents_with_one_change(world):  # noqa: F811
    for name in ("Atlas", "Nova", "Shop"):
        agent(world, name)
    world.go("POST", "/agents", {"agent_id": "laptop"})

    def change(agents, group):
        return "agent_group_set", {"agent_ids": agents, "group": group}

    message = world.ask(change(["atlas", "nova", "atlas"], "Backend"), change(["shop"], "backend"), change(["atlas", "nova", "shop"], " Core  team "),
                        change(["shop", "laptop"], "Web"), change(["shop"], None), change(["laptop"], "CORE TEAM"), change(["atlas", "shop"], None),
                        change(["nova", "laptop"], "core team"), change(["nova", "laptop"], ""))
    assert [(item["title"], item["details"][0]["value"]) for item in message["actions"]] == [
        ("Put 2 agents in the group “Backend”", "Atlas, Nova"), ("Put “Shop” in the group “Backend”", "Shop"),
        ("Rename the group “Backend” to “Core team”", "Atlas, Nova, Shop"), ("Put 2 agents in the group “Web”", "Shop, laptop"),
        ("Take “Shop” out of its group", "Shop"), ("Put “laptop” in the group “Core team”", "laptop"),
        ("Take 2 agents out of their groups", "Atlas, Shop"), ("Rename the group “Core team” to “core team”", "Nova, laptop"),
        ("Remove the group “core team”", "Nova, laptop")]
    assert {item["state"] for item in message["actions"]} == {"done"} and not any(item["reason"] for item in message["actions"])
    assert {row["group"] for row in world.go("GET", "/agents")["items"]} == {None}


def test_a_wrong_group_of_the_administrator_changes_nothing(world):  # noqa: F811
    agent(world, "Atlas", group="Backend")
    for bad in ({"agent_ids": ["atlas", "nobody"], "group": "Web"}, {"agent_ids": ["atlas", "operator"], "group": "Web"},
                {"agent_ids": ["atlas", "administrator"], "group": "Web"}, {"agent_ids": [], "group": "Web"}, {"agent_ids": ["atlas"]},
                {"agent_ids": ["atlas"], "group": "a\nb"}, {"agent_ids": ["atlas"], "group": "x" * 41}, {"agent_ids": ["atlas"], "group": "\u202eb"}):
        message = world.ask(("agent_group_set", bad))
        assert "error" in world.harness.results[0] and not [item for item in message["actions"] if item["state"] != "failed"], bad
    assert world.agents()["atlas"]["group"] == "Backend"


def test_the_administrator_knows_what_a_group_is(world):  # noqa: F811
    world.ask()
    text = world.harness.seen[0][0].system
    line = next(line for line in text.splitlines() if line.startswith("- Group: "))
    assert "no effect on who reaches whom" in line and "tags and audiences" in line and "agent_group_set" in line
    assert "also those of groups" in text


def test_it_survives_another_harness(world):  # noqa: F811
    world.go("POST", "/consoles", {"name": "Shop", "harness": "claude_code", "project_root": world.project, "group": "Web"})
    world.go("PUT", "/consoles/shop/profile", {"harness": "codex", "project_root": world.project})
    assert (world.agents()["shop"]["harness"], world.agents()["shop"]["group"]) == ("codex", "Web")
    world.ask(("agent_update", {"agent_id": "shop", "harness": "claude_code"}))
    assert (world.agents()["shop"]["harness"], world.agents()["shop"]["group"]) == ("claude_code", "Web")
