"""The computer of Nexus itself, as one of the computers that run harnesses."""

from __future__ import annotations

import shutil

from nexus_connector_core.console.host import ConsoleHost


class LocalMachine(ConsoleHost):
    name = "this computer"
    online = True

    def forget(self, agent_id):
        """Another agent with this name starts without the conversation of this one."""
        self.reports.forget(agent_id)
        shutil.rmtree(self.reports.folder(agent_id), ignore_errors=True)

    async def turn(self, turn, launch, prompt):
        """It ends with this process, so an earlier one left nothing to continue."""
        return await self.run_turn(launch, prompt)

    async def turn_taken(self, turn):
        """Nothing is kept here."""

    async def turn_stop(self, turn):
        """The task that waits for the answer also ends the harness."""

    async def send_file(self, place, item, name, path):
        return path
