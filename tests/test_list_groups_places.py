"""The groups of agents from a phone, and of an agent that moves to another computer."""

from __future__ import annotations

import asyncio
import os

import pytest
from test_agent_console_answers import item, world  # noqa: F401  (fixture)
from test_console_machines import joined, lan  # noqa: F401  (fixture)

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


def test_a_phone_reads_and_changes_groups(world):  # noqa: F811
    pytest.importorskip("cryptography")
    from phone_world import Nexus

    with Nexus(world) as nexus:
        agents = [world.agent(nexus.here, name) for name in ("Reviewer", "Writer")]
        body = {"agents": agents, "group": " Back  end "}

        async def go():
            phone = await nexus.connect()
            line = await phone.line()
            made = await phone.command("PUT", "/agents/group", body, line=line)
            assert made.status == 200 and made.json["data"]["group"] == "Back end", made.body
            for path in ("/agents", "/consoles"):
                rows = (await phone.get("/api/v1" + path, line=line)).json["data"]["items"]
                assert {row["agent_id"]: row["group"] for row in rows if row["agent_id"] in agents} == dict.fromkeys(agents, "Back end")
            for wrong, status in (({"agents": [*agents, "ghost"], "group": None}, 404), ({"agents": ["operator"], "group": "Web"}, 422),
                                  ({"agents": agents, "group": "a\nb"}, 422), ({"agents": agents}, 422)):
                assert (await phone.command("PUT", "/agents/group", wrong, line=line)).status == status
            assert (await phone.command("PATCH", "/agents/group", {"group": None}, line=line)).status == 404
            definition = {"harness": "claude_code", "project_root": str(world.project), "answers_messages": True}
            for more in ({}, {"group": "Web"}):
                assert (await phone.command("PUT", f"/consoles/{agents[0]}/profile", definition | more, line=line)).status == 200
                assert item(nexus.here, agents[0])["group"] == more.get("group", "Back end")
            line.close()

        asyncio.run(go())
        assert item(nexus.here, agents[1])["group"] == "Back end"


def test_it_survives_a_move_to_another_computer(lan):  # noqa: F811
    with lan.client() as client:
        _, machine_id = joined(lan, client)
        agent = lan.agent(client, "Local", group="Web")
        there = {"harness": "claude_code", "project_root": str(lan.root / "there"), "machine_id": machine_id}
        assert client.put(f"/api/v1/consoles/{agent}/profile", json=there).status_code == 200
        row = item(client, agent)
        assert (row["machine"]["id"], row["group"]) == (machine_id, "Web")
        # A wrong name is refused before the terminal of the old place ends.
        back = {"harness": "claude_code", "project_root": str(lan.project), "group": "a\nb"}
        client.post(f"/api/v1/consoles/{agent}/open", json={})
        assert client.put(f"/api/v1/consoles/{agent}/profile", json=back).status_code == 422
        row = item(client, agent)
        assert (row["machine"]["id"], row["group"]) == (machine_id, "Web") and row["open_conversation"]
