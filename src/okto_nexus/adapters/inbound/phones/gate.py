"""What a phone may do in Nexus.

The gate answers ``/phone/v1`` itself. It passes the calls of the app, and no other, to the application of the main
port, inside this process. A request there is a **new** scope: only the headers of ``_KEPT`` stay, there is no address,
and ``PhoneMark`` says that it is the person. Nobody else makes this mark.
"""

from __future__ import annotations

import asyncio
import gzip
import json
import logging
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode

from ....application.phone_commands import Answer, Command, CommandRefused, PhoneCommands, command_number
from ....application.phones import PhoneRefused, PhoneService, Session
from ....errors import ErrorCode, OktoNexusError
from ..http.local_request import PHONE, PhoneMark

READ, EVENTS, TERMINAL, COMMAND, FILE, DISMISS = "read", "events", "terminal", "command", "file", "dismiss"
#: A file that the phone loads.
CONTENT = "content"
_API = "/api/v1"
_OWN = "/phone/v1/"
#: Another header with a meaning, also a new one, does not get through.
_KEPT = (b"content-type", b"content-length", b"accept", b"last-event-id")
#: Only for a file. Nexus ignores every other form, and the phone gets the whole file.
_RANGE = re.compile(r"bytes=[0-9]{1,15}-[0-9]{0,15}")
_SMALL_BODY, _SMALL_BODY_SECONDS = 8 * 1024, 10
_MAX_JSON, _MAX_BODY = 1024 * 1024, 26 * 1024 * 1024
#: A body without any progress for this time ends its connection.
_QUIET_SECONDS = 30
#: The same for a file that goes to a phone. Half a megabyte waits on the way, so a slow line stands still for a minute.
_TAKEN_SECONDS = 90
#: Another terminal of this phone replaced this one.
_REPLACED = 4409
_COMPRESSED_FROM = 2 * 1024
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Call:
    method: str
    path: str
    kind: str


#: ``docs/calls.md`` of okto-nexus-mobile.
CALLS = tuple(Call(method, _API + path, kind) for method, path, kind in (
    ("GET", "/stream", EVENTS),
    ("WS", "/consoles/{agent}/stream", TERMINAL),
    ("GET", "/consoles", READ),
    ("GET", "/agents", READ),
    ("GET", "/conversations/peers", READ),
    ("GET", "/operator/unread-count", READ),
    ("GET", "/messages", READ),
    ("POST", "/consoles/{agent}/ask", COMMAND),
    ("POST", "/meta-harness/send", COMMAND),
    ("POST", "/messages/group", COMMAND),
    ("GET", "/meta-harness/agents/{agent}/workspaces", READ),
    ("POST", "/meta-harness/artifacts", FILE),
    ("GET", "/artifacts/{artifact}", READ),
    ("GET", "/artifacts", READ),
    ("GET", "/artifacts/{artifact}/content", CONTENT),
    ("POST", "/harness/outbox", DISMISS),
    ("POST", "/consoles", COMMAND),
    ("PUT", "/consoles/{agent}/profile", COMMAND),
    ("GET", "/consoles/{agent}/history", READ),
    ("DELETE", "/agents/{agent}", COMMAND),
    ("PUT", "/agents/group", COMMAND),
    ("POST", "/consoles/{agent}/open", COMMAND),
    ("POST", "/consoles/{agent}/end", COMMAND),
    ("GET", "/consoles/machines", READ),
    ("GET", "/consoles/folders", READ),
    ("GET", "/consoles/harnesses/{harness}/models", READ),
    ("GET", "/administrator", READ),
    ("PUT", "/administrator", COMMAND),
    ("POST", "/administrator/messages", COMMAND),
    ("POST", "/administrator/decisions", COMMAND),
    ("POST", "/administrator/stop", COMMAND),
    ("POST", "/administrator/conversation", COMMAND),
    ("GET", "/attention", READ),
    ("POST", "/attention/{attention}/delivery", COMMAND),
    ("GET", "/approvals/{approval}", READ),
    ("POST", "/approvals/{approval}/decision", COMMAND),
    ("POST", "/runtime-management/runtime/approval-decisions", COMMAND),
    ("GET", "/team", READ),
    ("GET", "/handoffs", READ),
    ("POST", "/handoffs/{handoff}/cancel", COMMAND),
    ("POST", "/workspaces/{workspace}/handoffs/{handoff}/verify", COMMAND),
))
_PATTERNS = [(call, re.compile(re.sub(r"\{\w+\}", "[^/]+", call.path))) for call in CALLS]


def find_call(method: str, path: str) -> Call | None:
    return next((call for call, pattern in _PATTERNS if call.method == method and pattern.fullmatch(path)), None)


def _is_plain(path: str) -> bool:
    """The router and the middlewares read each other path in the same way. With one of these characters, they may not."""
    return path.isprintable() and not set(path) & set("\\%?#") and not set(path.split("/")[1:]) & {"", ".", ".."}


