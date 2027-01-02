"""The gate of the phone port without a network: what gets through, and in which form."""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import time
import uuid
from types import SimpleNamespace

import pytest

pytest.importorskip("cryptography")
from okto_nexus.adapters.inbound.http.local_request import PHONE, PhoneMark
from okto_nexus.adapters.inbound.phones import gate as gate_module
from okto_nexus.adapters.inbound.phones.gate import CALLS, PhoneGate, find_call
from okto_nexus.adapters.outbound.clock import SystemClock
from okto_nexus.adapters.outbound.sqlite.connection import ConnectionFactory
from okto_nexus.adapters.outbound.sqlite.migrations import MigrationRunner
from okto_nexus.adapters.outbound.sqlite.phones import SqlitePhoneRepository
from okto_nexus.application.phone_commands import PhoneCommands
from okto_nexus.application.phones import PhoneRefused, Session
from okto_nexus.config import NexusConfig

#: A copy of ``docs/calls.md`` of okto-nexus-mobile.
LIST = """
GET /stream | WS /consoles/{agent}/stream
GET /consoles | GET /agents | GET /conversations/peers | GET /operator/unread-count | GET /messages
POST /consoles/{agent}/ask | POST /meta-harness/send | POST /messages/group | GET /meta-harness/agents/{agent}/workspaces
POST /meta-harness/artifacts | GET /artifacts/{artifact} | POST /harness/outbox | GET /artifacts | GET /artifacts/{artifact}/content
POST /consoles | PUT /consoles/{agent}/profile | GET /consoles/{agent}/history | DELETE /agents/{agent} | PUT /agents/group | POST /consoles/{agent}/open | POST /consoles/{agent}/end
GET /consoles/machines | GET /consoles/folders | GET /consoles/harnesses/{harness}/models
GET /administrator | PUT /administrator | POST /administrator/messages | POST /administrator/decisions | POST /administrator/stop
POST /administrator/conversation
GET /attention | POST /attention/{attention}/delivery | GET /approvals/{approval} | POST /approvals/{approval}/decision | POST /runtime-management/runtime/approval-decisions
GET /team | GET /handoffs | POST /handoffs/{handoff}/cancel | POST /workspaces/{workspace}/handoffs/{handoff}/verify
"""
EXPECTED = {tuple(line.split()) for row in LIST.strip().splitlines() for line in row.split(" | ")}


class App:
    """Records what the gate passes on."""

    def __init__(self):
        self.calls, self.status, self.answer, self.kind = [], 200, b'{"ok":true}', b"application/json"
        self.work, self.reads = None, True

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            self.calls.append((scope, b""))
            await receive()
            return await send({"type": "websocket.close", "code": 1000})
        body, more = b"", self.reads
        while more:
            message = await receive()
            if message["type"] != "http.request":
                raise RuntimeError("The client left.")
            body, more = body + message["body"], message.get("more_body")
        self.calls.append((scope, body))
        if self.work:
            await self.work()
        await send({"type": "http.response.start", "status": self.status, "headers": [(b"Content-Type", self.kind)]})
        await send({"type": "http.response.body", "body": self.answer[:5], "more_body": True})
        await send({"type": "http.response.body", "body": self.answer[5:]})


class Phones:
    """Only sessions. ``test_phones.py`` tests the rest."""

    def __init__(self):
        self.known = Session("p1", 0.0)
        self.asked = []

    def session(self, token):
        return self.known if token == "good" and not self.known.ended else None

    def pair(self, body):
        self.asked.append(body)
        if not isinstance(body.get("secret"), str):
            raise PhoneRefused(403, "denied")
        return {"id": "1", "number": "2"}

    challenge = number = pair


class Connection:
    def __init__(self):
        self.trusted, self.ended, self.kinds, self.leaving = False, False, [], False

    def trust(self, binding):
        self.trusted = True

    def end(self):
        self.ended = True

    def moved(self):
        return not self.ended

    @contextlib.contextmanager
    def call(self, session, kind):
        self.kinds.append((session.phone_id, kind))
        yield


