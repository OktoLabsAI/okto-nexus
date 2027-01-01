"""A stop always ends Nexus, also during a database reset and after one that failed."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from okto_nexus.bootstrap import database_reset, server_runtime
from okto_nexus.errors import OktoNexusError
from test_service_drain_decision import coordinator


async def force(owner):
    owner.deadline = 0  # The time of the reset is over.
    await owner.request(force=True)


WAYS = {"command": lambda owner: owner.request(timeout_seconds=1), "force": force,
        "signal": lambda owner: owner.request_safety_shutdown(timeout_seconds=1)}


@pytest.fixture
def nexus(monkeypatch):
    owner, host, deps = coordinator()
    host.quiescent = True
    ended = []
    owner.on_drained = lambda: ended.append("server")
    # Without this first, the supervisor of an installed service starts Nexus again.
    owner.persist_stop = AsyncMock(side_effect=lambda: ended.append("no restart"))
    deps.runtime_dispatcher, deps.console_answers = None, AsyncMock()
    app = SimpleNamespace(state=SimpleNamespace(deps=deps, runtime_shutdown=owner, auth=Mock(),
                                                administrator=AsyncMock(), agent_console=AsyncMock()))
    monkeypatch.setattr(database_reset, "_close_remote_sessions", AsyncMock())

    def reset(start):
        monkeypatch.setattr(server_runtime, "start_runtime_services", start)
        return asyncio.create_task(
            database_reset._run(app, keep_agents=False, reset=lambda: ({}, False), context=None))
    return SimpleNamespace(app=app, owner=owner, host=host, ended=ended, reset=reset)


async def broken(app, **_):
    raise RuntimeError("the services do not start")


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", WAYS.values(), ids=WAYS)
async def test_a_stop_ends_a_nexus_whose_services_did_not_start_again(nexus, stop):
    with pytest.raises(RuntimeError):
        await nexus.reset(broken)
    assert not nexus.ended
    await stop(nexus.owner)
    assert nexus.ended == ["no restart", "server"]


@pytest.mark.asyncio
@pytest.mark.parametrize("stop", WAYS.values(), ids=WAYS)
@pytest.mark.parametrize("starts", [True, False])
async def test_a_stop_during_a_reset_is_not_lost(nexus, stop, starts):
    entered, go = asyncio.Event(), asyncio.Event()

    async def start(app, **_):
        entered.set()
        await go.wait()
        if not starts:
            raise RuntimeError("the services do not start")
        app.state.runtime_shutdown, host, _deps = coordinator()
        app.state.runtime_shutdown.on_drained = lambda: nexus.ended.append("server")

    task = nexus.reset(start)
    await asyncio.wait_for(entered.wait(), 1)
    await stop(nexus.owner)
    assert not nexus.ended
    go.set()
    await asyncio.wait((task,), timeout=2)
    assert task.done() and nexus.ended[-1:] == ["server"]
    assert starts or nexus.ended[0] == "no restart"


@pytest.mark.asyncio
async def test_a_reset_does_not_take_over_a_stop_that_came_first(nexus, monkeypatch):
    nexus.host.quiescent = False

    async def stop_first(*_):
        await nexus.owner.request(timeout_seconds=0)
    monkeypatch.setattr(database_reset, "_close_remote_sessions", stop_first)
    with pytest.raises(OktoNexusError):
        await nexus.reset(broken)
    nexus.host.quiescent = True
    await asyncio.wait_for(nexus.owner.wait(), 2)
    assert nexus.ended == ["no restart", "server"]
