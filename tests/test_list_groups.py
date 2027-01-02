"""The group of an agent: a name that puts agents together in the lists of the person, and has no other effect."""

from __future__ import annotations

import shutil
import unicodedata

import pytest
from fastapi.testclient import TestClient
from test_agent_console import (  # noqa: F401  (fixture)
    create,
    item,
    posix_only,
    read_until,
    say,
    setup,
    stream,
)
from test_reset_ends_work import reset

from okto_nexus.adapters.outbound.sqlite.connection import ConnectionFactory
from okto_nexus.adapters.outbound.sqlite.execution_agent_revisions import (
    current_agent_revisions,
)
from okto_nexus.adapters.outbound.sqlite.identity_repo import SqliteAgentRepo
from okto_nexus.adapters.outbound.sqlite.migrations import (
    MigrationRunner,
    _default_migrations_dir,
)
from okto_nexus.application.execution_binding_proposals import _agent_guard
from okto_nexus.config import NexusConfig
from okto_nexus.domain.list_groups import group_key, group_name
from okto_nexus.errors import OktoNexusError

SET = "/api/v1/agents/group"


def groups(client):
    """The two lists must say the same."""
    every = {row["agent_id"]: row["group"] for row in client.get("/api/v1/agents").json()["data"]["items"]}
    for row in client.get("/api/v1/consoles").json()["data"]["items"]:
        assert row["group"] == every[row["agent_id"]]
    assert every.pop("operator") is None
    return every


def connected(client, *names, **more):
    for name in names:
        assert client.post("/api/v1/agents", json={"agent_id": name} | more).status_code == 200


def put(client, agents, group, status=200):
    answer = client.put(SET, json={"agents": agents, "group": group})
    assert answer.status_code == status, answer.text
    return answer.json().get("data" if status == 200 else "error")


# -- the name --------------------------------------------------------------


@pytest.mark.parametrize("given, kept", [
    ("Backend", "Backend"), ("  Back   end ", "Back end"), ("Back\u00a0\u2003end", "Back end"), ("x" * 40, "x" * 40),
    (" " * 30 + "x" * 40 + " " * 30, "x" * 40), ("Backend\n", "Backend"), (None, None), ("", None), ("  \n ", None),
    ("Revisa\u0303o", "Revis\u00e3o"), ("e\u0301" * 40, "\u00e9" * 40), ("Команда", "Команда"), ("チーム", "チーム"), ("فريق", "فريق"),
    ("👩\u200d💻 Web", "👩\u200d💻 Web"), ("❤\ufe0f Web", "❤\ufe0f Web"), ("می\u200cخواهم", "می\u200cخواهم"), ("<b>&\"'", "<b>&\"'")])
def test_a_name_has_one_form(given, kept):
    assert group_name(given) == kept


@pytest.mark.parametrize("bad", [
    "x" * 41, "a\nb", "a\r\nb", "a\tb", "a\x00b", "\x00", "a\x1bb", "a\x7fb", "a\x85b", "a\u2028b", "a\u2029b", "a\u202eb", "a\u2066b",
    "\ud800", "\u200b", " \u200d ", "\u3164", "\u115f \u1160", "\uffa0", "\u2800\u2800", "\u034f", "\ufe0f", "\u180b", "\U000e0100", "Back\u200bend", "\ufeffBackend", "Back\u00adend", "a\U000e0041b"])
def test_a_name_is_one_line_that_the_person_can_see(bad):
    with pytest.raises(OktoNexusError) as refused:
        group_name(bad)
    assert refused.value.code == "VALIDATION_ERROR"


def test_the_same_name_in_other_letters_is_the_same_group():
    for one, two in (("Backend", "bACKEND"), ("ÉQUIPE", unicodedata.normalize("NFD", "équipe")), ("Straße", "STRASSE"), ("КОМАНДА", "команда")):
        assert group_key(one) == group_key(two)
    assert len({group_key(name) for name in ("Backend", "Back end", "Back-end", "Bäckend")}) == 4


def test_what_nobody_can_see_makes_no_other_group(setup):  # noqa: F811
    client, _, _ = setup
    connected(client, "a", group="Backend")
    connected(client, "b")
    for unseen in "\u034f\u115f\u1160\u17b4\u180b\u200c\u200d\u2800\u3164\ufe0e\ufe0f\uffa0\U000e0100":
        for name in (f"Back{unseen}end", f"backend{unseen}", f"{unseen} Backend"):
            assert put(client, ["b"], name)["group"] == "Backend", ascii(name)
    assert group_key("می\u200cخواهم") == group_key("میخواهم") and group_key("Back \u200d end") == group_key("Back end")