class World:
    def __init__(self, factory):
        self.app, self.phones, self.stops = App(), Phones(), False
        self.commands = PhoneCommands(factory=factory, repository=SqlitePhoneRepository(), clock=SystemClock())
        self.gate = PhoneGate(self.app, self.phones, self.commands, stopping=lambda: self.stops)

    def send(self, method, path, body=b"", headers=None, *, query="", token="good", parts=None, connection=None):
        """``parts`` are the messages of the body. None among them means that the phone leaves, and ``...`` that it is silent."""
        given = [(name.lower().encode(), value.encode()) for name, value in (headers or [])]
        if token:
            given.append((b"authorization", f"Bearer {token}".encode()))
        self.connection = connection or Connection()
        scope = {"type": "websocket" if method == "WS" else "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "scheme": "wss" if method == "WS" else "https", "path": path, "raw_path": path.encode(), "root_path": "/evil",
                 "query_string": query.encode(), "headers": given, "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 8202),
                 "state": {"connection": self.connection}, "extensions": {"websocket.http.response": {}}}
        if method != "WS":
            scope["method"] = method
        messages = [{"type": "websocket.connect"}] if method == "WS" else [
            {"type": "http.disconnect"} if part is None else part if part is ... else {"type": "http.request", "body": part, "more_body": i < len(parts) - 1}
            for i, part in enumerate(parts or [body])] if parts else [{"type": "http.request", "body": body, "more_body": False}]
        sent = []

        async def receive():
            if messages and messages[0] is not ...:
                return messages.pop(0)
            return {"type": "http.disconnect"} if self.connection.ended else await asyncio.Event().wait()

        async def send(message):
            sent.append(message)

        async def go():
            async with asyncio.timeout(5):
                await self.gate(scope, receive, send)

        asyncio.run(go())
        start = next((message for message in sent if message["type"].endswith("response.start")), None)
        if start is None:
            return SimpleNamespace(status=None, headers={}, body=b"", sent=sent)
        return SimpleNamespace(status=start["status"], headers=dict(start["headers"]), sent=sent, unread=len(messages),
                               body=b"".join(message.get("body", b"") for message in sent if message["type"].endswith("response.body")))

    def command(self, method, path, body=b"{}", *, number=None, at=None, **more):
        headers = [("Okto-Command", number or str(uuid.uuid4())), ("Okto-Time", str(at or int(time.time() * 1000))), *more.pop("headers", [])]
        return self.send(method, path, body, headers, **more)


@pytest.fixture(scope="module")
def database(tmp_path_factory):
    factory = ConnectionFactory(NexusConfig(home_dir=tmp_path_factory.mktemp("home")))
    MigrationRunner(factory).apply()
    return factory


@pytest.fixture
def nexus(database):
    return World(database)


def example(path):
    return "/api/v1" + path.replace("{agent}", "ana").replace("{", "").replace("}", "")


def test_the_list_is_the_one_of_the_app():
    assert {(call.method, call.path.removeprefix("/api/v1")) for call in CALLS} == EXPECTED and len(CALLS) == len(EXPECTED) == 41


@pytest.mark.parametrize("method, path", sorted(EXPECTED))
def test_each_call_of_the_app_passes_as_the_person(nexus, method, path):
    body = b'{"action":"dismiss"}' if path == "/harness/outbox" else b"{}"
    answer = nexus.send("GET", example(path)) if method == "GET" else nexus.send("WS", example(path)) if method == "WS" else \
        nexus.command(method, example(path), body)
    [(scope, _)] = nexus.app.calls
    assert type(scope[PHONE]) is PhoneMark and scope[PHONE].session is nexus.phones.known
    assert (scope["path"], scope["client"], scope["server"], scope["root_path"], scope["state"]) == (example(path), None, None, "", {})
    assert method == "WS" or answer.status == 200
    assert nexus.connection.kinds == [("p1", find_call(method, example(path)).kind)]


@pytest.mark.parametrize("path", [
    "/api/v1/settings", "/api/v1/phones", "/api/v1/phones/connect", "/phones/signed-in", "/api/v1/phones/sign-in", "/api/v1/phones/sign-out", "/api/v1/info", "/api/v1/consoles/a/b/open", "/api/v1/consoles/a/profile/x",
    "/api/v1/operator-auth/status", "/api/v1/service/stop", "/api/v1/admin/reset", "/api/v1", "/", "/mcp", "/mcp/", "/v1/agents", "/healthz",
    "/api/v1/Agents", "/API/v1/agents", "/api/v1/agents/", "//api/v1/agents", "/api/v1//agents", "/api/v1/./agents", "/api/v1/../v1/agents",
    "/api/v1/agents\n", "/api/v1/agents\x00", "/api/v1/artifacts/a?b", "/api/v1/artifacts/a#b", "/api/v1/artifacts/a%2Fb", "/api/v1/artifacts/a\\b",
    "/api/v1/artifacts/..", "/api/v1/artifacts/a/b", "/api/v1/artifacts/a/content/b", "/api/v1/artifacts//content", "/api/v1/artifacts/../content", "http://x/api/v1/agents", "", "/phone/v1/", "/phone/v1/pair/x", "/phone/v2/pair", "/phone/v1/command",
])
def test_nothing_else_passes(nexus, path):
    for method in ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "WS"):
        found = nexus.command(method, path) if method not in ("GET", "WS") else nexus.send(method, path)
        assert found.status == 404, (method, path)
        assert json.loads(found.body)["error"]["code"] == "NOT_FOUND"
    assert nexus.app.calls == []


