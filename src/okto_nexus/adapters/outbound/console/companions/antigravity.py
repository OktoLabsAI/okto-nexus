"""Run Antigravity for one persistent agent.

Antigravity reads tools, hooks and rules from each folder of its workspace. This
program gives it one more folder, so nothing changes in the project or in the
settings of the person. The hooks and the window title tell what Antigravity does.

It has no other way in while it waits for its person, so this program holds the
terminal and types a message there. It does that only while Antigravity says that
it is idle and nothing that the person typed is in the prompt. An Enter can then
never accept a question. A message during the work goes in through a hook.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import re
import select
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (  # noqa: E402
    TICK,
    Inbox,
    Report,
    helper,
    print_answer,
    stop,
    stop_on_signals,
    write_private,
)

_SERVER = "okto-nexus-agent"
#: The model sees these at once. It looks up the other Nexus tools when it needs them.
_FIRST_TOOLS = ("agent_list", "message_create", "inbox_pull", "inbox_history", "handoff_create", "handoff_claim",
                "handoff_complete", "handoff_reject")
_IDLE, _WORKING, _ASKS = "idle", "working", "asks"
_STEP_SECONDS, _FORK_SECONDS = 10.0, 30.0
#: Antigravity gives the same state while it starts and while it asks about the folder.
_QUESTION_SECONDS = 4.0
_KEY_SECONDS = 0.4
#: What a terminal sends by itself: positions, colours, focus, the mouse.
_NOT_TYPED = re.compile(rb"\x1b\[[?>=]?[\d;]*[Rcn$yt]|\x1b\[\?[\d;]*u|\x1b\[[IO]|\x1b\[<[\d;]+[Mm]|\x1b[\]P].*?(?:\x07|\x1b\\)", re.DOTALL)
_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _home() -> str:
    return os.path.expanduser("~/.gemini/antigravity-cli")


def _command(*parts: str) -> str:
    return "exec " + shlex.join(parts)


def _fill(folder: str, request: dict) -> None:
    """The folder that Antigravity reads beside the project."""
    settings = os.path.join(folder, ".agents")
    os.makedirs(os.path.join(settings, "rules"), mode=0o700, exist_ok=True)

    def hook(event: str) -> list[dict]:
        return [{"type": "command", "command": _command(*helper("antigravity_hook.py"), event), "timeout": 10}]

    tools = {_SERVER: {"command": helper("nexus_tools.py")[0], "args": list(helper("nexus_tools.py")[1:]),
                       "tools": {name: {"eager": True} for name in _FIRST_TOOLS}}} if request["tools"] else {}
    for name, content in (
            ("hooks.json", json.dumps({"okto-nexus": {
                "PreInvocation": hook("PreInvocation"),
                "PreToolUse": [{"matcher": "call_mcp_tool|mcp_.*|read_file", "hooks": hook("PreToolUse")}]}})),
            ("mcp_config.json", json.dumps({"mcpServers": tools})),
            ("rules/okto-nexus.md", "---\ntrigger: always_on\ndescription: This agent in Okto Nexus\n---\n"
             + request["instructions"] + "\n" if request["instructions"] else "")):
        path = os.path.join(settings, name)
        if content:
            write_private(path, content)
        else:
            with contextlib.suppress(OSError):
                os.unlink(path)


class Watch:
    """What the hooks and the window title of Antigravity say."""

    def __init__(self, folder: str, readable: list[str]) -> None:
        self._report = Report()
        self._readable = readable
        self._lock = threading.Lock()
        self._socket = socket.socket(socket.AF_UNIX)
        path = os.path.join(folder, "s")
        self._socket.bind(path)
        self._socket.listen(16)
        os.environ["OKTO_COMPANION_SOCKET"] = path
        self.conversation: str | None = None
        self.state: str | None = None
        #: Since when Antigravity starts, or asks if the person trusts the folder.
        self.question: float | None = None
        self.tools = False
        #: A message that waits for the next hook or for an idle prompt.
        self.held: str | None = None
        #: How many characters of the person wait in the prompt. ``None``: another key makes this unknown.
        self.draft: int | None = 0
        #: The conversation is still the original one while its copy starts.
        self.copying = False

    def start(self) -> None:
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        while True:
            client, _ = self._socket.accept()
            with client, contextlib.suppress(OSError, ValueError, UnicodeDecodeError):
                client.settimeout(2)
                data = b"".join(iter(lambda c=client: c.recv(64 * 1024), b""))
                event, _, body = data.partition(b"\n")
                client.sendall(self._answer(event.decode(), json.loads(body)).encode())

    def _answer(self, event: str, data: dict) -> str:
        with self._lock:
            if event == "Title":
                self._title(data)
                return "Antigravity"
            if event == "Tools":
                self.tools = True
            elif event == "PreToolUse":
                return json.dumps(self._permission(data.get("toolCall") or {}))
            elif event == "PreInvocation":
                text = data.get("lastUserInput")
                if isinstance(text, str) and text.strip():
                    self._report.request(text)
                if self.held is not None:
                    message, self.held = self.held, None
                    return json.dumps({"injectSteps": [{"userMessage": message}]})
            return "{}"

    def _permission(self, call: dict) -> dict:
        """The tools of Nexus and the files of a message need no question. A rule of the person still counts."""
        name, given = str(call.get("name") or ""), call.get("args") or {}
        nexus = name.startswith(f"mcp_{_SERVER}_") or (name == "call_mcp_tool" and given.get("ServerName") == _SERVER)
        attached = name == "read_file" and self._attached(given.get("Path"))
        return {"decision": "auto_approve"} if nexus or attached else {}

    def _attached(self, path) -> bool:
        if not isinstance(path, str) or not os.path.isabs(path):
            return False
        real = os.path.realpath(path)
        return any(real.startswith(item) if item.endswith("/") else real == item for item in self._readable)

    def _title(self, data: dict) -> None:
        said, conversation = data.get("agent_state"), data.get("conversation_id") or None
        if said != "initializing":
            if self.question is not None:
                self.draft = 0  # The question took the keys.
            self.question = None
        elif self.question is None:
            self.question = time.monotonic()
        state = (_ASKS if self.question is not None or data.get("tool_confirmation_pending") else
                 _IDLE if said == "idle" else None if said == "authenticating" else _WORKING)
        if (state == _WORKING and self.state != _WORKING) or conversation != self.conversation:
            self.draft = 0
        self.state, self.conversation = state, conversation
        if conversation and not self.copying:
            self._report.conversation(conversation, str(data.get("cwd") or os.getcwd()))
        if state:
            self._report.state(state)

    def asks_for_trust(self) -> bool:
        since = self.question
        return since is not None and time.monotonic() - since > _QUESTION_SECONDS

    def take_held(self) -> str | None:
        """The message for the prompt, when Enter can only send it."""
        with self._lock:
            if self.held is None or self.state != _IDLE or self.draft != 0:
                return None
            message, self.held = self.held, None
            self.state = _WORKING  # Until Antigravity tells its state again.
            return message

    def typed(self, keys: bytes) -> None:
        """An Enter of this program must never send, or change, what the person writes."""
        with self._lock:
            if self.draft is None:
                return
            if not keys.strip(b"\x7f"):
                self.draft = max(0, self.draft - len(keys))
            elif re.search(rb"[\x00-\x1f\x7f]", keys):
                self.draft = None
            else:
                self.draft += len(keys.decode("utf-8", "ignore")) or 1

    def hold(self, inbox: Inbox) -> None:
        with self._lock:
            if self.held is None and (self.state == _WORKING or (self.state == _IDLE and self.draft == 0)):
                self.held = inbox.take()
            else:
                inbox.close()  # The message then waits in Nexus, where the person sees it.


class Screen:
    """Antigravity in a terminal of its own, inside the terminal of Nexus."""

    def __init__(self, command: list[str], watch: Watch, *, copy: bool, tools: bool, hidden: bool = False) -> None:
        import pty

        self._watch, self._copy, self._tools, self._hidden = watch, copy, tools, hidden
        watch.copying = copy
        self._pid, self._inner = pty.fork()
        if self._pid == 0:
            try:
                os.execv(command[0], command)
            finally:
                os._exit(127)
        os.set_blocking(self._inner, False)
        self._input = bytearray()
        #: The keys of the person wait here while this program types.
        self._keys: bytearray | None = None
        self._steps = self._prepare()
        self._until: tuple = (lambda: False, 0.0)
        self._ready = False
        self.problem: str | None = None
        self.code: int | None = None
        self._resize()

    def _resize(self, *_) -> None:
        size = struct.pack("HHHH", 40, 120, 0, 0)
        if not self._hidden:
            with contextlib.suppress(OSError):
                size = fcntl.ioctl(0, termios.TIOCGWINSZ, size)
        with contextlib.suppress(OSError):
            fcntl.ioctl(self._inner, termios.TIOCSWINSZ, size)

    # -- what this program types ------------------------------------------

    def _enter(self, data: bytes):
        self._input += data
        yield lambda: False, _KEY_SECONDS  # The menu of a command needs a moment.
        self._input += b"\r"

    def _prepare(self):
        """Steps before the person uses the prompt. Each one waits for a condition or for a time."""
        watch = self._watch
        # The person answers the question about the folder. Without a terminal, nobody can.
        yield lambda: watch.state == _IDLE or (self._hidden and watch.asks_for_trust()), _FORK_SECONDS if self._hidden else None
        if watch.state != _IDLE:
            self.problem = ("Antigravity asks if you trust the project folder. Open the terminal of this agent and answer there."
                            if watch.question is not None else "Antigravity did not start.")
            return
        self._keys = bytearray()
        if self._copy:
            original = watch.conversation
            yield from self._enter(b"/fork")
            yield lambda: watch.conversation not in (None, original), _STEP_SECONDS
            if watch.conversation in (None, original):
                self.problem = "Antigravity did not copy the conversation."
                return
            watch.copying = False
            watch._report.conversation(watch.conversation, os.getcwd())
        if self._tools and not self._hidden:
            # Antigravity connects its tools with the first message, too late for the first answer.
            yield from self._enter(b"/mcp")
            yield lambda: watch.tools, _STEP_SECONDS
            yield lambda: False, _KEY_SECONDS
            self._input += b"\x1b"
            yield lambda: False, _KEY_SECONDS
        self._ready = True

    def _say(self, message: str):
        self._keys = bytearray()
        yield from self._enter(b"\x1b[200~" + _CONTROLS.sub("", message).encode() + b"\x1b[201~")

    def _advance(self) -> None:
        condition, end = self._until
        while self._steps is not None and (condition() or (end is not None and time.monotonic() >= end)):
            try:
                condition, seconds = next(self._steps)
                end = None if seconds is None else time.monotonic() + seconds
            except StopIteration:
                self._steps = None
                if self._keys:
                    self._typed(bytes(self._keys))
                self._keys = None
        self._until = (condition, end)

    # -- the person ---------------------------------------------------------

    def _typed(self, data: bytes) -> None:
        self._input += data
        if keys := _NOT_TYPED.sub(b"", data):
            self._watch.typed(keys)

    def _person(self, data: bytes) -> None:
        if self._keys is not None:
            self._keys += data
        else:
            self._typed(data)

    # -- the loop -----------------------------------------------------------

    def run(self, inbox: Inbox | None) -> int:
        reading = [self._inner] if self._hidden else [self._inner, 0]
        while self.problem is None and not (self._hidden and self._steps is None):
            readable, writable, _ = select.select(reading, [self._inner] if self._input else [], [], TICK)
            if self._inner in readable:
                try:
                    data = os.read(self._inner, 64 * 1024)
                except BlockingIOError:
                    data = None
                except OSError:  # It ended.
                    data = b""
                if data == b"":
                    break
                if data and not self._hidden:
                    while data:
                        data = data[os.write(1, data):]
            if 0 in readable:
                data = os.read(0, 64 * 1024)
                if not data:
                    break
                self._person(data)
            self._advance()
            if self._ready and self._steps is None and inbox is not None:
                self._watch.hold(inbox)
                message = self._watch.take_held()
                if message is not None:
                    self._steps, self._until = self._say(message), (lambda: True, None)
                    self._advance()
            if writable or self._input:
                with contextlib.suppress(BlockingIOError):
                    try:
                        del self._input[:os.write(self._inner, self._input)]
                    except BlockingIOError:
                        raise
                    except OSError:
                        break
        return self._end()

    def _end(self) -> int:
        """Collect Antigravity. It gets time to save when this program stops first."""
        for number, seconds in ((None, 0.3), (signal.SIGHUP, 1.5), (signal.SIGTERM, 1.0), (signal.SIGKILL, 1.0)):
            if number is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(self._pid, number)
            until = time.monotonic() + seconds
            while self.code is None and time.monotonic() < until:
                with contextlib.suppress(OSError):  # It must not wait for a reader.
                    os.read(self._inner, 64 * 1024)
                done, status = os.waitpid(self._pid, os.WNOHANG)
                if done:
                    self.code = os.waitstatus_to_exitcode(status) if number is None else 0
                else:
                    time.sleep(0.02)
        os.close(self._inner)
        return self.code or 0


def _settings(request: dict, *, title: bool) -> list[str]:
    settings = dict(request["settings"])
    if title:
        settings["title"] = {"type": "command", "command": _command(*helper("antigravity_hook.py"), "Title")}
    return ["--settings", json.dumps(settings)] if settings else []


def _screen_command(program: str, request: dict, folder: str, conversation: str | None) -> list[str]:
    return [program, "--no-server", "--add-dir", folder, *_settings(request, title=True), *request["options"],
            *(["--conversation", conversation] if conversation else [])]


def terminal(program: str, request: dict, folder: str, watch: Watch) -> int:
    import tty

    saved = termios.tcgetattr(0) if os.isatty(0) else None
    screen = Screen(_screen_command(program, request, folder, request["session"] or request["copy"]), watch,
                    copy=request["session"] is None and request["copy"] is not None, tools=request["tools"])
    watch.start()
    signal.signal(signal.SIGWINCH, screen._resize)
    try:
        if saved is not None:
            tty.setraw(0)
        code = screen.run(Inbox())
    except SystemExit:
        screen._end()
        raise
    finally:
        if saved is not None:
            termios.tcsetattr(0, termios.TCSANOW, saved)
    if screen.problem:
        print("\r\n" + screen.problem, file=sys.stderr)
        return 1
    return code


def _copy(program: str, request: dict, folder: str, watch: Watch) -> str | None:
    """Antigravity copies a conversation only in its terminal, so nobody sees this one."""
    screen = Screen(_screen_command(program, request, folder, request["copy"]), watch, copy=True, tools=False, hidden=True)
    watch.start()
    try:
        screen.run(None)
    except SystemExit:
        screen._end()
        raise
    if screen.problem:
        print(screen.problem, file=sys.stderr)
        return None
    return watch.conversation


def _forget(program: str, conversation: str) -> None:
    """A separate session keeps nothing. This removes only the conversation that it started."""
    subprocess.run([program, "conversations", "clean", "--yes", conversation], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False, timeout=_STEP_SECONDS)
    shutil.rmtree(os.path.join(_home(), "brain", str(uuid.UUID(conversation))), ignore_errors=True)


def turn(program: str, request: dict, folder: str, watch: Watch) -> int:
    """One request without a terminal, from the input of this program."""
    conversation, started = request["session"], None
    if conversation is None and request["copy"]:
        conversation = _copy(program, request, folder, watch)
        if conversation is None:
            return 1
    else:
        watch.start()
    process = subprocess.Popen(
        [program, "--add-dir", folder, *_settings(request, title=False), "--input-format", "stream-json",
         "--output-format", "stream-json", *request["options"], *(["--conversation", conversation] if conversation else [])],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    result: dict = {}
    try:
        with contextlib.suppress(BrokenPipeError):
            process.stdin.write(json.dumps({"event": "user", "message": {"content": sys.stdin.read()}}) + "\n")
            process.stdin.close()
        for line in process.stdout:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("event") == "init":
                started = event.get("conversation_id") or started
            elif event.get("event") == "result":
                result = event.get("result") or {}
        code = process.wait()
    finally:
        stop(process)
        if started and not request["keep"]:
            with contextlib.suppress(OSError, ValueError, subprocess.SubprocessError):
                _forget(program, started)
    text = (result.get("response") or "").strip()
    failed = code != 0 or result.get("status") != "SUCCESS" or not text
    if started or result:  # Without both, Antigravity said on the error output why it did not start.
        print_answer(str(result.get("error") or text) if failed else text, failed=failed,
                     session=(result.get("conversation_id") or started or conversation) if request["keep"] else None)
    return code


def main() -> int:
    program, request = sys.argv[1], json.loads(sys.argv[2])
    stop_on_signals()
    private = tempfile.mkdtemp(prefix="okto-")
    try:
        # A conversation keeps the folder in its workspace, so the agent always uses the same one.
        folder = os.environ.get("OKTO_CONSOLE_FOLDER") if request["keep"] else None
        folder = folder or os.path.join(private, "agent")
        _fill(folder, request)
        watch = Watch(private, request["readable"])
        return (turn if request["turn"] else terminal)(program, request, folder, watch)
    finally:
        shutil.rmtree(private, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
