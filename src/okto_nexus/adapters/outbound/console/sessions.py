"""The sessions that the installed harnesses keep, and which ones are open now."""

from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import unquote, urlsplit

from ....domain.harness_sessions import SESSION_ID, HarnessSession, harness_session
from ..process_liveness import process_exited
from .harnesses import antigravity_home, claude_home, codex_home, pi_sessions

MAX_SESSIONS = 200
#: A session file can have more than one gigabyte, so only its ends are read.
_HEAD, _TAIL = 64 * 1024, 256 * 1024
_PROCESS_SECONDS = 5
#: The name of a Codex file ends with the identity, after a time that also has hyphens.
_CODEX_ID = 36


def _rows(path: Path) -> list[dict]:
    with path.open("rb") as stream:
        size = os.fstat(stream.fileno()).st_size
        if size <= _HEAD + _TAIL:
            lines = stream.read(_HEAD + _TAIL).split(b"\n")
        else:
            lines = stream.read(_HEAD).split(b"\n")[:-1]
            stream.seek(size - _TAIL)
            lines += stream.read(_TAIL).split(b"\n")[1:]
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue  # Also the last line while the harness writes it.
        if isinstance(row, dict):
            rows.append(row)
    return rows


def _held(path: Path) -> bool:
    """A process holds the lock of this file. The look itself ends at once and changes nothing."""
    try:
        import fcntl
    except ImportError:
        return path.exists()
    try:
        with path.open("rb") as stream:
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except OSError:
        return False
    return False