# -- the lists and the forms -----------------------------------------------


def test_an_agent_has_no_group_or_one(setup):  # noqa: F811
    client, _, project = setup
    create(client, project)
    assert groups(client) == {"code-reviewer": None}
    create(client, project, name="Ana", group=" Back  end ")
    connected(client, "laptop", group="Web")
    assert groups(client) == {"code-reviewer": None, "ana": "Back end", "laptop": "Web"}
    definition = {"harness": "claude_code", "project_root": str(project)}
    assert client.put("/api/v1/consoles/ana/profile", json=definition | {"group": "Web"}).status_code == 200
    changed = client.patch("/api/v1/agents/laptop", json={"group": "Docs"}).json()["data"]
    assert (changed["group"], changed["sessions_contained"]) == ("Docs", 0)
    assert client.get("/api/v1/agents/laptop").json()["data"]["group"] == "Docs"
    assert groups(client) == {"code-reviewer": None, "ana": "Web", "laptop": "Docs"}


@pytest.mark.parametrize("nothing", [None, "", "  "])
def test_null_and_an_empty_text_remove_it(setup, nothing):  # noqa: F811
    client, _, project = setup
    create(client, project, group="Web")
    connected(client, "laptop", group="Web")
    definition = {"harness": "claude_code", "project_root": str(project)}
    assert client.put("/api/v1/consoles/code-reviewer/profile", json=definition | {"group": nothing}).status_code == 200
    assert client.patch("/api/v1/agents/laptop", json={"group": nothing}).json()["data"]["group"] is None
    create(client, project, name="New", group=nothing)
    assert set(groups(client).values()) == {None}


def test_a_client_that_does_not_know_the_field_does_not_remove_it(setup):  # noqa: F811
    client, _, project = setup
    create(client, project, group="Web")
    connected(client, "laptop", group="Web")
    definition = {"harness": "claude_code", "project_root": str(project), "name": "Ana", "color": "#22c55e", "instructions": "New."}
    assert client.put("/api/v1/consoles/code-reviewer/profile", json=definition).status_code == 200
    for agent_id in ("code-reviewer", "laptop"):
        for body in ({"role": "lead", "metadata": {"display_name": "Ana"}, "color": None}, {"is_active": False}, {"is_active": True}):
            assert client.patch(f"/api/v1/agents/{agent_id}", json=body).json()["data"]["group"] == "Web"
        assert client.post(f"/api/v1/agents/{agent_id}/regenerate-key").status_code == 200
    assert groups(client) == {"code-reviewer": "Web", "laptop": "Web"}


def test_a_wrong_name_changes_nothing(setup):  # noqa: F811
    client, _, project = setup
    create(client, project, group="Web")
    connected(client, "laptop", group="Web")
    definition = {"harness": "claude_code", "project_root": str(project), "name": "Other"}
    for bad in ("x" * 41, "a\nb", "a\x00b", 7):
        assert create(client, project, name="New", group=bad).status_code == 422
        assert client.post("/api/v1/agents", json={"agent_id": "new", "group": bad}).status_code == 422
        assert client.put("/api/v1/consoles/code-reviewer/profile", json=definition | {"group": bad}).status_code == 422
        assert client.patch("/api/v1/agents/laptop", json={"role": "lead", "group": bad}).status_code == 422
        put(client, ["laptop"], bad, 422)
    # Half of a character is no text. It must not become an error of the database.
    half = client.put(SET, content=b'{"agents":["laptop"],"group":"\\ud800"}', headers={"content-type": "application/json"})
    assert half.status_code == 422
    assert groups(client) == {"code-reviewer": "Web", "laptop": "Web"}
    assert item(client)["name"] == "Code Reviewer" and client.get("/api/v1/agents/laptop").json()["data"]["role"] is None


# -- one call for several agents -------------------------------------------


def test_one_call_makes_renames_moves_and_dissolves(setup):  # noqa: F811
    client, _, project = setup
    create(client, project)
    connected(client, "a", "b", "c")
    assert put(client, ["code-reviewer", "a", "a"], " Back  end ") == {"agents": ["code-reviewer", "a"], "group": "Back end"}
    assert groups(client) == {"code-reviewer": "Back end", "a": "Back end", "b": None, "c": None}
    put(client, ["code-reviewer", "a"], "Core")  # Another name.
    put(client, ["a", "b"], "Web")  # One moves and one is new.
    assert groups(client) == {"code-reviewer": "Core", "a": "Web", "b": "Web", "c": None}
    put(client, ["a", "b", "c"], None)
    put(client, ["code-reviewer"], "")
    assert set(groups(client).values()) == {None}


