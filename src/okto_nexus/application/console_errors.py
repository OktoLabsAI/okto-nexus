"""An error of the shared console code, as a Nexus error."""

from __future__ import annotations

import contextlib
from typing import Any

from nexus_connector_core.console.errors import ConsoleError

from ..errors import ERROR_CODES, ErrorCode, OktoNexusError


@contextlib.contextmanager
def console_errors():
    try:
        yield
    except ConsoleError as error:
        code = error.code if error.code in ERROR_CODES else ErrorCode.CONFLICT
        raise OktoNexusError(code, error.message, error.details) from error


class InNexusWords:
    """A computer whose operations raise only errors of Nexus."""

    def __init__(self, machine: Any) -> None:
        self._machine = machine

    def __getattr__(self, name: str) -> Any:
        found = getattr(self._machine, name)
        if not callable(found):
            return found

        def call(*args, **given):
            with console_errors():
                result = found(*args, **given)
            return self._waited(result) if hasattr(result, "__await__") else result

        return call

    @staticmethod
    async def _waited(result):
        with console_errors():
            return await result


def is_offline(error: OktoNexusError) -> bool:
    """The computer of the agent is away. The same work can continue later."""
    return bool((error.details or {}).get("offline"))
