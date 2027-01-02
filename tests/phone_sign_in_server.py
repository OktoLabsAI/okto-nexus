"""A small ticket service with its login page. It can also behave badly. Only for tests.

The contract is docs/sign-in.md of okto-nexus-mobile-server-infra. That repository has the real service as a program for one computer.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import html
import json
import secrets
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from nexus_connector_core.console.pairing import digest
from phone_client import text
from phone_relay_server import authority

WEEK = 7 * 24 * 3600


def data(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def number(key: str) -> str:
    return base64.b32encode(hashlib.sha256(data(key)).digest()[:16]).decode().rstrip("=").lower()


class SmallSignIn:
    """It has own threads, because a test waits for Nexus while Nexus waits for this service."""

    def __init__(self, folder: Path, *, relays=("localhost:9",)):
        self.authority, certificate, key = authority(folder)
        self.relays, self.people, self.life, self.ahead = list(relays), {"ana@example.com"}, WEEK, 0.0
        #: For the path of a call: a status, a word of the service, raw bytes, ``None`` for silence, ``...`` for one byte
        #: from time to time, or a function.
        self.answers: dict[str, object] = {}
        #: Other values in a good answer.
        self.values: dict[str, dict] = {}
        #: ``(path, body)``, and the same with all headers and the whole text.
        self.calls, self.raw = [], []
        self.computers: dict[str, dict] = {}
        self.codes: dict[str, dict] = {}
        #: What nobody may find in a log or in a file.
        self.secrets: set[str] = set()
        service = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                service._answer(self)

            do_POST = do_GET

            def log_message(self, *given):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(certificate, key)
        self._server.socket = context.wrap_socket(self._server.socket, server_side=True, do_handshake_on_connect=False)
        self.address = f"localhost:{self._server.server_address[1]}"
        self._quiet = threading.Event()

    def __enter__(self):
        threading.Thread(target=self._server.serve_forever, args=(0.05,), daemon=True).start()
        return self

    def __exit__(self, *error):
        self._quiet.set()
        self._server.shutdown()
        self._server.server_close()

    def names(self, *, without=("/v1/info",)) -> list[str]:
        return [path for path, _ in self.calls if path not in without]

    # -- the login page ----------------------------------------------------------

    def login(self, address: str, email="ana@example.com", **more) -> str:
        """What the browser does on the page. The answer is the path in Nexus."""
        found = urlsplit(address)
        given = dict(parse_qsl(found.query, strict_parsing=True))
        assert (found.scheme, found.netloc, found.path) == ("https", self.address, "/oauth2/authorize")
        assert {name: given.pop(name) for name in ("response_type", "client_id", "scope", "code_challenge_method", "prompt")} == {
            "response_type": "code", "client_id": "client1", "scope": "openid email", "code_challenge_method": "S256", "prompt": "login select_account"}
        assert set(given) == {"redirect_uri", "state", "nonce", "code_challenge"}
        back = urlsplit(given["redirect_uri"])
        assert back.scheme == "http" and back.hostname in ("127.0.0.1", "localhost", "::1") and back.path == "/phones/signed-in" and not back.query
        if not more:
            code = secrets.token_urlsafe(20)
            self.codes[code] = given | {"email": email}
            more = {"code": code}
            self.secrets |= {code, given["state"]}
        return f"{back.path}?{urlencode(more | {'state': given['state']})}"

    def _token(self, form: dict[str, str]) -> dict:
        given = self.codes.pop(form["code"])
        assert form["grant_type"] == "authorization_code" and form["client_id"] == "client1" and form["redirect_uri"] == given["redirect_uri"]
        assert text(hashlib.sha256(form["code_verifier"].encode()).digest()) == given["code_challenge"]
        parts = {"token_use": "id", "email": given["email"], "nonce": given["nonce"]}
        token = f"aGVhZGVy.{text(json.dumps(parts).encode())}.{secrets.token_urlsafe(32)}"
        self.secrets |= {token, form["code_verifier"]}
        return {"id_token": token, "access_token": "x.y.z", "refresh_token": "never-used", "expires_in": 300, "token_type": "Bearer"}

    # -- the service -------------------------------------------------------------

    def now(self) -> int:
        return int(time.time() + self.ahead)

    def _proved(self, call: str, body: dict, token: str | None):
        computer = number(body["key"])
        Ed25519PublicKey.from_public_bytes(data(body["key"])).verify(data(body["proof"]), bytes.fromhex(
            digest("okto-nexus ticket 1", "localhost", call, computer, str(body["time"]))))
        if abs(body["time"] - self.now()) > 300:
            return "time"
        if call == "sign-in":
            claims = json.loads(data(token.removeprefix("Bearer ").split(".")[1]))
            assert claims["nonce"] == digest("okto-nexus sign-in 1", body["key"]) and "email" not in body
            if claims["email"] not in self.people:
                return "not_invited"
            self.computers[computer] = {"email": claims["email"], "out": False}
        known = self.computers.get(computer)
        if call == "sign-out":
            if known and known["email"] == body["email"]:
                known["out"] = True
            return {}
        if call == "renew" and (known is None or known["out"] or known["email"] != body["email"]):
            return "signed_out"
        until = self.now() + self.life
        ticket = f"{until}.{secrets.token_urlsafe(32)}"
        self.secrets.add(ticket)
        return {"ticket": ticket, "until": until, "renew": self.now() + self.life * 3 // 7, "now": self.now(), "relays": self.relays,
                **({"email": known["email"]} if call == "sign-in" else {})}

    def _answer(self, call) -> None:
        body = call.rfile.read(int(call.headers.get("content-length") or 0)).decode()
        path = call.path.partition("?")[0]
        form = call.headers.get("content-type") == "application/x-www-form-urlencoded"
        given = {name: values[0] for name, values in parse_qs(body).items()} if form else json.loads(body or "{}")
        self.raw.append(f"{call.requestline}\n{call.headers}{body}")
        self.calls.append((path, given))
        planned = self.answers.get(path)
        if callable(planned):
            planned = planned()
        status, headers = 200, {}
        if planned is None and path in self.answers:
            self._quiet.wait(30)
            call.close_connection = True
            return
        if isinstance(planned, tuple):
            planned, headers = planned
        if planned is ...:
            call.send_response(200)
            for name, value in ({"Content-Length": "60"} | headers).items():
                call.send_header(name, value)
            call.end_headers()
            call.close_connection = True
            with contextlib.suppress(OSError):
                for _ in range(60):
                    self._quiet.wait(0.1)
                    call.wfile.write(b" ")
            return
        if isinstance(planned, int):
            status, found = planned, {"message": "no"}
        elif isinstance(planned, str):
            status, found = 400 if planned in ("form", "time") else 403, {"error": planned, "now": self.now()}
        elif planned is not None:
            found = planned
        elif path == "/v1/info":
            found = {"login": self.address, "client": "client1", "contact": "help@example.com"}
        elif path == "/oauth2/authorize":
            own = dict(parse_qsl(urlsplit(call.path).query))["redirect_uri"]
            back = own.partition("/phones")[0] + self.login(f"https://{self.address}{call.path}")
            found = f'<a href="{html.escape(back)}">Continue as Ana</a>'.encode()
            headers = {"Content-Type": "text/html"}
        elif path == "/oauth2/token":
            found = self._token(given)
        else:
            found = self._proved(path.removeprefix("/v1/"), given, call.headers.get("authorization"))
            if isinstance(found, str):
                status, found = 400 if found == "time" else 403, {"error": found, "now": self.now()}
        if isinstance(found, dict):
            found = json.dumps(found | self.values.get(path, {}) if status == 200 else found).encode()
        call.send_response(status)
        for name, value in ({"Content-Length": str(len(found)), "Cache-Control": "no-store"} | headers).items():
            call.send_header(name, value)
        call.end_headers()
        call.wfile.write(found)
