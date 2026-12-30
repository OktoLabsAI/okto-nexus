"""Which conversation is open in each terminal, and whether the harness works.

A person can start or choose another conversation inside the harness. The
harness then writes its new identity to one small file for each agent. Two files
next to it have the state and the last request that the person typed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from ....domain.agent_activity import IDLE, STATES

_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,127}")
_LIMIT = 256 * 1024
_STATE, _PROMPT = ".state", ".prompt"


class ReportedConversations:
    def __init__(self, folder: Path) -> None:
        self._folder = Path(folder)

    def _file(self, agent_id: str) -> Path:
        return self._folder / (hashlib.sha256(agent_id.encode()).hexdigest()[:32] + ".json")

    def prepare(self, agent_id: str) -> str:
        """Forget the earlier report and return the file for the next one."""
        self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.forget(agent_id)
        return str(self._file(agent_id))

    def folder(self, agent_id: str) -> str:
        """What a companion gives to the harness of this agent. The path never changes."""
        path = self._file(agent_id).with_suffix(".files")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        return str(path)

    def forget(self, agent_id: str) -> None:
        with contextlib.suppress(OSError):
            self._file(agent_id).unlink()
        self.end(agent_id)

    def end(self, agent_id: str) -> None:
        """The terminal ended. Only its conversation stays known."""
        for suffix in (_STATE, _PROMPT):
            with contextlib.suppress(OSError):
                self._beside(agent_id, suffix).unlink()

    def _beside(self, agent_id: str, suffix: str) -> Path:
        path = self._file(agent_id)
        return path.with_name(path.name + suffix)

    @staticmethod
    def _content(path: Path) -> tuple[str, float] | None:
        try:
            with path.open("rb") as stream:
                return stream.read(_LIMIT).decode("utf-8", "replace"), path.stat().st_mtime
        except OSError:
            return None

    def state(self, agent_id: str) -> tuple[str, float] | None:
        """``(state, time)`` that the harness reported last. One that only started waits."""
        found = self._content(self._beside(agent_id, _STATE))
        if found is not None and found[0].strip() in STATES:
            return found[0].strip(), found[1]
        started = self._content(self._file(agent_id))
        return (IDLE, started[1]) if started is not None and started[0].strip() else None

    def request(self, agent_id: str) -> tuple[str, float] | None:
        """``(text, time)`` of what the person typed last."""
        found = self._content(self._beside(agent_id, _PROMPT))
        try:
            prompt = json.loads(found[0]).get("prompt") if found is not None else None
        except (ValueError, AttributeError):
            return None
        return (prompt, found[1]) if isinstance(prompt, str) else None

    def read(self, agent_id: str) -> tuple[str, str, str] | None:
        """``(conversation, folder, time)``, or ``None`` without a usable report."""
        path = self._file(agent_id)
        try:
            with path.open("rb") as stream:
                report = json.loads(stream.read(_LIMIT))
            changed = datetime.fromtimestamp(path.stat().st_mtime, UTC)
        except (OSError, ValueError):
            return None
        if not isinstance(report, dict):
            return None
        identity, folder = report.get("session_id"), report.get("cwd")
        if not isinstance(identity, str) or not _IDENTITY.fullmatch(identity) or not isinstance(folder, str):
            return None
        return identity, folder, changed.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
