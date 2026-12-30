"""Pseudo terminals for macOS and Linux, driven by the Server event loop."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import signal
import sys
import time
from collections import deque
from dataclasses import dataclass, field

from ....errors import ErrorCode, OktoNexusError
from .harnesses import terminal_environment

REPLAY_BYTES = 512 * 1024
VIEWER_BYTES = 4 * 1024 * 1024
INPUT_BYTES = 1024 * 1024
MAX_TERMINALS = 16
_READ_BYTES = 64 * 1024
_STOP_SECONDS = 3.0
# What a harness prints right after a key is the echo of that key.
_ECHO_SECONDS = 1.0

# The child takes the pseudo terminal as its controlling terminal and becomes
# the harness. Doing this after exec avoids forking a process with threads.
_TAKE_TERMINAL = ("import fcntl,os,sys,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);"
                  "os.execv(sys.argv[1],sys.argv[1:])")


@dataclass(eq=False)
class Viewer:
    """One browser window. ``None`` in the queue means that the stream ended."""

    terminal: Terminal
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    pending: int = 0
    lagged: bool = False
    # The first chunk repeats output that another window already answered.
    replay: bool = False

    def offer(self, data: bytes) -> None:
        if self.lagged:
            return
        if self.pending + len(data) > VIEWER_BYTES:
            # A slow window must not hold memory or slow the harness. It can
            # attach again and receive the recent output.
            self.lagged = True
            self.queue.put_nowait(None)
            return
        self.pending += len(data)
        self.queue.put_nowait(data)

    async def read(self) -> bytes | None:
        data = await self.queue.get()
        if data is not None:
            self.pending -= len(data)
        return data

    def detach(self) -> None:
        self.terminal.viewers.discard(self)


class Terminal:
    def __init__(self, native_session_id: str, on_end=lambda: None) -> None:
        self.native_session_id = native_session_id
        self._on_end = on_end
        self.viewers: set[Viewer] = set()
        self.exit_code: int | None = None
        self.ended = asyncio.Event()
        self._process = None
        self._master = -1
        self._replay: deque[bytes] = deque()
        self._replay_size = 0
        self._attached = False
        self._stopping = False
        self._input = bytearray()
        self._size = (0, 0)
        self._watcher: asyncio.Task | None = None
        self.output_at = self.input_at = 0.0

    async def start(self, *, command, directory, columns, rows, environment) -> None:
        import pty

        self._loop = asyncio.get_running_loop()
        self._master, slave = pty.openpty()
        try:
            self.resize(columns, rows)
            os.set_blocking(self._master, False)
            self._process = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-S", "-c", _TAKE_TERMINAL, *command,
                stdin=slave, stdout=slave, stderr=slave, cwd=directory,
                env=terminal_environment() | environment, start_new_session=True)
        except BaseException:
            os.close(self._master)
            self._master = -1
            raise
        finally:
            os.close(slave)
        self._loop.add_reader(self._master, self._read_ready)
        self._watcher = asyncio.create_task(self._watch(), name="agent-console-exit")

    def _read_ready(self) -> None:
        try:
            data = os.read(self._master, _READ_BYTES)
        except BlockingIOError:
            return
        except OSError as error:
            if error.errno != errno.EIO:  # Linux reports EIO after the last writer leaves.
                raise
            data = b""
        if not data:
            self._loop.remove_reader(self._master)
            return
        if (now := time.time()) - self.input_at > _ECHO_SECONDS:
            self.output_at = now
        self._replay.append(data)
        self._replay_size += len(data)
        while self._replay_size > REPLAY_BYTES and len(self._replay) > 1:
            self._replay_size -= len(self._replay.popleft())
        for viewer in tuple(self.viewers):
            viewer.offer(data)

    async def _watch(self) -> None:
        code = await self._process.wait()
        # A requested stop ends the harness with a signal. That is not an error.
        self.exit_code = None if self._stopping else code
        # Collect what the harness printed just before it left.
        await asyncio.sleep(0.05)
        with contextlib.suppress(OSError, ValueError):
            self._read_ready()
        self._release()

    def _release(self) -> None:
        if self._master >= 0:
            self._loop.remove_reader(self._master)
            self._loop.remove_writer(self._master)
            os.close(self._master)
            self._master = -1
        self._input.clear()
        self.ended.set()
        for viewer in tuple(self.viewers):
            viewer.queue.put_nowait(None)
        self._on_end()

    def attach(self) -> Viewer:
        viewer = Viewer(self, replay=self._attached and bool(self._replay))
        self._attached = True
        if self._replay:
            viewer.offer(b"".join(self._replay))
        if self.ended.is_set():
            viewer.queue.put_nowait(None)
        self.viewers.add(viewer)
        return viewer

    def write(self, data: bytes) -> None:
        if self._master < 0 or not data:
            return
        if len(self._input) + len(data) > INPUT_BYTES:
            raise OktoNexusError(ErrorCode.CONTENT_TOO_LARGE, "The pasted text is too large for the terminal.", {})
        self.input_at = time.time()
        idle = not self._input
        self._input += data
        if idle:
            self._write_ready()

    def _write_ready(self) -> None:
        try:
            sent = os.write(self._master, self._input)
        except BlockingIOError:
            sent = 0
        except OSError:
            self._input.clear()
            self._loop.remove_writer(self._master)
            return
        del self._input[:sent]
        if self._input:
            self._loop.add_writer(self._master, self._write_ready)
        else:
            self._loop.remove_writer(self._master)

    def resize(self, columns: int, rows: int) -> None:
        import fcntl
        import struct
        import termios

        if self._master >= 0 and (columns, rows) != self._size:
            self._size = (columns, rows)
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    async def stop(self) -> None:
        self._stopping = True
        for number in (signal.SIGHUP, signal.SIGTERM, signal.SIGKILL):
            if self.ended.is_set():
                break
            # The harness leads its own process group, so its tools stop too.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(self._process.pid, number)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(asyncio.shield(self.ended.wait()), _STOP_SECONDS)


class PosixTerminals:
    """One live terminal for each agent. Closing the window does not stop it."""

    def __init__(self) -> None:
        self._terminals: dict[str, Terminal] = {}

    def _live(self, agent_id: str) -> Terminal | None:
        terminal = self._terminals.get(agent_id)
        return terminal if terminal is not None and not terminal.ended.is_set() else None

    def running(self):
        return frozenset(agent_id for agent_id in self._terminals if self._live(agent_id) is not None)

    def current(self, agent_id):
        terminal = self._live(agent_id)
        return terminal.native_session_id if terminal is not None else None

    def signals(self, agent_id):
        terminal = self._live(agent_id)
        return (terminal.output_at, terminal.input_at) if terminal is not None else None

    async def start(self, agent_id, native_session_id, *, command, directory, columns, rows, environment, on_end):
        if os.name != "posix":
            raise OktoNexusError(ErrorCode.CONFLICT, "The console is not available on Windows yet.", {})
        if sum(not item.ended.is_set() for item in self._terminals.values()) >= MAX_TERMINALS:
            raise OktoNexusError(ErrorCode.CONFLICT,
                f"{MAX_TERMINALS} consoles are open. End one before you open another.", {})
        terminal = Terminal(native_session_id, on_end)
        try:
            await terminal.start(command=command, directory=directory, columns=columns, rows=rows,
                                 environment=environment)
        except OSError as error:
            raise OktoNexusError(ErrorCode.CONFLICT, "The harness could not start on this machine.",
                                 {"reason": error.strerror}) from error
        self._terminals[agent_id] = terminal

    def attach(self, agent_id):
        # An ended terminal stays readable, so the person can see why it ended.
        terminal = self._terminals.get(agent_id)
        return terminal.attach() if terminal is not None else None

    async def close(self, agent_id):
        terminal = self._live(agent_id)
        if terminal is None:
            return False
        await terminal.stop()
        return True

    async def shutdown(self):
        await asyncio.gather(*(item.stop() for item in self._terminals.values() if not item.ended.is_set()))
