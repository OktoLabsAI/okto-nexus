"""The computer of Nexus itself, as one of the computers that run harnesses."""

from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from nexus_connector_core.console.host import ConsoleHost


class LocalMachine(ConsoleHost):
    name = "this computer"
    online = True

    def __init__(self, home, *, tools):
        super().__init__(home, tools=tools)
        self._consoles = Path(home) / "consoles"
        # The terminals that read them ended with the earlier Nexus. An empty one still says that there is a copy.
        for path in self._consoles.glob("*.history/history.md"):
            with contextlib.suppress(OSError):
                os.truncate(path, 0)

    def _record(self, agent_id):
        """Not in the folder of the reports: that one belongs to the workspace of Antigravity."""
        return self._consoles / (hashlib.sha256(agent_id.encode()).hexdigest()[:32] + ".history") / "history.md"

    def forget(self, agent_id):
        """Another agent with this name starts without the conversation of this one."""
        self.reports.forget(agent_id)
        for folder in (self.reports.folder(agent_id), self._record(agent_id).parent):
            shutil.rmtree(folder, ignore_errors=True)

    def drop_record(self, agent_id):
        try:
            self._record(agent_id).unlink()
        except OSError:
            return False
        return True

    def keep_record(self, agent_id, text):
        """One file for each agent, which ``forget`` removes. Nobody else can read it."""
        folder = self._record(agent_id).parent
        for path in (folder.parent, folder):
            path.mkdir(mode=0o700, parents=True, exist_ok=True)
        folder = os.path.realpath(folder)
        handle, part = tempfile.mkstemp(dir=folder, prefix=".history-")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
            path = os.path.join(folder, "history.md")
            os.replace(part, path)
        except BaseException:
            os.unlink(part)
            raise
        return path

    async def turn(self, turn, launch, prompt):
        """It ends with this process, so an earlier one left nothing to continue."""
        return await self.run_turn(launch, prompt)

    async def turn_taken(self, turn):
        """Nothing is kept here."""

    async def turn_stop(self, turn):
        """The task that waits for the answer also ends the harness."""

    async def send_file(self, place, item, name, path):
        return path
