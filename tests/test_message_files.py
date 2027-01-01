"""Files that the person sends with a message, up to the harness that reads them."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from console_harness import harness_arguments
from test_agent_console_answers import World, item, opened, received, world  # noqa: F401

from okto_nexus.adapters.inbound.mcp.tools.artifacts import build_service as build_files
from okto_nexus.domain.agent_console import (
    ConsoleProfile,
    ConsoleTurn,
    handoff_prompt,
    live_prompt,
    turn_prompt,
)
from okto_nexus.domain.message_files import MessageFile, files_text

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Consoles use POSIX processes.")


def upload(client, workspace, name="report.csv", data=b"port;state\n8202;busy\n", media="text/csv"):
    sent = client.post("/api/v1/meta-harness/artifacts", params={"workspace": workspace, "filename": name}, content=data,
                       headers={"content-type": media})
    assert sent.status_code == 200, sent.text
    return sent.json()["data"]["artifact_id"]


def ask(client, agent, text="Read this.", **extra):
    return client.post(f"/api/v1/consoles/{agent}/ask", json={"text": text} | extra)


def path_in(text):
    """The path at the end of the line of one file."""
    return Path(next(line for line in text.splitlines() if line.endswith((".csv", ".png", ".txt"))).split("): ", 1)[1])


def shown(client, agent):
    rows = client.get("/api/v1/messages", params={"agent": agent, "include_body": "true"}).json()["data"]["items"]
    return {row["message_id"]: row for row in rows}


def test_the_harness_gets_the_path_of_a_file_and_the_page_its_name(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        file = upload(client, item(client, agent)["workspace_id"])
        sent = ask(client, agent, artifact_ids=[file]).json()["data"]["message_id"]
        # The simulated harness repeats one line of its prompt: here the line of the file.
        answer = world.wait(lambda: world.answers("operator"))[0][0]
        assert "report.csv (text/plain, 21 B): " in answer
        assert path_in(answer).read_bytes() == b"port;state\n8202;busy\n"
        row = shown(client, agent)[sent]
        assert row["files"] == [{"artifact_id": file, "name": "report.csv", "filename": "report.csv", "media_type": "text/plain", "size_bytes": 21}]
        # It is a normal entry of Files.
        listed = client.get("/api/v1/artifacts", params={"workspace": row["workspace_id"]}).json()["data"]["items"]
        assert [(entry["artifact_id"], entry["created_by"]) for entry in listed] == [(file, "operator")]


def test_a_file_with_a_label_keeps_its_ending(world):  # noqa: F811
    """An agent can name a file for people. Then only the other name says what it is."""
    drawing = world.project / "hero_walk.png"
    drawing.write_bytes(b"\x89PNG")
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        file = build_files(world.deps).artifact_put(project_root=str(world.project), artifact_type="file", name="Hero, walk cycle", path=str(drawing))["artifact_id"]
        sent = ask(client, agent, artifact_ids=[file]).json()["data"]["message_id"]
        [found] = shown(client, agent)[sent]["files"]
        assert (found["name"], found["filename"]) == ("Hero, walk cycle", "hero_walk.png")


def test_an_open_terminal_gets_the_files_too(world):  # noqa: F811
    with world.client() as client:
        agent = opened(world, client)
        file = upload(client, item(client, agent)["workspace_id"], "screen.png", b"\x89PNG", "image/png")
        ask(client, agent, "What is wrong here?", artifact_ids=[file])
        [text] = received(client, agent, 1)
        assert "What is wrong here?" in text and path_in(text).read_bytes() == b"\x89PNG"


def test_recorded_work_brings_its_files(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        file = upload(client, item(client, agent)["workspace_id"], "notes.txt", b"one", "text/plain")
        sent = ask(client, agent, "Check the notes.", artifact_ids=[file], work=True, stateless=True)
        assert sent.status_code == 200, sent.text
        world.wait(lambda: world.turns() == ["answered"])
        notice = next(row for row in shown(client, agent).values() if row.get("handoff"))
        assert notice["handoff"]["text"] == "Check the notes." and notice["files"][0]["name"] == "notes.txt"
        # The same work in the conversation: Nexus sends a notice, and the files come with it.
        ask(client, agent, "Check them again.", artifact_ids=[file], work=True)
        world.wait(lambda: world.turns() == ["answered", "answered"])
        history = next((world.root / "claude" / "projects" / "demo").glob("*.jsonl")).read_text()
        assert "notes.txt (text/plain, 3 B): " in history


def test_a_file_of_another_project_stops_the_message(world):  # noqa: F811
    with world.client() as client:
        other = world.root / "other"
        other.mkdir()
        agent, far = world.agent(client, "Reviewer"), world.agent(client, "Far", project_root=str(other))
        file = upload(client, item(client, far)["workspace_id"])
        for wrong in ([file], ["art_missing"], ["same", "same"]):
            for work in (False, True):
                assert ask(client, agent, artifact_ids=wrong, work=work).status_code in (404, 422)
        assert world.turns() == [] and shown(client, agent) == {}


def test_a_group_over_two_projects_gets_one_copy_for_each_project(world):  # noqa: F811
    with world.client() as client:
        other = world.root / "other"
        other.mkdir()
        near, far = world.agent(client, "Near"), world.agent(client, "Far", project_root=str(other))
        places = [item(client, agent)["workspace_id"] for agent in (near, far)]
        file = upload(client, places[0], "preços.csv", b"a;b\n")
        sent = client.post("/api/v1/messages/group", json={"agent_ids": [near, far], "text": "Read it.", "artifact_ids": [file]})
        assert sent.status_code == 200, sent.text
        world.wait(lambda: len(world.answers("operator")) == 2)
        assert all("preços.csv (text/plain, 4 B): " in body for body, _ in world.answers("operator"))
        assert len({path_in(body) for body, _ in world.answers("operator")}) == 2
        for place in places:
            [entry] = client.get("/api/v1/artifacts", params={"workspace": place}).json()["data"]["items"]
            assert entry["name"] == "preços.csv"
        gone = client.post("/api/v1/messages/group", json={"agent_ids": [near], "text": "x", "artifact_ids": ["art_missing"]})
        assert gone.status_code == 404


def test_a_sender_cannot_open_a_private_file_for_another_agent(world):  # noqa: F811
    with world.client() as client:
        agent = world.agent(client, "Reviewer")
        client.post("/api/v1/agents", json={"agent_id": "asker"})
        place = item(client, agent)["workspace_id"]
        files = build_files(world.deps)
        private = files.artifact_upload(workspace_id=place, filename="secret.txt", data=b"secret", agent_id="asker")["artifact_id"]
        with world.deps.connection_factory.unit_of_work() as uow:
            uow.connection.execute("UPDATE artifacts SET reader_agent_ids = ? WHERE artifact_id = ?", (json.dumps(["asker"]), private))
        world.send("asker", agent, "Look", artifacts=[private])
        world.wait(lambda: world.answers("asker"))
        assert "One more file is not available." in world.answers("asker")[0][0]
        found, missing = files.files_of_message(workspace_id=place, artifact_ids=[private, "art_gone"], reader_id="asker")
        assert [entry.name for entry in found] == ["secret.txt"] and missing == 1


def test_the_harness_may_read_the_files_without_a_question():
    paths = ("/data/files/shop/operator/", "/data/files/shop/asker/art_1/plan.md")
    settings = harness_arguments(ConsoleProfile("a", "w", "claude_code"), "id", turn=True, readable=paths)
    assert json.loads(settings[settings.index("--settings") + 1])["permissions"] == {
        "allow": ["Read(//data/files/shop/operator/**)", "Read(//data/files/shop/asker/art_1/plan.md)"]}
    for harness in ("codex", "antigravity"):
        [request] = harness_arguments(ConsoleProfile("a", "w", harness), "id", turn=True, readable=paths)
        assert json.loads(request)["readable"] == list(paths)
    pi = ConsoleProfile("a", "w", "pi")
    assert harness_arguments(pi, "id", turn=True, readable=paths) == harness_arguments(pi, "id", turn=True)


def test_many_files_still_fit_in_a_live_message():
    turn = ConsoleTurn(1, "a", False, "m", "w", "b", None, "x" * 9_000)
    few = [MessageFile("art_1", "two\nlines.md", "text/markdown", 2048, "/data/lines.md")]
    text = live_prompt(turn, sender="B", files=few)
    assert "- two lines.md (text/markdown, 2 KB): /data/lines.md" in text and len(text) < 9_000
    many = [MessageFile(f"art_{number}", "n" * 200, "text/plain", 1, "/data/" + "p" * 300) for number in range(20)]
    text = live_prompt(turn, sender="B", files=many)
    assert len(text) < 9_000 and "artifact_get" in text and "art_19" in text
    assert files_text([]) is None and "not available" in files_text(few, missing=2)


def test_the_words_of_the_person_lead_the_work():
    request = json.dumps({"kind": "meta_harness.request", "body": "Check the cart.", "artifacts": ["art_1"]})
    assert "\n\nCheck the cart.\n\n" in handoff_prompt(request, sender="operator")
    # The payload of an agent stays complete.
    other = json.dumps({"kind": "review", "body": "Check", "branch": "main"})
    assert other in handoff_prompt(other, sender="b")
    turn = ConsoleTurn(1, "a", True, "m", "w", "b", None, "Hello")
    assert "Files that came" not in turn_prompt(turn, sender="B")
