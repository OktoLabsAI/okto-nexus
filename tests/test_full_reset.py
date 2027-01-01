"""A database reset without the agents leaves a Nexus that works, now and after a restart."""
import time

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from okto_nexus.adapters.inbound.http.app import build_app  # noqa: E402
from okto_nexus.adapters.outbound.sqlite.execution_identity import ensure_execution_installation  # noqa: E402
from okto_nexus.bootstrap.dependencies import bootstrap  # noqa: E402

UI = {"x-nexus-ui": "1"}


def started(home):
    """Each start reads the same folder. The context of the client runs the real start and stop."""
    deps = bootstrap({}, ["--home", str(home), "--embedding-mode", "off"])
    return deps, TestClient(build_app(deps), client=("127.0.0.1", 50000), base_url="http://127.0.0.1:8202")


def works(client, agent_id):
    created = client.post("/api/v1/agents", json={"agent_id": agent_id, "display_name": agent_id}, headers=UI)
    assert created.status_code == 200, created.text
    agents = {item["agent_id"] for item in client.get("/api/v1/agents").json()["data"]["items"]}
    assert agents == {"operator", agent_id}
    assert client.get("/api/v1/runtime-management/connections/me").status_code != 403


def test_nexus_works_after_a_reset_without_the_agents(tmp_path):
    deps, client = started(tmp_path / "home")
    identity = ensure_execution_installation(deps.connection_factory)
    with client:
        works(client, "before")
        client.post("/api/v1/admin/reset?keep_agents=false", headers=UI)
        deadline = time.monotonic() + 40
        while (state := client.get("/api/v1/admin/reset")).json().get("data", {}).get("pending"):
            assert time.monotonic() < deadline, state.text
            time.sleep(0.1)
        assert state.status_code == 200, state.text
        works(client, "after")
    deps, client = started(tmp_path / "home")
    with client:
        assert ensure_execution_installation(deps.connection_factory) == identity
        assert client.get("/api/v1/agents").status_code == 200


def test_a_home_that_an_earlier_reset_broke_starts_again(tmp_path):
    deps, _ = started(tmp_path / "home")
    identity = ensure_execution_installation(deps.connection_factory)
    with deps.connection_factory.unit_of_work() as uow:
        uow.connection.execute("DELETE FROM execution_executors")
    deps, client = started(tmp_path / "home")
    with client:
        assert ensure_execution_installation(deps.connection_factory) == identity
        works(client, "again")
