"""An owner ends at shutdown, also when its work arrives in the same moment."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from okto_nexus.adapters.inbound.machines.listener import MachineListener
from okto_nexus.application.agent_console_answers import AgentConsoleAnswers


def answers():
    console = SimpleNamespace(on_free=lambda wake: None, live=dict, terminals=frozenset, reachable=frozenset)
    owner = AgentConsoleAnswers(factory=None, repository=None, console=console, messages=None, handoffs=None,
                                inbox=None, artifacts=None, agents=None, clock=None, config=None)
    owner._interrupted = list
    owner._claim = lambda *_: []
    return owner, owner._changed


def port_for_other_computers():
    service = SimpleNamespace(changed=asyncio.Event(), wants_port=lambda: False)
    return MachineListener(service, home=None, host="127.0.0.1"), service.changed


@pytest.mark.parametrize("build", [answers, port_for_other_computers])
@pytest.mark.parametrize("turns", range(4))
def test_work_that_arrives_at_shutdown_does_not_keep_the_owner(build, turns):
    async def run():
        owner, changed = build()
        await owner.start()
        await asyncio.sleep(.1)  # It waits for work now.
        changed.set()
        for _ in range(turns):
            await asyncio.sleep(0)
        stop = asyncio.ensure_future(owner.shutdown())
        done, _ = await asyncio.wait({stop}, timeout=5)
        if not done:
            owner._owner.cancel()  # Let the loop of this test end.
            await stop
        assert done, "The owner lost its cancellation."

    asyncio.run(run())
