"""Run one harness request without a terminal."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal

from ....errors import ErrorCode, OktoNexusError
from .harnesses import terminal_environment

TURN_SECONDS = 30 * 60
_OUTPUT_BYTES = 8 * 1024 * 1024
_STOP_SECONDS = 3.0


class PosixHarnessTurns:
    def __init__(self, seconds: float = TURN_SECONDS) -> None:
        self._seconds = seconds

    async def run(self, *, command, directory, prompt, environment):
        if os.name != "posix":
            raise OktoNexusError(ErrorCode.CONFLICT, "Agents do not answer messages on Windows yet.", {})
        try:
            process = await asyncio.create_subprocess_exec(
                *command, cwd=directory, env=terminal_environment() | environment, start_new_session=True,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
        except OSError as error:
            raise OktoNexusError(ErrorCode.CONFLICT, "The harness could not start on this machine.",
                                 {"reason": error.strerror}) from error
        try:
            async with asyncio.timeout(self._seconds):
                with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                    process.stdin.write(prompt.encode("utf-8", "replace"))
                    await process.stdin.drain()
                process.stdin.close()
                output = bytearray()
                while data := await process.stdout.read(64 * 1024):
                    output += data
                    if len(output) > _OUTPUT_BYTES:
                        raise OktoNexusError(ErrorCode.CONTENT_TOO_LARGE, "The harness printed too much text.", {})
                return output.decode("utf-8", "replace"), await process.wait()
        except TimeoutError as error:
            raise OktoNexusError(ErrorCode.CONFLICT, "The harness did not finish in time.", {}) from error
        finally:
            await asyncio.shield(stop_group(process))


async def stop_group(process) -> None:
    """The harness leads its own process group, so its tools stop too."""
    for number in (signal.SIGTERM, signal.SIGKILL):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(process.pid, number)
        if process.returncode is not None:
            return
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(process.wait(), _STOP_SECONDS)