class _Broken(Exception):
    """The body did not arrive."""


class _TooLarge(Exception):
    pass


def _error(status: int, code: str, message: str) -> tuple[int, dict[str, Any]]:
    return status, {"ok": False, "error": {"code": code, "message": message}}


_NOT_FOUND = _error(404, ErrorCode.NOT_FOUND, "Nexus does not have this for a phone.")
_FAILED = _error(500, "INTERNAL_ERROR", "Nexus could not do this.")


def _one(headers: list[tuple[bytes, bytes]], name: bytes) -> str | None:
    """Two headers with one name can mean two things, so they mean nothing."""
    found = [value for key, value in headers if key == name]
    return found[0].decode("latin-1") if len(found) == 1 else None


def _object(body: bytes) -> dict[str, Any] | None:
    try:
        value = json.loads(body)
        json.dumps(value, ensure_ascii=False).encode()  # Half of a character is no text.
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, dict) else None


class PhoneGate:
    """``stopping`` says that Nexus stops now."""

    def __init__(self, app, phones: PhoneService, commands: PhoneCommands, *, stopping: Callable[[], bool] = lambda: False) -> None:
        self._app = app
        self._phones = phones
        self._commands = commands
        self._stopping = stopping

    async def __call__(self, scope, receive, send) -> None:
        connection = scope["state"]["connection"]
        try:
            if self._stopping():
                return await _send(scope, receive, send, *_error(503, "SHUTTING_DOWN", "Nexus stops now."), close=True)
            path = scope["path"]
            if not _is_plain(path):
                return await _send(scope, receive, send, *_NOT_FOUND)
            own = path.removeprefix(_OWN) if path.startswith(_OWN) else None
            if scope["type"] == "http" and scope["method"] == "POST" and own in ("pair", "number", "wait", "challenge", "enter"):
                return await self._stranger(own, connection, scope, receive, send)
            session = self._session(scope)
            if own is not None:
                return await self._own(own, session, connection, scope, receive, send)
            websocket = scope["type"] == "websocket"
            call = find_call("WS" if websocket else scope["method"], path)
            if call is None or websocket != (call.kind == TERMINAL):  # A method can have any name, also "WS".
                return await _send(scope, receive, send, *_NOT_FOUND)
            with connection.call(session, call.kind):
                await self._call(call, session, connection, scope, receive, send)
        except PhoneRefused as refused:
            await _send(scope, receive, send, refused.status, {"refused": refused.word})
        except CommandRefused as refused:
            await _send(scope, receive, send, *_error(refused.status, refused.code, refused.message))
        except _TooLarge:
            await _send(scope, receive, send, *_error(413, ErrorCode.CONTENT_TOO_LARGE, "This is too large."), close=True)
        except _Broken:
            connection.end()
        except OktoNexusError as error:  # The database, before anything ran.
            await _send(scope, receive, send, *_error(503, error.code, error.message))

    def _session(self, scope) -> Session:
        value = _one(scope["headers"], b"authorization") or ""
        return self._known(value[7:] if value[:7].lower() == "bearer " else "")

    def _known(self, token: str) -> Session:
        session = self._phones.session(token)
        if session is None:
            raise PhoneRefused(401, "session")
        return session

    # -- the part of the port ----------------------------------------------------

    async def _stranger(self, name: str, connection, scope, receive, send) -> None:
        body = await self._small_body(receive)
        answer = getattr(self._phones, name)(body)
        if name == "enter":
            answer = await answer
            with connection.call(self._known(answer["session"]), READ):  # It counts for its phone, and ends with it.
                return await _send(scope, receive, send, 200, answer)
        if name != "challenge":  # Everybody gets one.
            connection.trust(answer["id"] if name == "pair" else body["id"])
        await _send(scope, receive, send, 200, await answer if name == "wait" else answer)

    @staticmethod
    async def _small_body(receive) -> dict[str, Any]:
        try:
            async with asyncio.timeout(_SMALL_BODY_SECONDS):
                body = _object(await _read(receive, most=_SMALL_BODY, rest=0))
        except TimeoutError:
            raise _Broken from None
        except _TooLarge:
            body = None
        if body is None:
            raise PhoneRefused(403, "denied")
        return body

    async def _own(self, name: str, session: Session, connection, scope, receive, send) -> None:
        method = scope.get("method")
        if method == "GET" and name.startswith("command/"):
            with connection.call(session, READ):
                state = await self._commands.state(session.phone_id, command_number(name.removeprefix("command/")))
                return await _send(scope, receive, send, 200, {"state": state})
        if method != "POST" or name != "forget":
            return await _send(scope, receive, send, *_NOT_FOUND)
        with connection.call(session, READ):
            await self._small_body(receive)
            answer = await self._phones.forget(session)
            connection.leaving = True
            try:
                await _send(scope, receive, send, 200, answer, close=True)
            finally:
                self._phones.end_phone(session.phone_id)

    # -- the calls of the app ------------------------------------------------------

    async def _call(self, call: Call, session: Session, connection, scope, receive, send) -> None:
        query = [pair for pair in parse_qsl(scope["query_string"].decode("latin-1"), keep_blank_values=True) if pair[0] != "api_key"]
        if call.kind == EVENTS:
            query = [("view", "attention")]  # The complete feed is not for phones.
        inner = self._scope(scope, session, urlencode(query))
        if call.kind == EVENTS:
            return await self._app(inner, receive, send)
        if call.kind == TERMINAL:
            return await self._terminal(inner, connection, receive, send)
        if call.kind == READ:
            return await self._read(inner, scope, receive, send)
        if call.kind == CONTENT:
            return await self._content(inner, connection, scope, receive, send)
        target = scope["path"] + (f"?{urlencode(query)}" if query else "")
        try:
            command = Command.read(session.phone_id, _one(scope["headers"], b"okto-command"), _one(scope["headers"], b"okto-time"),
                                   method=scope["method"], target=target)
            answer = await self._commands.known(command)
        except (CommandRefused, OktoNexusError):
            await _skip(receive)
            raise
        if answer is not None:
            await _skip(receive)
        else:
            answer = await (self._file if call.kind == FILE else self._json)(command, inner, receive, dismiss=call.kind == DISMISS)
        if answer is None:
            raise _Broken
        await _send_bytes(scope, receive, send, answer.status, answer.body,
                          [(b"okto-repeated", b"1")] if answer.repeated else [])

    @staticmethod
    def _scope(scope, session: Session, query: str) -> dict[str, Any]:
        headers = {name: value for name, value in reversed(scope["headers"]) if name in _KEPT}
        inner = {"type": scope["type"], "asgi": scope["asgi"], "http_version": "1.1", "scheme": scope["scheme"],
                 "path": scope["path"], "raw_path": quote(scope["path"]).encode(), "root_path": "",
                 "query_string": query.encode(), "headers": [(b"host", b"nexus.invalid"), *headers.items()],
                 "client": None, "server": None, "state": {}, "extensions": scope.get("extensions") or {},
                 PHONE: PhoneMark(session)}
        return inner | ({"method": scope["method"]} if scope["type"] == "http" else {"subprotocols": []})

    async def _terminal(self, inner, connection, receive, send) -> None:
        replaced = False

        async def replace() -> None:
            nonlocal replaced
            replaced = True
            await send({"type": "websocket.close", "code": _REPLACED})  # The application then hears that it ended.

        async def said(message) -> None:
            if not replaced:
                await send(message)

        connection.replace = replace
        await self._app(inner, receive, said)

    async def _json(self, command: Command, inner, receive, *, dismiss: bool) -> Answer | None:
        body = await _read(receive, most=_MAX_JSON)
        self._commands.check_time(command)
        if dismiss:
            asked = _object(body)
            if asked is None or asked.get("action") != "dismiss":
                raise CommandRefused(403, ErrorCode.PERMISSION_DENIED, "A phone can only dismiss here.")
            body = json.dumps(asked).encode()  # With two actions in the text, the route could read the other one.
        inner["headers"] = [pair for pair in inner["headers"] if pair[0] != b"content-length"] + [
            (b"content-length", str(len(body)).encode())]
        given = False

        async def once():
            nonlocal given
            if given:
                await asyncio.Event().wait()  # The command goes on when the phone leaves.
            given = True
            return {"type": "http.request", "body": body, "more_body": False}

        async def work() -> Answer | None:
            status, _, answer = await self._answer(inner, once)
            return self._kept(status, answer)

        return await self._commands.run(command, work)

    @staticmethod
    def _kept(status: int, answer: bytes) -> Answer | None:
        """The person can remove the phone a moment before its command starts. Then nothing ran."""
        return None if status == 401 else Answer(status, answer)

    async def _file(self, command: Command, inner, receive, *, dismiss: bool) -> Answer | None:
        """A file goes to the route while it arrives. Until its last byte it has no effect."""
        broken = complete = False

        async def through():
            nonlocal broken, complete
            if complete:
                await asyncio.Event().wait()
            try:
                message = await _next(receive)
            except _Broken:
                message = {"type": "http.disconnect"}
            broken = message["type"] == "http.disconnect"
            complete = not broken and not message.get("more_body")
            return message

        async def work() -> Answer | None:
            status, _, answer = await self._answer(inner, through, expected=lambda: broken)
            return None if broken else self._kept(status, answer)

        answer = await self._commands.run(command, work)
        if not (broken or complete):  # The route refused it at the first look.
            await _skip(receive)
        return answer

    async def _read(self, inner, scope, receive, send) -> None:
        status, headers, body = await self._answer(inner, receive)
        kind = dict(headers).get(b"content-type", b"")
        if (status == 200 and len(body) >= _COMPRESSED_FROM and kind.startswith(b"application/json")
                and b"gzip" in [part.strip() for part in (_one(scope["headers"], b"accept-encoding") or "").encode().split(b",")]):
            body = await asyncio.to_thread(_compressed, body)
            headers = [*headers, (b"content-encoding", b"gzip")]
        await _send_bytes(scope, receive, send, status, body, [pair for pair in headers if pair[0] not in (b"content-type", b"content-length")],
                          kind=kind)

    async def _content(self, inner, connection, scope, receive, send) -> None:
        """A file goes out while Nexus reads it, and only as fast as the phone takes it. When something ends it, the connection
        breaks, so that nobody takes a part for the whole."""
        loop, limit, started = asyncio.get_running_loop(), asyncio.timeout(None), False
        asked = _one(scope["headers"], b"range") or ""
        if _RANGE.fullmatch(asked):
            inner["headers"].append((b"range", asked.encode()))

        async def piece(message) -> None:
            nonlocal started
            started = True
            limit.reschedule(loop.time() + _TAKEN_SECONDS)
            await send(message)
            limit.reschedule(None if connection.moved() else loop.time())  # Else it would read the rest for nobody.

        try:
            async with limit:
                return await self._app(inner, receive, piece)
        except Exception:
            if not limit.expired():
                _LOG.exception("A call of a phone failed.")
            if started:
                connection.end()
                while (await receive())["type"] != "http.disconnect":  # Before it, uvicorn would log that the answer has no end.
                    pass
                return
        await _send(scope, receive, send, *_FAILED)

    async def _answer(self, inner, receive, *, expected: Callable[[], bool] = lambda: False) -> tuple[int, list, bytes]:
        """The complete answer of the application."""
        start: dict[str, Any] = {}
        body = bytearray()

        async def collect(message) -> None:
            if message["type"] == "http.response.start":
                start.update(message)
            elif message["type"] == "http.response.body":
                body.extend(message.get("body", b""))

        try:
            await self._app(inner, receive, collect)
        except Exception:
            if not expected():
                _LOG.exception("A call of a phone failed.")
            start.clear()
        if not start:
            status, failed = _FAILED
            return status, [(b"content-type", b"application/json")], json.dumps(failed).encode()
        return start["status"], [(name.lower(), value) for name, value in start.get("headers", [])], bytes(body)