@pytest.mark.parametrize("method, path", [
    ("HEAD", "/agents"), ("HEAD", "/artifacts/a/content"), ("POST", "/artifacts"), ("DELETE", "/artifacts/a/content"), ("OPTIONS", "/agents"), ("POST", "/agents"), ("GET", "/consoles/ana/stream"), ("WS", "/stream"), ("WS", "/consoles"),
    ("GET", "/harness/outbox"), ("get", "/agents"), ("PATCH", "/consoles/ana/profile"), ("DELETE", "/consoles/ana"),
])
def test_a_path_passes_only_with_its_method(nexus, method, path):
    assert (nexus.send if method in ("GET", "WS") else nexus.command)(method, "/api/v1" + path).status == 404 and nexus.app.calls == []


def test_without_a_session_nobody_learns_what_exists(nexus):
    for token in (None, "", "bad", "Good"):
        for method, path in (("GET", "/api/v1/agents"), ("GET", "/api/v1/settings"), ("POST", "/api/v1/consoles"), ("WS", "/api/v1/consoles/a/stream"),
                             ("GET", f"/phone/v1/command/{uuid.uuid4()}"), ("POST", "/phone/v1/forget"), ("GET", "/phone/v1/pair")):
            found = nexus.send(method, path, token=token)
            assert (found.status, json.loads(found.body)) == (401, {"refused": "session"}), (token, path)
    twice = nexus.send("GET", "/api/v1/agents", headers=[("Authorization", "Bearer good")])
    other = nexus.send("GET", "/api/v1/agents", headers=[("Authorization", "Basic good")], token=None)
    assert twice.status == other.status == 401
    nexus.phones.known.ended = True
    assert nexus.send("GET", "/api/v1/agents").status == 401 and nexus.app.calls == [] and not nexus.connection.trusted


def test_headers_that_say_who_somebody_is_do_not_pass(nexus):
    headers = [("Host", "127.0.0.1:8202"), ("Host", "localhost"), ("Origin", "http://127.0.0.1:8202"), ("Cookie", "nexus_operator=x"), ("X-Api-Key", "x"),
               ("X-Forwarded-For", "127.0.0.1"), ("Forwarded", "for=127.0.0.1"), ("X-Real-Ip", "127.0.0.1"), ("X-Okto-Phone", "p2"),
               (PHONE, "p2"), ("X-Nexus-Ui", "1"), ("X-Something-New", "1"), ("Accept", "application/json"), ("Accept", "text/html"),
               ("Content-Type", "application/json"), ("Last-Event-Id", "4"), ("Accept-Encoding", "gzip"), ("Range", "bytes=0-9")]
    nexus.send("GET", "/api/v1/agents", headers=headers)
    [(scope, _)] = nexus.app.calls
    assert sorted(scope["headers"]) == [(b"accept", b"application/json"), (b"content-type", b"application/json"), (b"host", b"nexus.invalid"),
                                        (b"last-event-id", b"4")]


@pytest.mark.parametrize("given, passes", [
    (["bytes=0-9"], True), (["bytes=200000000-"], True), (["bytes=0-9", "bytes=20-29"], False), (["bytes=0-9,20-29"], False), (["bytes=-9"], False),
    (["bytes=0-9\r\nX: 1"], False), (["bytes= 0-9"], False), (["items=0-9"], False), (["bytes=\u0661-\u0662"], False), (["bytes=" + "9" * 5000 + "-"], False), ([], False),
])
def test_only_one_plain_range_passes_and_only_for_a_file(nexus, given, passes):
    headers = [("Range", value) for value in given] + [("If-Range", '"x"'), ("Accept-Encoding", "gzip")]
    for path in ("/api/v1/artifacts/a/content", "/api/v1/artifacts/a", "/api/v1/artifacts"):
        assert nexus.send("GET", path, headers=headers).status == 200
    assert [[value for name, value in scope["headers"] if name not in (b"host",)] for scope, _ in nexus.app.calls] == [[given[0].encode()] if passes else [], [], []]


