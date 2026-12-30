"""Another computer: the part of the Connector that Nexus talks to, in its own event loop."""

import asyncio
import threading

from nexus_connector_core.console.link import LinkLost
from nexus_connector_core.console.machine import Machine
from nexus_connector_core.console.pairing import Refused, ask_to_join, enter, new_secret
from nexus_connector_core.console.websocket import dial


class _Tools:
    def issue(self, agent_id):
        return "http://127.0.0.1:1/mcp/", "key-of-" + agent_id

    def revoke(self, key):
        pass


class Computer:
    def __init__(self, home, port, name=None):
        self.port, self.name, self.token, self.certificate = port, name, new_secret(), None
        self.code, self.refused, self.away, self.allowed = None, None, False, threading.Event()
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.machine = self.run(self._machine(home))
        self._task = None

    async def _machine(self, home):
        return Machine(home, tools=_Tools())

    def run(self, work, seconds=15):
        return asyncio.run_coroutine_threadsafe(work, self.loop).result(seconds)

    def start(self, work):
        return asyncio.run_coroutine_threadsafe(work, self.loop)

    def about(self):
        return {"version": "0.0.17", "host": "studio.local", "platform": "macOS", "name": self.name}

    async def _show(self, name, code):
        self.code = code

    async def join(self):
        wire, self.certificate = await dial("127.0.0.1", self.port)
        try:
            self.name = await ask_to_join(wire, certificate=self.certificate, token=self.token, about=self.about(),
                                          show=self._show)
        finally:
            wire.abort()

    async def _stay(self):
        while True:
            if not self.away:
                try:
                    wire, _ = await dial("127.0.0.1", self.port, certificate=self.certificate)
                    self.name, boot = await enter(wire, token=self.token, boot=self.machine.peer.boot, about=self.about())
                    wire.trust()
                    await self.machine.run(wire, boot)
                except LinkLost:
                    pass
                except Refused as refused:
                    self.refused = refused.reason
                    return
            await asyncio.sleep(0.05)

    def connect(self):
        self._task = self.start(self._stay())

    def cut(self):
        """Nothing passes until ``back``."""
        self.away = True
        self.loop.call_soon_threadsafe(self.machine.peer.drop)

    def back(self):
        self.away = False

    def stop(self):
        async def end():
            if self._task is not None:
                self._task.cancel()
            await self.machine.shutdown()

        self.run(end())
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
