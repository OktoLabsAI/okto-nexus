"""The start page reads who talks with whom, and which work moves."""

from __future__ import annotations

from test_agent_console_answers import World, world  # noqa: F401


def snapshot(client):
    answer = client.get("/api/v1/team")
    assert answer.status_code == 200, answer.text
    return answer.json()["data"]


def test_the_team_page_shows_exchanges_between_agents_and_their_work(world):  # noqa: F811
    with world.client() as client:
        assert snapshot(client)["exchanges"] == snapshot(client)["links"] == []
        for agent in ("ana", "ben", "cleo"):
            client.post("/api/v1/agents", json={"agent_id": agent})
        world.send("ana", "ben", "Is the port free?")
        world.send("ana", "ben", "And the other one?")
        world.send("operator", "cleo", "Only for Cleo")
        world.send("cleo", "operator", "Only for you")
        project = {"project_root": str(world.project)}
        first = world.handoffs.handoff_create(**project, from_agent_id="ana", payload="Review the cart\nin detail", visibility="private",
                                              target={"strategy": "direct", "agent_id": "cleo"})["handoff_id"]
        world.handoffs.handoff_create(**project, from_agent_id="operator", payload={"title": "Write the notes"}, visibility="public",
                                      target={"strategy": "broadcast"})
        seen = snapshot(client)
        links = {(link["from"], link["to"]): link["count"] for link in seen["links"]}
        assert links[("ana", "ben")] == 2 and links[("cleo", "operator")] == 1
        # What the person wrote or received is in Conversations.
        said = [row for row in seen["exchanges"] if not row.get("handoff")]
        assert [(row["from_agent_id"], row["preview"]) for row in said] == [("ana", "And the other one?"), ("ana", "Is the port free?")]
        assert [row["handoff"]["text"] for row in seen["exchanges"] if row.get("handoff")] == ["Review the cart\nin detail"]
        work = {row["text"]: row for row in seen["work"]["active"]}
        assert set(work) == {"Review the cart\nin detail", "Write the notes"} and seen["work"]["active_total"] == 2
        assert (work["Review the cart\nin detail"]["from"], work["Review the cart\nin detail"]["to"]) == ("ana", "cleo")
        assert work["Write the notes"]["to"] is None and work["Write the notes"]["status"] == "OPEN"

        world.handoffs.handoff_claim(**project, handoff_id=first, agent_id="cleo")
        assert {row["status"] for row in snapshot(client)["work"]["active"]} == {"OPEN", "CLAIMED"}
        world.handoffs.handoff_complete(**project, handoff_id=first, agent_id="cleo", result="Fine")
        after = snapshot(client)["work"]
        assert after["active_total"] == 1 and after["completed"] == 1
        assert [(row["text"], row["status"]) for row in after["ended"]] == [("Review the cart\nin detail", "COMPLETED")]


def test_exchanges_of_the_same_instant_keep_their_order(world):  # noqa: F811
    with world.client() as client:
        for agent in ("ana", "ben"):
            client.post("/api/v1/agents", json={"agent_id": agent})
        said = [f"Line {number}" for number in range(6)]
        for text in said:
            world.send("ana", "ben", text)
        with world.deps.connection_factory.unit_of_work() as uow:
            for table in ("messages", "message_deliveries"):
                uow.connection.execute(f"UPDATE {table} SET created_at = (SELECT max(created_at) FROM messages)")
        assert [row["preview"] for row in snapshot(client)["exchanges"]] == said[::-1]


def test_a_handoff_in_plain_text_keeps_its_words(world):  # noqa: F811
    with world.client() as client:
        client.post("/api/v1/agents", json={"agent_id": "ana"})
        world.handoffs.handoff_create(project_root=str(world.project), from_agent_id="operator", payload="Review the cart", visibility="private",
                                      target={"strategy": "direct", "agent_id": "ana"})
        assert client.get("/api/v1/handoffs").json()["data"]["items"][0]["payload"] == "Review the cart"


def test_a_notice_for_the_person_has_the_words_of_the_work(world):  # noqa: F811
    with world.client() as client:
        client.post("/api/v1/agents", json={"agent_id": "ana"})
        world.handoffs.handoff_create(project_root=str(world.project), from_agent_id="ana", payload="Check the links", visibility="private",
                                      target={"strategy": "direct", "agent_id": "operator"})
        world.send("ana", "operator", "Hello")
        items = client.get("/api/v1/operator/unread-count").json()["data"]["items"]
        assert [(row["preview"][:5], row.get("handoff")) for row in items if not row.get("handoff")] == [("Hello", None)]
        assert [row["handoff"] for row in items if row.get("handoff")] == [{"kind": "handoff.directed", "text": "Check the links"}]