def test_a_file_goes_out_as_it_comes(nexus):
    """Without gzip, and with its own headers."""
    nexus.app.answer = json.dumps(["text " * 5] * 1000).encode()
    found = nexus.send("GET", "/api/v1/artifacts/a/content", headers=[("Accept-Encoding", "gzip")])
    assert found.body == nexus.app.answer and found.headers == {b"Content-Type": b"application/json"} and not nexus.connection.ended
    assert [message.get("more_body") for message in found.sent] == [None, True, None] and nexus.connection.kinds == [("p1", "content")]


def test_a_file_that_fails_is_never_complete(nexus, caplog):
    async def fails():
        raise ValueError("secret detail")

    nexus.app.work = fails
    found = nexus.send("GET", "/api/v1/artifacts/a/content")
    assert found.status == 500 and b"secret" not in found.body and not nexus.connection.ended

    async def breaks(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"9")]})
        await send({"type": "http.response.body", "body": b"a", "more_body": True})
        raise OSError("The disk is gone.")

    nexus.gate._app = breaks
    found = nexus.send("GET", "/api/v1/artifacts/a/content")
    assert found.status == 200 and found.body == b"a" and found.sent[-1]["more_body"] and nexus.connection.ended
    assert caplog.text.count("A call of a phone failed.") == 2


def test_nexus_does_not_read_a_file_for_nobody(nexus):
    """Some versions of Starlette read it to its end."""
    pieces = []

    async def endless(scope, receive, send):
        await send({"type": "http.response.start", "status": 200, "headers": []})
        while True:
            pieces.append(1)
            if len(pieces) == 3:
                nexus.connection.end()
            await send({"type": "http.response.body", "body": b"a", "more_body": True})
            await asyncio.sleep(0)

    nexus.gate._app = endless
    nexus.send("GET", "/api/v1/artifacts/a/content")
    assert 3 <= len(pieces) < 6


def test_the_query_has_no_key_and_the_events_have_one_view(nexus):
    nexus.send("GET", "/api/v1/messages", query="agent=a%20b&api_key=x&api%5Fkey=y&include_body=true&empty=&%61pi_key=z&x=1&x=2")
    nexus.send("GET", "/api/v1/stream", query="view=all&view=attention")
    assert [scope["query_string"] for scope, _ in nexus.app.calls] == [b"agent=a+b&include_body=true&empty=&x=1&x=2", b"view=attention"]


# -- commands -------------------------------------------------------------------

def test_a_command_runs_once_and_its_answer_says_that_it_is_repeated(nexus):
    number = str(uuid.uuid4())
    first = nexus.command("POST", "/api/v1/consoles/ana/ask", b'{"text":"a"}', number=number)
    second = nexus.command("POST", "/api/v1/consoles/ana/ask", b'{"text":"b"}', number=number.upper(), at=1)
    assert (first.status, first.body) == (second.status, second.body) == (200, b'{"ok":true}')
    assert b"okto-repeated" not in first.headers and second.headers[b"okto-repeated"] == b"1"
    [(scope, body)] = nexus.app.calls
    assert body == b'{"text":"a"}' and dict(scope["headers"])[b"content-length"] == b"12"
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "done"}
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{uuid.uuid4()}").body) == {"state": "unknown"}
    assert nexus.send("GET", "/phone/v1/command/x").status == 400


def test_each_refusal_of_a_command_has_the_form_of_nexus(nexus):
    path, number = "/api/v1/consoles/ana/ask", str(uuid.uuid4())
    late = int(time.time() * 1000) - 31_000
    cases = [
        (nexus.send("POST", path), 400, "COMMAND_INVALID"),
        (nexus.send("POST", path, headers=[("Okto-Command", number)]), 400, "COMMAND_INVALID"),
        (nexus.command("POST", path, headers=[("Okto-Time", "1")]), 400, "COMMAND_INVALID"),
        (nexus.command("POST", path, at=late), 409, "COMMAND_EXPIRED"),
        (nexus.command("POST", path, b"x" * (1024 * 1024 + 1)), 413, "CONTENT_TOO_LARGE"),
        (nexus.command("POST", path, parts=[b"x" * 600_000, b"x" * 600_000]), 413, "CONTENT_TOO_LARGE"),
    ]
    for found, status, code in cases:
        value = json.loads(found.body)
        assert (found.status, value["ok"], value["error"]["code"]) == (status, False, code) and value["error"]["message"]
    assert nexus.app.calls == []


