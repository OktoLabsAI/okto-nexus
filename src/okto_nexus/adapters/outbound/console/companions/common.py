"""What the companions share: the reports to Nexus and the pipe with the messages."""

from __future__ import annotations

import json
import os
import signal
import sys

#: How often a companion looks for a message, in seconds.
TICK = 0.2
FROM_NEXUS = "received through Okto Nexus"
#: ``-I -S`` keeps the packages and the settings of the person out of the helpers.
PYTHON = (sys.executable, "-I", "-S")
HERE = os.path.dirname(os.path.abspath(__file__))


def helper(name: str) -> tuple[str, ...]:
    return (*PYTHON, os.path.join(HERE, name))


def stop_on_signals() -> None:
    """Nexus ends a terminal with a signal. The companion then cleans up."""
    def leave(number, _frame):
        for item in (signal.SIGHUP, signal.SIGTERM):
            signal.signal(item, signal.SIG_IGN)
        raise SystemExit(128 + number)

    for number in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(number, leave)


def stop(process, seconds: float = 2.0) -> None:
    """End a child that still runs."""
    for end in (process.terminate, process.kill):
        if process.poll() is not None:
            return
        end()
        try:
            process.wait(seconds)
        except Exception:  # It did not end in time, so the next signal follows.
            continue


def write_private(path: str, text: str) -> None:
    """Replace a file at once, so nobody reads one half of it."""
    new = path + ".new"
    with open(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as stream:
        stream.write(text)
    os.replace(new, path)


def print_answer(text: str, *, session: str | None, failed: bool) -> None:
    print(json.dumps({"result": text, "is_error": failed, "session_id": session}), flush=True)


class Report:
    """The conversation, the state and the last request, for the pages of Nexus."""

    def __init__(self) -> None:
        self._file = os.environ.get("OKTO_CONSOLE_SESSION")
        self._said: dict[str, str] = {}

    def _write(self, suffix: str, text: str) -> None:
        if self._file and self._said.get(suffix) != text:
            self._said[suffix] = text
            try:
                write_private(self._file + suffix, text)
            except OSError:
                pass  # Nexus then shows less.

    def conversation(self, identity: str, folder: str) -> None:
        self._write("", json.dumps({"session_id": identity, "cwd": folder}))

    def state(self, state: str) -> None:
        self._write(".state", state)

    def request(self, text: str) -> None:
        if FROM_NEXUS not in text:
            self._write(".prompt", json.dumps({"prompt": text}))


class Inbox:
    """The pipe that Nexus writes a message into. While it is closed, Nexus keeps the message."""

    def __init__(self) -> None:
        self._path = os.environ.get("OKTO_CONSOLE_INBOX")
        self._pipe: int | None = None
        self._data = b""

    def close(self) -> None:
        if self._pipe is not None and not self._data:
            os.close(self._pipe)
            self._pipe = None

    def take(self) -> str | None:
        """One complete message, or ``None``. It never waits."""
        if self._path is None:
            return None
        try:
            if self._pipe is None:
                self._pipe = os.open(self._path, os.O_RDONLY | os.O_NONBLOCK)
            while part := os.read(self._pipe, 64 * 1024):
                self._data += part
        except BlockingIOError:  # Nexus still writes, or did not write yet.
            return None
        except OSError:
            return None
        text, self._data = self._data.decode("utf-8", "replace"), b""
        return text or None