def test_the_spelling_of_the_group_that_exists_stays(setup):  # noqa: F811
    client, _, project = setup
    connected(client, "a", "b", group="Équipe")
    other = unicodedata.normalize("NFD", "ÉQUIPE")
    assert client.patch("/api/v1/agents/a", json={"group": other}).json()["data"]["group"] == "Équipe"
    create(client, project, group=other)
    connected(client, "c")
    assert put(client, ["a", "c"], other)["group"] == "Équipe"
    assert set(groups(client).values()) == {"Équipe"}
    # All its agents come along, so the person gives the group another spelling.
    assert put(client, list(groups(client)), "ÉQUIPE")["group"] == "ÉQUIPE"
    assert set(groups(client).values()) == {"ÉQUIPE"}


def test_a_removed_agent_leaves_no_group_behind(setup):  # noqa: F811
    client, deps, _ = setup
    connected(client, "a", "b", group="Web")
    with deps.connection_factory.unit_of_work() as uow:  # Like one that the history still needs.
        uow.connection.execute("UPDATE agents SET deleted_at = '2027-01-01' WHERE agent_id = 'a'")
    client.delete("/api/v1/agents/b")
    connected(client, "c", group="WEB")
    assert groups(client) == {"c": "WEB"}
    put(client, ["c", "a"], "Docs", 404)
    assert groups(client) == {"c": "WEB"}


@pytest.mark.parametrize("bad, status", [("nobody", 404), ("administrator", 404), ("", 404), ("operator", 422), (" Operator", 422)])
def test_one_wrong_agent_in_the_list_changes_nothing(setup, bad, status):  # noqa: F811
    client, _, _ = setup
    connected(client, "a", "b", group="Web")
    for agents in ([bad], [bad, "a", "b"], ["a", "b", bad]):
        for group in ("Docs", None):
            put(client, agents, group, status)
    assert groups(client) == {"a": "Web", "b": "Web"}


def test_the_person_has_no_group(setup):  # noqa: F811
    client, _, project = setup
    assert client.patch("/api/v1/agents/operator", json={"role": "x", "group": "Web"}).status_code == 422
    body = {"harness": "claude_code", "project_root": str(project), "group": "Web"}
    assert client.put("/api/v1/consoles/operator/profile", json=body).status_code == 404
    found = client.get("/api/v1/agents/operator").json()["data"]
    assert found["group"] is None and found["role"] != "x"


def test_the_list_has_1_to_200_agents_and_always_says_the_group(setup):  # noqa: F811
    client, deps, _ = setup
    names = [f"a{number}" for number in range(201)]
    with deps.connection_factory.unit_of_work() as uow:
        for name in names:
            deps.repos.agents.upsert(uow, agent_id=name)
    put(client, [], "Web", 422)
    put(client, names, "Web", 422)
    for body in ({"agents": ["a1"]}, {"group": "Web"}, {"agents": "a1", "group": "Web"}, {"agents": [None], "group": "Web"}):
        assert client.put(SET, json=body).status_code == 422
    assert set(groups(client).values()) == {None}
    put(client, names[:200], "Web")
    assert [name for name, group in groups(client).items() if group is None] == ["a200"]


def test_an_agent_with_the_name_group_is_an_agent_like_the_others(setup):  # noqa: F811
    client, _, _ = setup
    connected(client, "group")
    assert client.patch(SET, json={"group": "Web"}).json()["data"]["agent_id"] == "group"
    assert put(client, ["group"], "Docs") and groups(client) == {"group": "Docs"}


# -- who may do it ---------------------------------------------------------


