"""Find installed harnesses and the conversations they keep on disk."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

_COMMANDS = {"claude_code": "claude", "pi": "pi"}
#: Usual install folders. A Server started by the desktop or by a service often
#: has a shorter PATH than the person's shell.
_FOLDERS = ("~/.local/bin", "~/.claude/local", "~/.pi/agent/bin", "/opt/homebrew/bin",
            "/usr/local/bin", "~/.npm-global/bin", "~/.bun/bin")
#: Identity of a harness session that may have started this Server. A child
#: that inherits it believes that it runs inside that other session.
_INHERITED = frozenset({
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS", "CLAUDE_CODE_SSE_PORT",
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
              if not name.startswith(("OKTO_NEXUS_", "OKTO_CONSOLE_")) and name not in _INHERITED}
    result.update(PATH=search_path(source), TERM="xterm-256color", COLORTERM="truecolor")
    if not any(source.get(name) for name in ("LC_ALL", "LC_CTYPE", "LANG")):
        result["LANG"] = "en_US.UTF-8"
    return result


class InstalledHarnesses:
    def executable(self, harness: str) -> str | None:
        return shutil.which(_COMMANDS[harness], path=search_path()) if harness in _COMMANDS else None

    def extension(self, harness: str) -> str | None:
        return str(Path(__file__).with_name("pi_console.ts")) if harness == "pi" else None

    def has_history(self, harness: str, native_session_id: str, directory: str) -> bool:
        if harness == "claude_code":
            root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude").expanduser() / "projects"
            return any(root.glob(f"*/{native_session_id}.jsonl"))
        if harness == "pi":
            home = Path(os.environ.get("PI_CODING_AGENT_DIR") or "~/.pi/agent").expanduser()
            root = Path(os.environ.get("PI_CODING_AGENT_SESSION_DIR") or home / "sessions").expanduser()
            name = f"*_{native_session_id}.jsonl"
            return any(root.glob("*/" + name)) or any(root.glob(name))
        return False
