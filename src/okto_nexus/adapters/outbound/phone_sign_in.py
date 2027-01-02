"""What Nexus says to the ticket service and to its login page, and the file with the result.

``docs/sign-in.md`` of okto-nexus-mobile-server-infra is the contract. The service is a stranger: its answers reach the page
Phones, and that page has the power of a shell. So one wrong value refuses the whole answer. No token is written or logged.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import http.client
import json
import logging
import re
import socket
import ssl
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from nexus_connector_core.console.pairing import digest

from ...application.phone_account import Account, Info, NoAnswer, Refused
from ...config import server_address
from ...errors import OktoNexusError
from .phone_relay import ComputerKey, base64url, clock_is_wrong, split_address, tls_context, write_secret

_CALL_SECONDS = 10.0
_SIGN_OUT_SECONDS = 5.0
_MAX_ANSWER, _MAX_PAGE = 4 * 1024, 64 * 1024
_MAX_RELAYS = 4
#: Unix time until the year 5138.
_MAX_TIME = 10**11
_EMAIL = re.compile(r"(?=.{3,254}\Z)[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
_CLIENT = re.compile(r"[A-Za-z0-9]{1,128}")
_TICKET = re.compile(r"[0-9]{1,12}\.[A-Za-z0-9_-]{1,200}")
_WORDS = frozenset({"form", "denied", "time", "not_invited", "not_confirmed", "too_many", "signed_out"})
_LOG = logging.getLogger(__name__)


def is_email(value: object) -> bool:
    return isinstance(value, str) and _EMAIL.fullmatch(value) is not None


def _is_time(value: object) -> bool:
    return type(value) is int and 0 < value < _MAX_TIME


class PhoneSignInService:
    """``service`` is the only address that Nexus has. The service names the others. ``local`` allows them to be on this
    computer and to have a port, for tests and own services."""

    def __init__(self, home: Path, *, service: str, authority: str, local: bool, now: Callable[[], float]) -> None:
        self._path = Path(home) / "phones" / "sign-in.json"
        self._service = service
        self._authority = authority
        self._local = local
        self._now = now
        self._context: ssl.SSLContext | None = None

    # -- the file ------------------------------------------------------------

    def load(self) -> Account | str | None:
        """What the last sign-in left, ``"ended"``, or None. A broken file is no sign-in."""
        try:
            found = json.loads(self._path.read_bytes())
            if found["service"] != self._service:
                return None
            if found.get("ended") is True:
                return "ended"
            relays, clock = self._relays(found["relays"]), found["clock"]
            if not (relays and is_email(found["email"]) and (found["contact"] is None or is_email(found["contact"]))
                    and self._is_ticket(found) and type(clock) is int and abs(clock) < _MAX_TIME and isinstance(found["signed_in_at"], str)):
                raise ValueError
            return Account(email=found["email"], contact=found["contact"], key=ComputerKey.from_text(found["key"]), ticket=found["ticket"],
                           until=found["until"], renew=found["renew"], clock=clock, relays=relays, signed_in_at=found["signed_in_at"])
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            _LOG.warning("Nexus cannot read %s, so the mobile app is not signed in.", self._path)
            return None

    def save(self, account: Account) -> None:
        self._write({"email": account.email, "contact": account.contact, "key": account.key.secret_text(), "ticket": account.ticket,
                     "until": account.until, "renew": account.renew, "clock": account.clock, "relays": account.relays,
                     "signed_in_at": account.signed_in_at})

    def save_end(self) -> None:
        self._write({"ended": True})

    def forget(self) -> None:
        # An interrupted ``write_secret`` can leave the key in the second one.
        for path in (self._path, self._path.with_suffix(".part")):
            path.unlink(missing_ok=True)

    def _write(self, values: dict[str, Any]) -> None:
        write_secret(self._path, json.dumps({"service": self._service} | values).encode())

    # -- the checks ----------------------------------------------------------

    def _host(self, value: object) -> str | None:
        """Only a name, and exactly in the form that Nexus writes itself."""
        try:
            name = server_address(value) if isinstance(value, str) else ""
        except OktoNexusError:
            return None
        far = name.rpartition(".")[2] != "localhost" and ":" not in name  # A browser also finds x.localhost here.
        return name if name and name == value and (far or self._local) else None

    def _relays(self, value: object) -> tuple[str, ...] | None:
        if not isinstance(value, list) or not 0 < len(value) <= _MAX_RELAYS:
            return None
        names = [self._host(name) for name in value]
        return None if None in names else tuple(dict.fromkeys(names))

    @staticmethod
    def _is_ticket(values: dict[str, Any]) -> bool:
        ticket = values.get("ticket")
        return isinstance(ticket, str) and _TICKET.fullmatch(ticket) is not None and _is_time(values.get("until")) and _is_time(values.get("renew"))

    # -- the login page ------------------------------------------------------

    @staticmethod
    def new_key() -> ComputerKey:
        return ComputerKey()

    async def info(self) -> Info:
        status, found = await self._ask("GET", self._service, "/v1/info", limit=_MAX_ANSWER)
        login, client, contact = (self._host(found.get("login")), found.get("client"), found.get("contact")) if status == 200 else (None,) * 3
        # Nobody has to name a contact. Without it, the texts leave the sentence out.
        if login is None or not isinstance(client, str) or not _CLIENT.fullmatch(client) or contact not in (None, "") and not is_email(contact):
            raise Refused("wrong")
        return Info(login, client, contact or None)

    @staticmethod
    def login_address(info: Info, *, key: ComputerKey, state: str, secret: str, back: str) -> str:
        return f"https://{info.login}/oauth2/authorize?" + urlencode({
            "response_type": "code", "client_id": info.client, "scope": "openid email", "redirect_uri": back, "state": state,
            "nonce": digest("okto-nexus sign-in 1", key.public), "code_challenge": base64url(hashlib.sha256(secret.encode()).digest()),
            "code_challenge_method": "S256", "prompt": "login select_account"}, quote_via=quote)

    async def token(self, info: Info, *, code: str, secret: str, back: str) -> str:
        """The ID token. Nexus forgets the others."""
        body = urlencode({"grant_type": "authorization_code", "client_id": info.client, "code": code, "redirect_uri": back,
                          "code_verifier": secret})
        status, found = await self._ask("POST", info.login, "/oauth2/token", limit=_MAX_PAGE, body=body.encode(),
                                        headers={"Content-Type": "application/x-www-form-urlencoded"})
        token = found.get("id_token")
        if status != 200 or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+){2}", token):
            raise Refused("wrong")
        return token

    @staticmethod
    def email_of(token: str) -> str | None:
        """Only for a text on the page. The service decides, and it checks the signature."""
        with contextlib.suppress(ValueError, AttributeError, RecursionError):
            part = token.split(".")[1]
            email = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4))).get("email")
            return email if is_email(email) else None
        return None

    # -- the ticket service --------------------------------------------------

    async def sign_in(self, key: ComputerKey, token: str, contact: str | None) -> Account:
        found = await self._proved("sign-in", key, 0, headers={"Authorization": f"Bearer {token}"})
        if not is_email(found.get("email")):
            raise Refused("wrong")
        return Account(email=found["email"], contact=contact, key=key, **self._new_ticket(found))

    async def renew(self, account: Account) -> dict[str, Any]:
        """What changes in ``account``."""
        return self._new_ticket(await self._proved("renew", account.key, account.clock, {"email": account.email}))

    async def sign_out(self, account: Account) -> None:
        try:
            async with asyncio.timeout(_SIGN_OUT_SECONDS):
                await self._proved("sign-out", account.key, account.clock, {"email": account.email})
        except TimeoutError:
            raise NoAnswer from None

    def _new_ticket(self, found: dict[str, Any]) -> dict[str, Any]:
        relays = self._relays(found.get("relays"))
        if not relays or not self._is_ticket(found) or not _is_time(found.get("now")):
            raise Refused("wrong")
        return {"ticket": found["ticket"], "until": found["until"], "renew": found["renew"], "clock": self._difference(found["now"]),
                "relays": relays}

    def _difference(self, now: int) -> int:
        """What the clock of this computer lacks to the one of the service."""
        return round(now - self._now())

    async def _proved(self, call: str, key: ComputerKey, clock: int, more: dict[str, str] | None = None,
                      headers: dict[str, str] | None = None) -> dict[str, Any]:
        again = True
        while True:
            at = int(self._now()) + clock
            proof = key.sign("okto-nexus ticket 1", split_address(self._service)[0], call, key.computer, str(at))
            body = json.dumps({"key": key.public, "time": at, "proof": proof} | (more or {})).encode()
            status, found = await self._ask("POST", self._service, f"/v1/{call}", limit=_MAX_ANSWER, body=body,
                                            headers={"Content-Type": "application/json"} | (headers or {}))
            if status == 200:
                return found
            word = found.get("error") if status in (400, 403) else None
            word = word if isinstance(word, str) and word in _WORDS else "wrong"
            learned = self._difference(found["now"]) if word != "wrong" and _is_time(found.get("now")) else None
            if word != "time" or learned is None or not again:
                raise Refused(word, learned)
            again, clock = False, learned

    # -- one call ------------------------------------------------------------

    async def _ask(self, method: str, address: str, path: str, *, limit: int, body: bytes | None = None,
                   headers: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
        """``(status, object)``, with an empty object for another body. Nobody follows a redirect. The system can look for a
        name for half a minute, and the threads of the event loop belong to all of Nexus. So a call has a thread of its own."""
        loop = asyncio.get_running_loop()
        done, used = loop.create_future(), []

        def work() -> None:
            try:
                self._context = self._context or tls_context(self._authority)
                name, port = split_address(address)
                connection = http.client.HTTPSConnection(name, port, timeout=_CALL_SECONDS, context=self._context)
                try:
                    connection.connect()
                    used.append(connection.sock)  # After "Connection: close", the connection does not know it any more.
                    if done.cancelled():
                        raise TimeoutError
                    connection.request(method, path, body, headers or {})
                    response = connection.getresponse()
                    answer: Any = response.status, response.read(limit + 1)
                finally:
                    connection.close()
            except Exception as error:  # Nothing that a server does ends more than this call.
                answer = error
            with contextlib.suppress(RuntimeError):  # Nexus ended meanwhile.
                loop.call_soon_threadsafe(lambda: done.cancelled() or done.set_result(answer))

        threading.Thread(target=work, name="phone-sign-in", daemon=True).start()
        try:
            async with asyncio.timeout(_CALL_SECONDS):
                answer = await done
        except TimeoutError:
            raise NoAnswer from None
        finally:
            if not done.done() or done.cancelled():  # A server that sends one byte from time to time would keep the thread.
                for connected in used:
                    with contextlib.suppress(OSError):
                        connected.shutdown(socket.SHUT_RDWR)
        if isinstance(answer, Exception):
            _LOG.info("The server for the sign-in does not answer: %s", type(answer).__name__)
            raise NoAnswer(wrong_clock=clock_is_wrong(answer))
        status, data = answer
        if status == 429 or status >= 500:
            raise NoAnswer
        try:
            found = json.loads(data) if len(data) <= limit else None
        except (ValueError, RecursionError):
            found = None
        return status, found if isinstance(found, dict) else {}
