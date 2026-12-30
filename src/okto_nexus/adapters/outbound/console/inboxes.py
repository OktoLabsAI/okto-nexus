"""Give a message to the harness that runs in an open terminal.

Each terminal has one named pipe. The harness keeps ``receive_message.py`` on
the other side, through its own hook or extension. Nexus never types into the
terminal: an Enter there could accept a question that the harness shows.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import select
import sys
import time
from pathlib import Path

_SECONDS = 5.0


class PosixConsoleInboxes:
    def __init__(self, folder: Path) -> None:
        self._folder = Path(folder)

    def _file(self, agent_id: str) -> Path:
        return self._folder / (hashlib.sha256(agent_id.encode()).hexdigest()[:32] + ".inbox")

    def prepare(self, agent_id: str) -> dict[str, str]:
        """Make a new pipe and return what the harness needs to read it."""
        if os.name != "posix":
            return {}
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.release(agent_id)
        path = self._file(agent_id)
        path.unlink(missing_ok=True)
        os.mkfifo(path, 0o600)
        return {"OKTO_CONSOLE_INBOX": str(path), "OKTO_CONSOLE_PYTHON": sys.executable,
                "OKTO_CONSOLE_RECEIVER": str(Path(__file__).with_name("receive_message.py"))}

    def _open(self, agent_id: str) -> int | None:
        try:
            return os.open(self._file(agent_id), os.O_WRONLY | os.O_NONBLOCK)
        except OSError:  # Nobody waits on the other side.
            return None

    def send(self, agent_id: str, text: str) -> bool:
        """``False`` when the harness does not wait for a message now."""
        pipe = self._open(agent_id)
        if pipe is None:
            return False
        data, until = memoryview(text.encode("utf-8")), time.monotonic() + _SECONDS
        # A busy Server can have more open files than select accepts.
        room = select.poll()
        room.register(pipe, select.POLLOUT)
        try:
            while data:
                try:
                    data = data[os.write(pipe, data):]
                except BlockingIOError:
                    if not room.poll(max(0.0, until - time.monotonic()) * 1000):
                        return False
            return True
        except OSError:
            return False
        finally:
            os.close(pipe)

    def release(self, agent_id: str) -> None:
        """End a process that still waits after its terminal ended."""
        pipe = self._open(agent_id)
        if pipe is not None:
            with contextlib.suppress(OSError):
                os.close(pipe)