def test_a_body_that_somebody_held_back_does_not_run(nexus, monkeypatch):
    clock = SimpleNamespace(late=0.0)
    monkeypatch.setattr(nexus.commands, "_clock", SimpleNamespace(now_epoch=lambda: time.time() + clock.late))
    real = gate_module._read

    async def slow(*given, **named):
        body = await real(*given, **named)
        clock.late = 31
        return body

    monkeypatch.setattr(gate_module, "_read", slow)
    found = nexus.command("POST", "/api/v1/consoles/ana/ask")
    assert (found.status, json.loads(found.body)["error"]["code"]) == (409, "COMMAND_EXPIRED") and nexus.app.calls == []


@pytest.mark.parametrize("path", ["/consoles/ana/ask", "/meta-harness/artifacts"])
def test_a_body_without_progress_ends_its_connection(nexus, monkeypatch, path):
    monkeypatch.setattr(gate_module, "_QUIET_SECONDS", 0.05)
    number = str(uuid.uuid4())
    found = nexus.command("POST", "/api/v1" + path, number=number, parts=[b"{", ...])
    assert found.status is None and nexus.connection.ended and nexus.app.calls == []
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "unknown"}


def test_the_answer_comes_after_the_body(nexus):
    """A phone that still sends would lose it."""
    path, number, parts = "/api/v1/consoles/ana/ask", str(uuid.uuid4()), [b"{", b" " * 70_000, b"}"]
    assert nexus.command("POST", path, number=number).status == 200
    for found, status in ((nexus.command("POST", path, number=number, parts=parts), 200), (nexus.command("PUT", "/api/v1/administrator", number=number, parts=parts), 409),
                          (nexus.command("POST", path, at=1, parts=parts), 409), (nexus.command("POST", path, number="x", parts=parts), 400),
                          (nexus.command("POST", path, parts=[b"x" * 1_100_000, b"y", b"z"]), 413)):
        assert (found.status, found.unread) == (status, 0)
    assert len(nexus.app.calls) == 1
    nexus.app.reads, nexus.app.status = False, 413  # The route refuses a file at the first look.
    found = nexus.command("POST", "/api/v1/meta-harness/artifacts", parts=parts)
    assert (found.status, found.unread) == (413, 0)


def test_a_phone_that_leaves_before_the_body_is_complete(nexus):
    number = str(uuid.uuid4())
    found = nexus.command("POST", "/api/v1/consoles/ana/ask", number=number, parts=[b"{", None])
    assert found.status is None and nexus.connection.ended and nexus.app.calls == []
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "unknown"}


def test_a_file_goes_through_while_it_arrives(nexus):
    path, number = "/api/v1/meta-harness/artifacts", str(uuid.uuid4())
    broken = nexus.command("POST", path, number=number, parts=[b"abc", None])
    assert broken.status is None and nexus.connection.ended
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "unknown"}
    large = [b"x" * 700_000, b"y" * 700_000]  # More than a JSON body.
    found = nexus.command("POST", path, number=number, parts=large, query="workspace=w&filename=a.png",
                          headers=[("Content-Type", "image/png"), ("Content-Length", "1400000")])
    assert found.status == 200
    scope, body = nexus.app.calls[-1]
    assert body == b"".join(large) and {(b"content-type", b"image/png"), (b"content-length", b"1400000")} <= set(scope["headers"])
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "done"}


@pytest.mark.parametrize("body", [
    b'{"action":"resolve"}', b"{}", b"", b"[]", b'["dismiss"]', b'"dismiss"', b'{"action":"dismiss"', b'{"action":"dismiss","action":"retry"}',
    b'{"Action":"dismiss"}', b'{"action":["dismiss"]}', b"[" * 4000, b'{"action":"dismiss","x":"\\ud800"}',
])
def test_the_outbox_takes_only_dismiss(nexus, body):
    number = str(uuid.uuid4())
    found = nexus.command("POST", "/api/v1/harness/outbox", body, number=number)
    assert found.status == 403 and nexus.app.calls == []
    assert json.loads(nexus.send("GET", f"/phone/v1/command/{number}").body) == {"state": "unknown"}