def test_from_another_machine_it_has_the_rule_of_the_color(setup):  # noqa: F811
    client, deps, project = setup
    create(client, project)
    key = client.post("/api/v1/agents", json={"agent_id": "laptop"}).json()["data"]["api_key"]
    account = {"username": "ana", "password": "a-long-password-1"}
    assert client.post("/api/v1/operator-auth/account", json=account, headers={"x-nexus-ui": "1"}).status_code == 200
    there = TestClient(client.app, base_url="https://nexus.example", client=("10.0.0.9", 50000))
    ui = {"x-nexus-ui": "1", "origin": "https://nexus.example"}
    one, many = "/api/v1/agents/code-reviewer", {"agents": ["code-reviewer", "laptop"], "group": "Web"}

    def both(headers):
        """A change of one agent and the call for several ones get the same answer."""
        first, second = there.patch(one, json={"color": "#0ea5e9"}, headers=headers), there.put(SET, json=many, headers=headers)
        assert first.status_code == second.status_code, (first.text, second.text)
        return first.status_code

    assert both(ui) in (401, 403)  # Only this computer opens the dashboard.
    deps.config.dashboard_local_only = False
    assert both(ui) == 401 and both({"x-api-key": key}) == 403  # Nobody, and an agent with its key.
    assert set(groups(client).values()) == {None}
    assert there.post("/api/v1/operator-auth/login", json=account, headers=ui).status_code == 200
    assert both({"origin": "https://other.example"}) in (401, 403)
    assert set(groups(client).values()) == {None}
    assert both(ui) == 200 and set(groups(client).values()) == {"Web"}
    # The terminals of this Nexus stay closed there, and the lists still show the groups.
    listing = there.get("/api/v1/consoles").json()["data"]
    assert listing["allowed"] is False and listing["items"][0]["group"] == "Web"


# -- no other effect --------------------------------------------------------


@posix_only
def test_the_harness_does_not_hear_it(setup):  # noqa: F811
    client, _, project = setup
    create(client, project, group="Zebra crossing")
    client.post("/api/v1/consoles/code-reviewer/open", json={})
    with stream(client) as ws:
        seen = read_until(ws, "READY")
        say(ws, "hello")
        seen = read_until(ws, "SAID hello", seen)
    assert "Be brief." in seen and "zebra" not in seen.lower()


def test_it_changes_no_guard_no_revision_and_no_guardrail(setup):  # noqa: F811
    client, deps, _ = setup
    connected(client, "a", "b")

    def state():
        with deps.connection_factory.unit_of_work(write=False) as uow:
            conn = uow.connection
            return (_agent_guard(conn, "a"), [tuple(row) for row in conn.execute("SELECT * FROM attention_operation_epochs WHERE source_type = 'authority_agents' ORDER BY 2")],
                    [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] for table in ("agent_groups", "agent_group_members", "tag_keys", "events")],
                    current_agent_revisions(deps.connection_factory, agent_id="a", uow=uow, persist=False)[1])

    before = state()
    put(client, ["a", "b"], "Web")
    client.patch("/api/v1/agents/a", json={"group": "Docs"})
    assert state() == before
    # A group of guardrails is another thing, also with the same name.
    made = client.post("/api/v1/guardrails/groups", json={"name": "Docs"}).json()["data"]
    client.post(f"/api/v1/guardrails/groups/{made['group_id']}/members", json={"agent_id": "b"})
    client.delete(f"/api/v1/guardrails/groups/{made['group_id']}")
    assert groups(client) == {"a": "Docs", "b": "Web"}


# -- it stays --------------------------------------------------------------


@posix_only
def test_a_reset_that_keeps_the_agents_keeps_it(setup):  # noqa: F811
    client, _, project = setup
    create(client, project, group="Web", color="#22c55e")
    connected(client, "laptop", group="Docs")
    reset(client, True)
    assert groups(client) == {"code-reviewer": "Web", "laptop": "Docs"} and item(client)["color"] == "#22c55e"
    reset(client, False)
    create(client, project)
    assert groups(client) == {"code-reviewer": None}


def test_a_database_of_0_7_1_gets_the_column(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    for path in _default_migrations_dir().glob("*.sql"):
        if int(path.name.split("_", 1)[0]) <= 202:
            shutil.copy2(path, old / path.name)
    factory, agents = ConnectionFactory(NexusConfig(home_dir=tmp_path / "home")), SqliteAgentRepo()
    MigrationRunner(factory, old).apply()
    with factory.unit_of_work() as uow:
        uow.connection.execute("INSERT INTO agents(agent_id, created_at, color) VALUES ('ana', '2027-01-01', '#22c55e')")
    runner = MigrationRunner(factory)
    assert 204 in runner.apply() and runner.apply() == []
    with factory.unit_of_work() as uow:
        before = agents.groups(uow)
        agents.set_group(uow, agent_ids=["ana"], group="Web")
        assert (before, agents.groups(uow), agents.get(uow, "ana").color) == ({}, {"ana": "Web"}, "#22c55e")
