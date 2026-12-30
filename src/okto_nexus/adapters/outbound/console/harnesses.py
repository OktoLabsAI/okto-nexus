"""Find installed harnesses and the conversations they keep on disk."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

_COMMANDS = {"claude_code": "claude", "codex": "codex", "antigravity": "agy", "pi": "pi"}
#: The program of Nexus that starts the harness and works beside it.
_COMPANIONS = {"codex": "codex.py", "antigravity": "antigravity.py"}
#: Usual install folders. A Server started by the desktop or by a service often
#: has a shorter PATH than the person's shell.
_FOLDERS = ("~/.local/bin", "~/.claude/local", "~/.pi/agent/bin", "/opt/homebrew/bin",
            "/usr/local/bin", "~/.npm-global/bin", "~/.bun/bin")
_VERSION_SECONDS = 10
#: The marks before a conversation are short.
_START = 64 * 1024
_MESSAGE = re.compile(rb'"type": ?"(?:user|assistant)"')
_VERSION = re.compile(r"\d+(?:\.\d+)+(?:-[0-9A-Za-z.-]+)?")
#: Identity of a harness session that may have started this Server. A child
#: that inherits it believes that it runs inside that other session.
_INHERITED = frozenset({
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS", "CLAUDE_CODE_SSE_PORT",
    "CODEX_THREAD_ID", "CODEX_CI", "CODEX_SANDBOX", "CODEX_SANDBOX_NETWORK_DISABLED", "CODEX_INTERNAL_ORIGINATOR_OVERRIDE",
    "ANTIGRAVITY_AGENT", "ANTIGRAVITY_AGENTAPI_EXE", "ANTIGRAVITY_APP_DATA_DIR", "ANTIGRAVITY_CONVERSATION_ID",
    "ANTIGRAVITY_CSRF_TOKEN", "ANTIGRAVITY_LS_ADDRESS", "ANTIGRAVITY_LS_VERSION", "ANTIGRAVITY_PROJECT_ID",
    "ANTIGRAVITY_ROOT_CONVERSATION_ID", "ANTIGRAVITY_SOURCE_METADATA", "ANTIGRAVITY_TRAJECTORY_ID",
})


def search_path(environment=None) -> str:
    environment = os.environ if environment is None else environment
    folders = [item for item in environment.get("PATH", "").split(os.pathsep) if os.path.isabs(item)]
    folders += [str(Path(item).expanduser()) for item in _FOLDERS]
    return os.pathsep.join(dict.fromkeys(folders))


def terminal_environment(environment=None) -> dict[str, str]:
    """The person's environment, without Nexus settings or a parent session."""
    source = dict(os.environ if environment is None else environment)
    result = {name: value for name, value in source.items()
              if not name.startswith(("OKTO_NEXUS_", "OKTO_CONSOLE_", "OKTO_COMPANION_")) and name not in _INHERITED}
    result.update(PATH=search_path(source), TERM="xterm-256color", COLORTERM="truecolor")
    if not any(source.get(name) for name in ("LC_ALL", "LC_CTYPE", "LANG")):
        result["LANG"] = "en_US.UTF-8"
    return result


def claude_home() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser()


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or "~/.codex").expanduser()


def antigravity_home() -> Path:
    return Path("~/.gemini/antigravity-cli").expanduser()


def pi_sessions() -> Path:
    home = Path(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent").expanduser()
    return Path(os.environ.get("PI_CODING_AGENT_SESSION_DIR") or home / "sessions").expanduser()


class InstalledHarnesses:
    def __init__(self) -> None:
        self._versions: dict[str, tuple[object, str | None]] = {}
        self._with_messages: set[Path] = set()

    def executable(self, harness: str) -> str | None:
        return shutil.which(_COMMANDS[harness], path=search_path()) if harness in _COMMANDS else None

    def command(self, harness: str, program: str) -> tuple[str, ...]:
        """How to start the installed program for an agent."""
        companion = _COMPANIONS.get(harness)
        if companion is None:
            return (program,)
        return (sys.executable, "-I", "-S", str(Path(__file__).with_name("companions") / companion), program)

    def version(self, harness: str) -> str | None:
        """What the installed program prints. It runs again only after an update."""
        program = self.executable(harness)
        if program is None:
            return None
        try:
            real = os.path.realpath(program)
            state = os.stat(real)
            installed = (real, state.st_mtime_ns, state.st_size)
            if harness not in self._versions or self._versions[harness][0] != installed:
                output = subprocess.run([program, "--version"], capture_output=True, timeout=_VERSION_SECONDS,
                                        stdin=subprocess.DEVNULL, env=terminal_environment(), check=False).stdout
                found = _VERSION.search(output[:1024].decode("utf-8", "replace"))
                self._versions[harness] = (installed, found.group() if found else None)
        except (OSError, subprocess.SubprocessError):
            return None
        return self._versions[harness][1]

    def extension(self, harness: str) -> str | None:
        return str(Path(__file__).with_name("pi_console.ts")) if harness == "pi" else None

    @staticmethod
    def _claude_files(native_session_id: str) -> list[Path]:
        return list((claude_home() / "projects").glob(f"*/{native_session_id}.jsonl"))

    def _has_messages(self, path: Path) -> bool:
        """Claude Code can write its own marks in the file before the first message."""
        if path not in self._with_messages:
            try:
                with path.open("rb") as stream:
                    start = stream.read(_START + 1)
            except OSError:
                return False
            if len(start) <= _START and not _MESSAGE.search(start):
                return False
            self._with_messages.add(path)
        return True

    def spent(self, harness: str, native_session_id: str) -> bool:
        """Claude Code refuses to start a session with an identity that has a file."""
        return harness == "claude_code" and bool(self._claude_files(native_session_id))

    def has_history(self, harness: str, native_session_id: str, directory: str) -> bool:
        if harness == "claude_code":
            return any(self._has_messages(path) for path in self._claude_files(native_session_id))
        if harness == "codex":
            return any((codex_home() / "sessions").glob(f"*/*/*/rollout-*-{native_session_id}.jsonl"))
        if harness == "antigravity":
            return (antigravity_home() / "conversations" / f"{native_session_id}.db").is_file()
        if harness == "pi":
            root, name = pi_sessions(), f"*_{native_session_id}.jsonl"
            return any(root.glob("*/" + name)) or any(root.glob(name))
        return False
