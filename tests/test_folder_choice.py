"""A person chooses the folder of an agent from a list, not by typing it."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from nexus_connector_core.console import folders as folder_choice
from nexus_connector_core.console.errors import ConsoleError
from nexus_connector_core.console.folders import list_folders
from test_agent_console import setup  # noqa: F401


@pytest.fixture
def home(tmp_path, monkeypatch):
    for name in ("code/shop", "code/API", "code/.cache", "Music"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "code" / "notes.txt").write_text("x")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path


def names(result):
    return [item["name"] for item in result["folders"]]


def test_only_folders_are_listed_and_the_home_folder_is_the_start(home):
    first = list_folders()
    assert first["path"] == first["home"] == str(home) and names(first) == ["code", "Music"]
    code = list_folders(first["folders"][0]["path"])
    assert names(code) == ["API", "shop"] and not code["truncated"]
    assert [item["path"] for item in code["parents"]][-2:] == [str(home), str(home / "code")]
    assert names(list_folders(code["path"], hidden=True)) == [".cache", "API", "shop"]
    assert list_folders("~/code")["path"] == str(home / "code")


def test_a_folder_that_is_gone_gives_the_nearest_one(home):
    assert list_folders(str(home / "code" / "gone" / "deeper"))["path"] == str(home / "code")
    assert list_folders(str(home / "code" / "notes.txt"))["path"] == str(home / "code")


def test_what_cannot_be_listed_says_why(home, monkeypatch):
    for bad in ("code", "/a\0b"):
        with pytest.raises(ConsoleError, match="full path"):
            list_folders(bad)
    monkeypatch.setattr(folder_choice, "MAX_FOLDERS", 1)
    assert list_folders()["truncated"] is True and names(list_folders()) == ["code"]

    def refuse(_path):
        raise PermissionError
    monkeypatch.setattr(os, "scandir", refuse)
    with pytest.raises(ConsoleError, match="cannot read the folder"):
        list_folders()


@pytest.mark.skipif(os.name != "posix", reason="Links need extra rights on Windows.")
def test_links_count_as_folders_only_when_they_lead_to_one(home):
    (home / "code" / "work").symlink_to(home / "Music")
    (home / "code" / "lost").symlink_to(home / "nowhere")
    assert names(list_folders(str(home / "code"))) == ["API", "shop", "work"]


def test_another_machine_cannot_list_folders(setup):  # noqa: F811
    client, _deps, project = setup
    answer = client.get("/api/v1/consoles/folders", params={"path": str(project.parent)})
    assert answer.status_code == 200 and "shop" in names(answer.json()["data"])
    assert client.get("/api/v1/consoles/folders", params={"path": "shop"}).status_code == 422
    for there in (TestClient(client.app, base_url="http://127.0.0.1:8202", client=("10.0.0.9", 50001)),
                  TestClient(client.app, base_url="http://nexus.example", client=("127.0.0.1", 50001))):
        refused = there.get("/api/v1/consoles/folders")
        assert refused.status_code in (401, 403) and "folders" not in refused.text.replace("/consoles/folders", "")