def test_the_outbox_gets_the_text_of_the_gate(nexus):
    assert nexus.command("POST", "/api/v1/harness/outbox", '{"action":"retry", "action":"dismiss","reason":"é"}'.encode()).status == 200
    [(scope, body)] = nexus.app.calls
    assert json.loads(body) == {"action": "dismiss", "reason": "é"} and body.count(b"action") == 1
    assert dict(scope["headers"])[b"content-length"] == str(len(body)).encode()


def test_nothing_starts_while_nexus_stops(nexus):
    nexus.stops, number = True, str(uuid.uuid4())
    for found in (nexus.command("POST", "/api/v1/consoles/ana/ask", number=number), nexus.send("WS", "/api/v1/consoles/a/stream"),
                  nexus.send("POST", "/phone/v1/pair", b"{}", token=None)):
        assert found.status == 503 and found.headers[b"connection"] == b"close"
    assert nexus.app.calls == nexus.phones.asked == []
    assert asyncio.run(nexus.commands.state("p1", number)) == "unknown"


def test_a_call_that_fails(nexus):
    async def fails():
        raise ValueError("secret detail")

    nexus.app.work, number = fails, str(uuid.uuid4())
    found = nexus.command("POST", "/api/v1/consoles/ana/ask", number=number)
    assert found.status == 500 and json.loads(found.body)["error"]["code"] == "INTERNAL_ERROR" and b"secret" not in found.body
    again = nexus.command("POST", "/api/v1/consoles/ana/ask", number=number)
    assert again.status == 500 and again.headers[b"okto-repeated"] == b"1" and len(nexus.app.calls) == 1
    assert nexus.send("GET", "/api/v1/agents").status == 500


# -- the part before a session ------------------------------------------------------

@pytest.mark.parametrize("body", [b"", b"x", b"[]", b"1", b"null", b'"a"', b"[" * 4000, b'{"secret":"\\ud800"}', b'{"secret":1}', b"\xff\xfe", b"{}",
                                  b'{"secret":"' + b"x" * 9000 + b'"}'])
def test_a_body_that_makes_no_sense_is_denied_and_never_removed(nexus, body):
    for name in ("pair", "number", "challenge"):
        found = nexus.send("POST", f"/phone/v1/{name}", body, token=None)
        assert (found.status, json.loads(found.body)) == (403, {"refused": "denied"}) and not nexus.connection.trusted


def test_only_a_right_answer_makes_a_known_connection(nexus):
    found = nexus.send("POST", "/phone/v1/pair", b'{"secret":"x"}', token=None)
    assert found.status == 200 and nexus.connection.trusted and found.headers[b"cache-control"] == b"no-store"
    nexus.send("POST", "/phone/v1/challenge", b'{"secret":"x"}', token=None)
    assert not nexus.connection.trusted


# -- compression -----------------------------------------------------------------------

def test_only_long_json_answers_of_reads_are_compressed(nexus):
    gzipped = [("Accept-Encoding", "br, gzip")]
    nexus.app.answer = json.dumps({"ok": True, "data": ["text " * 5] * 1000}).encode()
    found = nexus.send("GET", "/api/v1/messages", headers=gzipped)
    assert found.headers[b"content-encoding"] == b"gzip" and len(found.body) < len(nexus.app.answer) / 10
    assert gzip.decompress(found.body) == nexus.app.answer and int(found.headers[b"content-length"]) == len(found.body)
    sizes = {len(nexus.send("GET", "/api/v1/messages", headers=gzipped).body) for _ in range(12)}
    assert len(sizes) > 3 and max(sizes) - min(sizes) <= 512
    plain = [nexus.send("GET", "/api/v1/messages"), nexus.command("POST", "/api/v1/consoles/ana/ask", headers=gzipped),
             nexus.send("GET", "/api/v1/messages", headers=[("Accept-Encoding", "gzip;q=0")]), nexus.send("GET", "/api/v1/stream", headers=gzipped)]
    nexus.app.kind = b"text/plain"
    plain.append(nexus.send("GET", "/api/v1/messages", headers=gzipped))
    nexus.app.kind, nexus.app.status = b"application/json", 404
    plain.append(nexus.send("GET", "/api/v1/messages", headers=gzipped))
    nexus.app.status, nexus.app.answer = 200, b'{"ok":true}'
    plain.append(nexus.send("GET", "/api/v1/messages", headers=gzipped))
    assert not [found for found in plain if b"content-encoding" in found.headers]
