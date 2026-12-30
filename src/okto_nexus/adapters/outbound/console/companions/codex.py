"""Run Codex for one persistent agent.

Codex gets an app server of its own, and this program is a client of it. The
terminal of Codex is a second client. A message from Nexus therefore enters the
conversation as input of the server, and no key is ever pressed for it.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import TICK, Inbox, Report, print_answer, stop, stop_on_signals, write_private  # noqa: E402

_SECONDS = 15.0
_CLIENT = {"clientInfo": {"name": "okto_nexus", "title": "Okto Nexus", "version": "1"}}
#: A resumed conversation keeps the developer instructions of its first message.
#: What a start hook prints is always added, so these are the present ones.
_START = 'cat "$OKTO_COMPANION_TEXT"'
#: A message from Nexus is not a request that the person typed.
_REQUEST = ('cat > "$OKTO_CONSOLE_SESSION.asked"; grep -q "received through Okto Nexus" "$OKTO_CONSOLE_SESSION.asked" '
            '|| mv -f "$OKTO_CONSOLE_SESSION.asked" "$OKTO_CONSOLE_SESSION.prompt"; rm -f "$OKTO_CONSOLE_SESSION.asked"')


def _toml(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _setting(name: str, value: str) -> list[str]:
    return ["--config", f"{name}={value}"]


def _hooks(request: dict) -> dict[str, str]:
    return ({"SessionStart": _START} if request["instructions"] else {}) | ({} if request["turn"] else {"UserPromptSubmit": _REQUEST})


def _hook_settings(hooks: dict[str, str]) -> list[str]:
    result = []
    for event, command in hooks.items():
        whole = ",additionalContextLimit=0" if event == "SessionStart" else ""  # Codex shortens a long text otherwise.
        result += _setting(f"hooks.{event}", f'[{{hooks=[{{type="command",command={_toml(command)},timeout=10{whole}}}]}}]')
    return result


def _trust(program: str, hooks: dict[str, str]) -> list[str]:
    """Trust the hooks of Nexus and no other one.

    Codex runs a hook only when the person trusted its exact content. It tells the
    mark of each hook, so this names the marks of the hooks above. The hooks of
    the person and of the project keep the trust that they have."""
    if not hooks:
        return []
    process = subprocess.Popen([program, "app-server", *_hook_settings(hooks)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    timer = threading.Timer(_SECONDS, process.kill)
    timer.start()
    marks = {}
    try:
        for message in ({"id": 1, "method": "initialize", "params": _CLIENT}, {"method": "initialized"},
                        {"id": 2, "method": "hooks/list", "params": {"cwds": [os.getcwd()]}}):
            process.stdin.write(json.dumps(message) + "\n")
        process.stdin.flush()
        for line in process.stdout:
            answer = json.loads(line)
            if answer.get("id") == 2:
                for folder in answer["result"]["data"]:
                    marks |= {hook["key"]: hook["currentHash"] for hook in folder["hooks"]
                              if hook.get("source") == "sessionFlags" and hook.get("command") in hooks.values()}
                break
    except (OSError, ValueError, KeyError, TypeError):
        pass  # Codex then does not run them. The conversation still works.
    finally:
        timer.cancel()
        stop(process)
    trusted = ",".join(f"{_toml(key)}={{trusted_hash={_toml(mark)}}}" for key, mark in marks.items())
    return _setting("hooks.state", f"{{{trusted}}}") if marks else []


def _nexus(request: dict) -> list[str]:
    """The Nexus tools. Codex reads the key from the environment."""
    if not request["tools"]:
        return []
    return _setting("mcp_servers.okto-nexus-agent",
                    f'{{url={_toml(os.environ["OKTO_CONSOLE_URL"])},env_http_headers={{"x-api-key"="OKTO_CONSOLE_KEY"}},'
                    'default_tools_approval_mode="approve"}')


#: Without a terminal, nobody can say yes. Codex then continues without the permission.
_REFUSALS = {
    "item/commandExecution/requestApproval": {"decision": "decline"},
    "item/fileChange/requestApproval": {"decision": "decline"},
    "item/permissions/requestApproval": {"permissions": {}},
    "item/tool/requestUserInput": {"answers": {}},
    "mcpServer/elicitation/request": {"action": "decline"},
}


class Refused(Exception):
    """The server did not do what this program asked."""


class Server:
    """The small part of WebSocket that the app server needs, over its Unix socket."""

    def __init__(self, path: str) -> None:
        self._socket = socket.socket(socket.AF_UNIX)
        self._socket.settimeout(_SECONDS)
        self._socket.connect(path)
        key = base64.b64encode(os.urandom(16)).decode()
        self._socket.sendall(("GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                              f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
        self._stream = self._socket.makefile("rb")
        if b" 101 " not in self._stream.readline():
            raise OSError("The app server refused the connection.")
        while self._stream.readline().strip():
            pass
        self._socket.settimeout(None)
        self._write, self._changed = threading.Lock(), threading.Condition()
        self._answers: dict[int, dict] = {}
        self._number = 0
        self.alive = True

    def _frame(self, kind: int, data: bytes) -> None:
        size = len(data)
        head = bytes([0x80 | kind]) + (bytes([0x80 | size]) if size < 126 else
                                       bytes([0x80 | 126]) + struct.pack(">H", size) if size < 65536 else
                                       bytes([0x80 | 127]) + struct.pack(">Q", size))
        mask = os.urandom(4)
        repeated = (mask * (size // 4 + 1))[:size]
        masked = (int.from_bytes(data, "big") ^ int.from_bytes(repeated, "big")).to_bytes(size, "big")
        with self._write:
            self._socket.sendall(head + mask + masked)

    def _messages(self):
        text = b""
        while len(head := self._stream.read(2)) == 2:
            size = head[1] & 0x7F
            if size >= 126:
                size = int.from_bytes(self._stream.read(2 if size == 126 else 8), "big")
            data, kind = self._stream.read(size), head[0] & 0x0F
            if kind == 8:
                return
            if kind == 9:
                self._frame(10, data)
            elif kind in (0, 1):
                text += data
                if head[0] & 0x80:
                    yield json.loads(text)
                    text = b""

    def listen(self, tell, *, refuse: bool) -> None:
        """Give each notification to ``tell`` until the server ends."""
        try:
            for message in self._messages():
                if "method" not in message:
                    with self._changed:
                        self._answers[message.get("id")] = message
                        self._changed.notify_all()
                elif "id" not in message:
                    tell(message["method"], message.get("params") or {})
                elif refuse:  # In a terminal, the person answers.
                    answer = _REFUSALS.get(message["method"])
                    self._say({"id": message["id"], **({"result": answer} if answer else {
                        "error": {"code": -32601, "message": "Nobody is here to answer."}})})
        except (OSError, ValueError):
            pass
        with self._changed:
            self.alive = False
            self._changed.notify_all()

    def _say(self, message: dict) -> None:
        self._frame(1, json.dumps(message).encode())

    def ask(self, method: str, **params) -> dict:
        with self._changed:
            self._number += 1
            number = self._number
        try:
            self._say({"id": number, "method": method, "params": params})
        except OSError as error:
            raise Refused(str(error)) from error
        with self._changed:
            self._changed.wait_for(lambda: number in self._answers or not self.alive, _SECONDS)
            answer = self._answers.pop(number, {})
        if "result" not in answer:
            raise Refused((answer.get("error") or {}).get("message") or "Codex did not answer.")
        return answer["result"]

    def greet(self) -> None:
        self.ask("initialize", **_CLIENT)
        self._say({"method": "initialized"})


_SANDBOXES = {"readOnly": "read-only", "workspaceWrite": "workspace-write", "dangerFullAccess": "danger-full-access"}


def _open(server: Server, request: dict) -> str:
    """Start, continue or copy a conversation, with the present settings of the agent."""
    earlier = request["session"] or request["copy"]
    if earlier is None:
        return server.ask("thread/start", cwd=os.getcwd(), ephemeral=not request["keep"])["thread"]["id"]
    # A conversation keeps the settings of its last turn. It must get what a new one would get now.
    new = server.ask("thread/start", cwd=os.getcwd(), ephemeral=True)
    server.ask("thread/unsubscribe", threadId=new["thread"]["id"])
    settings = {"model": new["model"], "approvalPolicy": new["approvalPolicy"], "approvalsReviewer": new["approvalsReviewer"]}
    if sandbox := _SANDBOXES.get(new["sandbox"]["type"]):
        settings["sandbox"] = sandbox
    if new.get("reasoningEffort"):
        settings["config"] = {"model_reasoning_effort": new["reasoningEffort"]}
    try:
        return server.ask("thread/resume" if request["session"] else "thread/fork", threadId=earlier, cwd=os.getcwd(),
                          excludeTurns=True, **settings)["thread"]["id"]
    except Refused as error:
        if "active writer" not in str(error):
            raise
        raise Refused("This conversation is open in another Codex terminal, or the background server of Codex still keeps "
                      "it. Close it there. If no other Codex works, codex app-server daemon stop releases it.") from None


class Conversation:
    """Which conversation the terminal shows, and what it does."""

    def __init__(self, server: Server) -> None:
        self._server, self._report = server, Report()
        self._folders: dict[str, str | None] = {}
        self._current: str | None = None
        self._unknown: list[tuple[str, dict]] = []

    def opened(self, identity: str) -> None:
        self._folders[identity] = os.getcwd()
        self._show(identity)
        self._report.state("idle")

    def _show(self, identity: str) -> None:
        self._current = identity
        self._report.conversation(identity, self._folders[identity] or os.getcwd())

    def _keep(self, thread: dict) -> str | None:
        """Codex also starts conversations for its own work, for example for a title."""
        own = not thread.get("ephemeral") and thread.get("threadSource") in (None, "user") and not isinstance(thread.get("source"), dict)
        self._folders[thread["id"]] = str(thread.get("cwd") or os.getcwd()) if own else None
        return thread["id"] if own else None

    def tell(self, method: str, params: dict) -> None:
        if method == "thread/started" and self._keep(params["thread"]):
            self._show(params["thread"]["id"])
        elif method == "thread/status/changed":
            identity, status = params["threadId"], params.get("status") or {}
            if identity not in self._folders:
                self._unknown.append((identity, status))  # Only another thread can ask the server.
            elif self._folders[identity] is not None:
                self._status(identity, status)

    def _status(self, identity: str, status: dict) -> None:
        if status.get("type") == "active" and identity != self._current:
            self._show(identity)
        if identity == self._current and status.get("type") != "notLoaded":
            self._report.state("idle" if status.get("type") != "active" else "asks" if status.get("activeFlags") else "working")

    def look(self) -> None:
        """The person chose an earlier conversation inside Codex."""
        while self._unknown:
            identity, status = self._unknown.pop(0)
            if identity in self._folders:
                continue
            try:
                found = self._server.ask("thread/read", threadId=identity)["thread"]
            except Refused:
                continue
            if self._keep(found):
                self._show(identity)
                self._status(identity, status)

    def give(self, text: str) -> bool:
        """The message starts a turn, or enters the one that runs."""
        if self._current is None:
            return False
        try:
            self._server.ask("turn/start", threadId=self._current, input=[{"type": "text", "text": text}])
        except Refused:
            return False
        return True


def _connect(path: str, process) -> Server:
    until = time.monotonic() + _SECONDS
    while True:
        try:
            return Server(path)
        except OSError:
            if process.poll() is not None or time.monotonic() > until:
                raise
            time.sleep(0.05)


@contextlib.contextmanager
def _server(program: str, request: dict, folder: str, settings: list[str]):
    """The app server of this agent. It ends together with this program."""
    path = os.path.join(folder, "s")
    with open(os.path.join(folder, "log"), "w+") as log:
        process = subprocess.Popen([program, "app-server", "--listen", f"unix://{path}", *settings, *_nexus(request)],
                                   stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        try:
            try:
                server = _connect(path, process)
            except OSError:
                log.seek(0)
                raise Refused("Codex could not start its server.\n" + log.read()[-2000:]) from None
            yield server
        finally:
            stop(process)


def terminal(program: str, request: dict, folder: str, settings: list[str]) -> int:
    # A key of the person belongs to the terminal of Codex, not to its server.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with _server(program, request, folder, settings) as server:
        conversation = Conversation(server)
        threading.Thread(target=server.listen, args=(conversation.tell,), kwargs={"refuse": False}, daemon=True).start()
        server.greet()
        identity = None
        if request["session"] or request["copy"]:
            identity = _open(server, request)
            conversation.opened(identity)
        signal.signal(signal.SIGINT, signal.SIG_DFL)
        screen = subprocess.Popen([program, *(["resume", identity] if identity else []),
                                   "--remote", f"unix://{os.path.join(folder, 's')}"])
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        inbox, held = Inbox(), None
        try:
            while True:
                try:
                    return screen.wait(TICK)
                except subprocess.TimeoutExpired:
                    pass
                if not server.alive:
                    stop(screen)
                    raise Refused("\r\nThe server of Codex stopped. Open the terminal again to continue.")
                conversation.look()
                held = held or inbox.take()
                if held and conversation.give(held):
                    held = None
        finally:
            stop(screen)


class Turn:
    """One request and its answer."""

    def __init__(self) -> None:
        self.done = threading.Event()
        self.session: str | None = None
        self.text, self.problem = "", None

    def tell(self, method: str, params: dict) -> None:
        if self.session is None or params.get("threadId") != self.session:
            return
        if method == "item/completed" and params["item"].get("type") == "agentMessage":
            self.text = params["item"].get("text") or ""
        elif method == "turn/completed":
            end = params["turn"]
            if end.get("status") != "completed":
                self.problem = (end.get("error") or {}).get("message") or "Codex stopped."
            self.done.set()


def turn(program: str, request: dict, folder: str, settings: list[str]) -> int:
    """One request without a terminal, from the input of this program."""
    result = Turn()
    with _server(program, request, folder, settings) as server:
        def listen():
            server.listen(result.tell, refuse=True)
            result.done.set()

        threading.Thread(target=listen, daemon=True).start()
        server.greet()
        result.session = _open(server, request)
        server.ask("turn/start", threadId=result.session, input=[{"type": "text", "text": sys.stdin.read()}])
        result.done.wait()
        if not server.alive:
            result.problem = "The server of Codex stopped."
    failed = result.problem is not None or not result.text
    print_answer(result.problem or result.text, session=result.session if request["keep"] else None, failed=failed)
    return int(failed)


def main() -> int:
    program, request = sys.argv[1], json.loads(sys.argv[2])
    stop_on_signals()
    folder = tempfile.mkdtemp(prefix="okto-")
    try:
        os.environ["OKTO_COMPANION_TEXT"] = os.path.join(folder, "text")
        write_private(os.environ["OKTO_COMPANION_TEXT"],
                      "These are the present instructions of Okto Nexus for this session. They replace earlier ones.\n\n"
                      + request["instructions"])
        hooks = _hooks(request)
        # The terminal of Codex cannot change permissions when it resumes, so the server gets all settings.
        settings = [*_hook_settings(hooks), *_trust(program, hooks)]
        for name, value in request["settings"].items():
            settings += _setting(name, _toml(value))
        return (turn if request["turn"] else terminal)(program, request, folder, settings)
    except Refused as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