def _compressed(body: bytes) -> bytes:
    """The size says something about the text to somebody who can write into the same answer. A comment of a random length
    in the head of gzip hides most of it. A header of HTTP cannot: it travels alone, so its size is visible too."""
    packed = gzip.compress(body, 5)
    return packed[:3] + b"\x10" + packed[4:10] + b"x" * secrets.randbelow(513) + b"\0" + packed[10:]


async def _next(receive) -> dict[str, Any]:
    try:
        async with asyncio.timeout(_QUIET_SECONDS):
            message = await receive()
    except TimeoutError:
        raise _Broken from None
    if message["type"] == "http.disconnect":
        raise _Broken
    return message


async def _read(receive, *, most: int, rest: int = _MAX_BODY) -> bytes:
    """``rest`` is how much more it accepts before it says that this is too large."""
    body, more = bytearray(), True
    while more:
        message = await _next(receive)
        body.extend(message.get("body", b""))
        more = bool(message.get("more_body"))
        if len(body) > most:
            if more:
                await _skip(receive, most=rest)
            raise _TooLarge
    return bytes(body)


async def _skip(receive, *, most: int = _MAX_BODY) -> None:
    """Somebody who still sends the body can lose the answer. So the answer comes after it."""
    length, more = 0, True
    while more and length < most:
        message = await _next(receive)
        length, more = length + len(message.get("body", b"")), bool(message.get("more_body"))


async def _send(scope, receive, send, status: int, value: dict[str, Any], *, close: bool = False) -> None:
    await _send_bytes(scope, receive, send, status, json.dumps(value, ensure_ascii=False).encode(),
                      [(b"cache-control", b"no-store"), *([(b"connection", b"close")] if close else [])])


async def _send_bytes(scope, receive, send, status: int, body: bytes, headers: list, *, kind: bytes = b"application/json") -> None:
    websocket = scope["type"] == "websocket"
    if websocket:  # Before it opens. The answer is then a normal one.
        await receive()
    prefix = "websocket.http" if websocket else "http"
    headers = [*([(b"content-type", kind)] if kind else []), (b"content-length", str(len(body)).encode()), *headers]
    await send({"type": f"{prefix}.response.start", "status": status, "headers": headers})
    await send({"type": f"{prefix}.response.body", "body": body})
