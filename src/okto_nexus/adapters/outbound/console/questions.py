"""Ask an installed harness about itself through its JSON lines interface."""

from __future__ import annotations

import asyncio
import json
import os

from ....errors import ErrorCode, OktoNexusError
from .harnesses import terminal_environment
from .turns import stop_group

_SECONDS = 20
_LINE_BYTES = 4 * 1024 * 1024


class PosixHarnessQuestions:
    async def ask(self, *, command, requests):
        """One answer for each request, by the identity of the request. Without a
        request, ``output`` has the text that the harness printed."""
        if os.name != "posix":
            raise OktoNexusError(ErrorCode.CONFLICT, "Models are not listed on Windows yet.", {})
        try:
            process = await asyncio.create_subprocess_exec(
                *command, cwd="/", env=terminal_environment(), start_new_session=True, limit=_LINE_BYTES,
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        except OSError as error:
            raise OktoNexusError(ErrorCode.CONFLICT, "The harness could not start on this machine.",
                                 {"reason": error.strerror}) from error
        answers: dict[str, dict] = {}
        expected = {request.get("id") or request.get("request_id") for request in requests} - {None}
        try:
            async with asyncio.timeout(_SECONDS):
                process.stdin.writelines(json.dumps(request).encode() + b"\n" for request in requests)
                await process.stdin.drain()
                if not requests:
                    process.stdin.close()
                    answers["output"] = {"text": (await process.stdout.read(_LINE_BYTES)).decode("utf-8", "replace")}
                while not expected <= answers.keys() and (line := await process.stdout.readline()):
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(message, dict):
                        continue
                    if "method" not in message and ("result" in message or "error" in message):  # JSON-RPC
                        answers[message.get("id")] = message
                    elif message.get("type") in ("response", "control_response"):
                        inner = message.get("response")
                        answers[message.get("id") or (inner or {}).get("request_id")] = message
        except (TimeoutError, OSError, ValueError):
            pass  # The caller reports the missing answer.
        finally:
            await asyncio.shield(stop_group(process))
        return answers