class StoredSessions:
    def __init__(self) -> None:
        # A file that did not change is not read again.
        self._known: dict[str, dict[Path, tuple[tuple, HarnessSession | None]]] = {}
        self._names: tuple[tuple[int, int] | None, dict[str, str]] = (None, {})

    @staticmethod
    def _files(harness: str) -> list[tuple[Path, str, os.stat_result]]:
        found = []
        if harness == "claude_code":
            paths = (claude_home() / "projects").glob("*/*.jsonl")
        elif harness == "codex":
            paths = (codex_home() / "sessions").glob("*/*/*/rollout-*.jsonl")
        elif harness == "antigravity":  # The text of a conversation stays after its removal.
            paths = (antigravity_home() / "brain" / path.stem / ".system_generated" / "logs" / "transcript.jsonl"
                     for path in (antigravity_home() / "conversations").glob("*.db"))
        else:
            paths = (path for pattern in ("*/*.jsonl", "*.jsonl") for path in pi_sessions().glob(pattern))
        for path in paths:
            identity = (path.stem if harness == "claude_code" else path.stem[-_CODEX_ID:] if harness == "codex"
                        else path.parents[2].name if harness == "antigravity" else path.stem.rpartition("_")[2])
            if not SESSION_ID.fullmatch(identity):
                continue
            try:
                found.append((path, identity, path.stat()))
            except OSError:
                continue
        return sorted(found, key=lambda item: item[2].st_mtime_ns, reverse=True)

    def _codex_names(self) -> dict[str, str]:
        """The titles are in one file for all sessions. The last line of a session counts."""
        path = codex_home() / "session_index.jsonl"
        try:
            state = path.stat()
            version = (state.st_mtime_ns, state.st_size)
            if self._names[0] != version:
                self._names = (version, {row["id"]: row["thread_name"] for row in _rows(path)
                                         if isinstance(row.get("id"), str) and isinstance(row.get("thread_name"), str)})
        except OSError:
            return {}
        return self._names[1]

    @staticmethod
    def _antigravity_summary(identity: str) -> dict | None:
        """The title and the folder are in one database for all conversations."""
        path = antigravity_home() / "conversation_summaries.db"
        try:
            with contextlib.closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=1)) as database:
                row = database.execute("SELECT title, preview, workspace_uris FROM conversation_summaries "
                                       "WHERE conversation_id = ? AND non_top_level = 0", (identity,)).fetchone()
            folders = [unquote(urlsplit(uri).path) for uri in json.loads(row[2]) if uri.startswith("file://")] if row else []
        except (sqlite3.Error, ValueError, TypeError, AttributeError):
            return None
        return {"type": "summary", "title": row[0], "preview": row[1], "folder": folders[0]} if folders else None

    def _beside(self, harness: str, identity: str) -> dict | None:
        """What the harness keeps about a session outside its own file."""
        if harness == "antigravity":
            return self._antigravity_summary(identity)
        name = self._codex_names().get(identity) if harness == "codex" else None
        return {"type": "thread_name", "name": name} if name else None

    def _read(self, harness: str, path: Path, identity: str, state: os.stat_result) -> HarnessSession | None:
        beside = self._beside(harness, identity)
        version = (state.st_mtime_ns, state.st_size, beside)
        known = self._known.get(harness, {}).get(path)
        if known is not None and known[0] == version:
            return known[1]
        try:
            rows = _rows(path) + ([beside] if beside else [])
            found = harness_session(harness, rows, session_id=identity, kept_in=path.parent.name)
        except OSError:
            return None
        self._known.setdefault(harness, {})[path] = (version, found)
        return found

    def recent(self, harness: str) -> tuple[list[tuple[HarnessSession, str]], bool]:
        """``((session, last use), …)`` with the newest first, and whether there are more."""
        result, seen = [], set()
        for path, identity, state in self._files(harness):
            if len(result) == MAX_SESSIONS:
                return result, True
            session = self._read(harness, path, identity, state)
            # Nothing can continue where the folder is gone.
            if session is not None and identity not in seen and os.path.isdir(session.folder):
                seen.add(identity)
                used = datetime.fromtimestamp(state.st_mtime, UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                result.append((session, used))
        return result, False

    def find(self, harness: str, session_id: str) -> HarnessSession | None:
        for path, identity, state in self._files(harness):
            if identity == session_id:
                session = self._read(harness, path, identity, state)
                if session is not None and os.path.isdir(session.folder):
                    return session
        return None

    def open_now(self, harness: str) -> frozenset[str] | None:
        """The sessions that a terminal has open. ``None``: this harness does not tell."""
        if harness == "codex":
            return frozenset(path.stem for path in (codex_home() / "thread-writer-locks").glob("*.lock")
                             if SESSION_ID.fullmatch(path.stem) and _held(path))
        if harness == "antigravity":
            return frozenset(path.stem for path in (antigravity_home() / "presence").glob("*.lock")
                             if SESSION_ID.fullmatch(path.stem) and _held(path))
        if harness != "claude_code":
            return None
        entries = {}
        for path in (claude_home() / "sessions").glob("*.json"):
            try:
                entry = json.loads(path.read_bytes())
                if process_exited(entry["pid"]) is not True:
                    entries[entry["pid"]] = (str(entry["sessionId"]), str(entry.get("procStart") or ""))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        started = self._started(entries)
        # The system can give the number of a process that ended to another one.
        return frozenset(session for pid, (session, start) in entries.items()
                         if ":" not in start or started.get(pid, start) == start)

    @staticmethod
    def _started(pids) -> dict[int, str]:
        """When each process started. One that ended, but that its parent did not collect yet, gives nothing."""
        if not pids or os.name != "posix":
            return {}
        try:
            output = subprocess.run(["ps", "-o", "pid=,stat=,lstart=", "-p", ",".join(map(str, pids))], capture_output=True,
                                    text=True, timeout=_PROCESS_SECONDS, check=False, stdin=subprocess.DEVNULL,
                                    env={"LC_ALL": "C", "TZ": "UTC", "PATH": "/bin:/usr/bin"}).stdout
        except (OSError, subprocess.SubprocessError):
            return {}
        rows = [line.split() for line in output.splitlines()]
        return {int(row[0]): "" if row[1].startswith("Z") else " ".join(row[2:]) for row in rows
                if len(row) > 2 and row[0].isdigit()}
