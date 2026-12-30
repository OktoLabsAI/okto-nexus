"""Give the Nexus tools to a harness that starts each MCP server as a program.

The address and the key of the agent stay in the environment. A harness would
write them to a file when it connects to the Server itself.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import urllib.request

_SECONDS = 600


class Tools:
    def __init__(self) -> None:
        self._url, self._key = os.environ["OKTO_CONSOLE_URL"], os.environ["OKTO_CONSOLE_KEY"]
        self._session: dict[str, str] = {}
        self._lock = threading.Lock()

    def _give(self, message: dict) -> None:
        with self._lock:
            sys.stdout.write(json.dumps(message) + "\n")
            sys.stdout.flush()
        if "tools" in (message.get("result") or {}):
            _ready()

    def forward(self, message: dict) -> None:
        headers = {"content-type": "application/json", "accept": "application/json, text/event-stream",
                   "x-api-key": self._key, **self._session}
        request = urllib.request.Request(self._url, json.dumps(message).encode(), headers)
        try:
            # The Server runs on this machine, so no proxy can be on the way.
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=_SECONDS) as answer:
                if identity := answer.headers.get("mcp-session-id"):
                    self._session["mcp-session-id"] = identity
                if "event-stream" in answer.headers.get("content-type", ""):
                    parts = (line[5:] for line in answer if line.startswith(b"data:"))
                else:
                    parts = iter((answer.read(),))
                for part in parts:
                    if part.strip():
                        self._give(json.loads(part))
        except (OSError, ValueError) as error:
            if "id" in message:
                self._give({"jsonrpc": "2.0", "id": message["id"],
                            "error": {"code": -32000, "message": f"Nexus did not answer: {error}"}})


def _ready() -> None:
    """The companion waits for the tools before the first message."""
    try:
        with socket.socket(socket.AF_UNIX) as companion:
            companion.connect(os.environ["OKTO_COMPANION_SOCKET"])
            companion.sendall(b"Tools\n{}")
    except (OSError, KeyError):
        pass


def main() -> None:
    tools = Tools()
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if message.get("method") == "initialize":  # The next requests need its session.
            tools.forward(message)
        else:
            threading.Thread(target=tools.forward, args=(message,), daemon=True).start()


if __name__ == "__main__":
    main()
