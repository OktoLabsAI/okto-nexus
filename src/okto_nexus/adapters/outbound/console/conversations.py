"""Which conversation is open in each terminal, as the harness reports it.

A person can start or choose another conversation inside the harness. The
harness then writes its new identity to one small file for each agent.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

_IDENTITY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{7,127}")
_LIMIT = 256 * 1024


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

    def forget(self, agent_id: str) -> None:
        with contextlib.suppress(OSError):
            self._file(agent_id).unlink()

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
