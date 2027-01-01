"""The sign-in for the use away from home: its states, the renewal of the ticket, and the words of the page Phones.

``docs/sign-in.md`` of okto-nexus-mobile-server-infra is the contract. A person signs in once. After that, this computer
proves its own key and gets new tickets, only while a phone needs the relay. Everything here runs in the event loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import logging
import random
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from nexus_connector_core.console.pairing import new_secret

from ..domain.phones import time_left
from ..errors import ErrorCode, OktoNexusError
from .ports import Clock, PhoneSignIn

LOCAL_ONLY = "The app works only in your local network."
SIGN_IN_SECONDS = 600.0
_MINUTE, _QUARTER, _HOUR, _DAY = 60.0, 900.0, 3600.0, 24 * 3600.0
#: A service that says "renew now" each time must not keep Nexus busy.
_LEAST_SECONDS = 30.0
_LOG = logging.getLogger(__name__)

#: What the page says after a try, before ``LOCAL_ONLY``. The second sentence needs the contact of the service.
_NOT_SIGNED_IN = {
    "": ("Using the app away from home is still in beta, for invited people.",),
    "not_invited": ("{who} has no access yet. Using the app away from your Wi-Fi is still in beta, and we let more people in step by step. "
                    "If we invited you, sign in with exactly that address.",
                    "Would you like to take part? Ask for access at {contact}, and we will review your request."),
    "not_confirmed": ("{who} is not confirmed, so it cannot be used here.", "To ask why, write to {contact}."),
    "too_many": ("This account signed in too often. Try again in a few days.",),
    "no_answer": ("The server does not answer now. Try again later.",),
    "failed": ("The sign-in did not finish. Try again.", "No invitation, or password forgotten? Write to {contact}."),
    "ended": ("To use the app away from home again, sign in.",),
    "not_told": ("The server did not answer.", "If somebody has a copy of this Nexus, write to {contact}."),
}
_TRY = "try_again"
_NO_ANSWER = ("The server does not answer now, so the app works only in your local network. Nexus tries again by itself.",), _TRY
_WRONG_CLOCK = ("The clock of this computer is wrong, so Nexus cannot reach the server. The app works only in your local network.",), _TRY
_NOT_NOW = ("The server does not accept this computer now, so the app works only in your local network. Nexus tries again by itself.",), _TRY
#: ``(text, button)`` for the reasons of the relay. Every other one is ``_NOT_NOW``.
_REFUSED = {
    "full": (("The server has no free place now, so the app works only in your local network. Nexus tries again by itself.",), _TRY),
    "blocked": (("The server does not accept this computer. The app works only in your local network.", "To ask why, write to {contact}."), _TRY),
    "version": (("The server does not work with this version of Nexus, so the app works only in your local network. Update Nexus.",), None),
    "replaced": (("Another computer has a copy of this Nexus, and only one of them works away from home. If you do not know that computer, "
                  "sign out and sign in again.",), "use_here"),
}


class NoAnswer(Exception):
    """Service or login page do not answer, or only with an error of their own."""

    def __init__(self, *, wrong_clock: bool = False) -> None:
        super().__init__()
        self.wrong_clock = wrong_clock


class Refused(Exception):
    """A word of the service, or ``wrong`` for an answer that Nexus does not accept."""

    def __init__(self, word: str, clock: int | None = None) -> None:
        super().__init__(word)
        self.word, self.clock = word, clock


@dataclass(frozen=True)
class Info:
    login: str
    client: str
    contact: str | None


@dataclass(frozen=True)
class Account:
    email: str
    contact: str | None
    #: With it this computer proves itself, ``key.computer`` is its number.
    key: Any
    ticket: str
    #: End of the ticket, and when to ask for the next one, by the clock of the service.
    until: int
    renew: int
    #: Seconds to add to the clock of this computer.
    clock: int
    relays: tuple[str, ...]
    signed_in_at: str = ""


@dataclass(frozen=True, eq=False)
class _Running:
    """A sign-in that waits for the browser."""

    info: Info
    key: Any
    state: str
    secret: str
    back: str
    began: float


def _words(texts: tuple[str, ...], contact: str | None, who: str | None = None) -> str:
    return " ".join(texts if contact else texts[:1]).format(who=who or "This e-mail address", contact=contact)


class PhoneAccount:
    """``on_change`` says that somebody must look at ``account``, ``ready`` and ``describe`` again. ``last_seen`` is the time of
    the last visit of a phone: a clock that is behind must not put the sign-in before it."""

    def __init__(self, service: PhoneSignIn, *, clock: Clock, on_change: Callable[[], None], last_seen: Callable[[], str] = lambda: "") -> None:
        self._service = service
        self._clock = clock
        self._on_change = on_change
        self._last_seen = last_seen
        self.account: Account | None = None
        self._ended = False
        #: The end of the last try, and what is known about it.
        self._tried = ""
        self._who: str | None = None
        self._contact: str | None = None
        self._running: _Running | None = None
        #: The newest question for the login page.
        self._begun: object | None = None
        self._finishing = asyncio.Lock()
        self._writing = asyncio.Lock()
        #: Grows when the person signs out or switches the app off, so that an older sign-in cannot come after that.
        self._turn = 0
        self._keeper: asyncio.Task | None = None
        self._wake = asyncio.Event()
        self._start_again()

    def _start_again(self) -> None:
        """Another account, or none."""
        #: How the last question for a ticket ended: ``""``, ``no_answer``, ``wrong_clock`` or ``signed_out``.
        self._said = ""
        self._asked_at, self._pause = float("-inf"), 0.0
        self._refused_at = float("-inf")
        self._must, self._asking = False, False
        #: There was a question since the relay became necessary.
        self._answered = False

    async def _save(self) -> None:
        """The file follows the state. One at a time, and to its end: an older ticket, or a key that is signed out, must not
        come last."""
        async def write() -> None:
            async with self._writing:
                if self.account is not None:
                    await asyncio.to_thread(self._service.save, self.account)
                else:
                    await asyncio.to_thread(self._service.save_end if self._ended else self._service.forget)

        await asyncio.shield(asyncio.create_task(write(), name="phone-sign-in-file"))

    async def _try_to_save(self) -> None:
        try:
            await self._save()
        except OSError as error:  # Nexus has it in memory, and the next ticket tries again.
            _LOG.warning("Nexus could not save the sign-in of the mobile app: %s", type(error).__name__)

    async def load(self) -> None:
        found = await asyncio.to_thread(self._service.load)
        self._ended = found == "ended"
        self.account = found if isinstance(found, Account) else None

    # -- the sign-in -----------------------------------------------------------

    async def begin(self, back: str) -> str | None:
        """The address of the login page. ``back`` is where the browser returns. None: ``describe`` has the reason."""
        self._tried, self._who = "", None
        self._begun = begun = object()
        try:
            info = await self._service.info()
        except (NoAnswer, Refused) as error:
            if begun is self._begun:
                self._tried = "no_answer" if isinstance(error, NoAnswer) else "failed"
            return None
        if begun is not self._begun:
            return None
        self._contact = info.contact
        self._running = running = _Running(info, self._service.new_key(), new_secret(), new_secret(), back, self._clock.now_epoch())
        return self._service.login_address(info, key=running.key, state=running.state, secret=running.secret, back=back)

    async def finish(self, given: Mapping[str, str]) -> None:
        """The browser came back with ``given`` in its address. Anybody can make such an address, so ``state`` decides."""
        running = self._running
        if running is None:
            # A second call of an address that worked must not look like a mistake.
            if self.account is None and not self._finishing.locked():
                self._tried = "failed"
            return
        if not hmac.compare_digest(running.state.encode(), given.get("state", "").encode()):
            return
        self._running = None
        if not time_left(running.began, SIGN_IN_SECONDS, now=self._clock.now_epoch()):
            self._tried = "failed"
            return
        turn = self._turn
        async with self._finishing:  # The one that comes back last counts.
            if turn != self._turn:
                return
            who = None
            try:
                if "error" in given or not given.get("code"):
                    self._failed(turn, given)
                    return
                token = await self._service.token(running.info, code=given["code"], secret=running.secret, back=running.back)
                if turn != self._turn:  # Signed out or switched off: Nexus asks nobody any more.
                    return
                who = self._service.email_of(token)
                account = await self._service.sign_in(running.key, token, running.info.contact)
            except NoAnswer:
                self._end_try(turn, "no_answer")
            except Refused as error:
                self._end_try(turn, error.word if error.word in ("not_invited", "not_confirmed", "too_many") else "failed", who)
            else:
                if turn == self._turn:
                    self.account = replace(account, signed_in_at=max(self._clock.now_iso(), self._last_seen()))
                    self._ended, self._tried = False, ""
                    self._start_again()
                    self._wake.set()
                    self._on_change()
                    await self._try_to_save()

    def _failed(self, turn: int, given: Mapping[str, str]) -> None:
        """The words of the address only choose a row. The page never shows them."""
        if "not invited" in given.get("error_description", "").lower():
            self._end_try(turn, "not_invited")
        else:
            self._end_try(turn, "no_answer" if given.get("error") == "server_error" else "failed")

    def _end_try(self, turn: int, word: str, who: str | None = None) -> None:
        if turn == self._turn:
            self._tried, self._who = word, who

    def cancel(self) -> None:
        """The person switched the app off, or signs out. A sign-in that runs comes too late."""
        self._turn += 1
        self._running = self._begun = None

    async def sign_out(self) -> None:
        """Here it is done at once, and the file with the key is gone. Then the service has one try. If it does not answer, it
        forgets this computer alone, much later."""
        account = self.account
        self.cancel()
        self.account, self._ended, self._tried, self._who = None, False, "", None
        self._start_again()
        self._on_change()
        saved = asyncio.create_task(self._save(), name="phone-sign-out")
        if account is not None:
            self._contact, turn = account.contact, self._turn
            try:
                await self._service.sign_out(account)
            except (NoAnswer, Refused):
                self._end_try(turn, "not_told")
        try:
            await saved
        except OSError as error:
            raise OktoNexusError(ErrorCode.CONFLICT, "Nexus could not delete the file sign-in.json in the folder phones of its home. "
                                 "Delete it, or this computer is signed in again after the next start.", {}) from error

    # -- the ticket ------------------------------------------------------------

    def need(self, needed: bool) -> None:
        """If the relay is necessary now. Only then Nexus asks for a ticket."""
        needed = needed and self.account is not None
        if self._keeper is not None and self._keeper.done():
            self._keeper = None
        if needed and self._keeper is None:
            self._must = self._asking = self._answered = False
            if self._said != "signed_out":
                self._pause = 0.0
            self._keeper = asyncio.create_task(self._keep(), name="phone-ticket")
        elif needed:
            self._wake.set()  # The computer can have slept for days, and the timer of the task did not notice.
        elif self._keeper is not None:
            self._keeper.cancel()
            self._keeper = None

    def ready(self) -> bool:
        """The relay can be asked. With an old ticket, Nexus asks for a new one first."""
        return self.account is not None and (self._answered or not self._is_over(self.account))

    def refused(self) -> None:
        """The relay does not take the ticket. A new one can help."""
        if self._keeper is not None and not self._left(self._refused_at, _QUARTER):
            self._refused_at = self._clock.now_epoch()
            self._ask_now()

    def try_again(self) -> None:
        """The person asks for it."""
        if self._keeper is not None and self.account is not None and (self._said or self._until_due() <= 0):
            self._ask_now()

    def _ask_now(self) -> None:
        self._must = self._asking = True
        self._wake.set()

    def _left(self, began: float, seconds: float) -> float:
        return time_left(began, seconds, now=self._clock.now_epoch())

    def _now(self, account: Account) -> float:
        """The time of the service."""
        return self._clock.now_epoch() + account.clock

    def _is_over(self, account: Account) -> bool:
        return self._now(account) >= account.until

    def _until_due(self) -> float:
        return min(self.account.renew, self.account.until) - self._now(self.account)

    async def _keep(self) -> None:
        while self.account is not None:
            self._wake.clear()
            wait = self._left(self._asked_at, self._pause)
            if self._must or self._until_due() <= 0 and not wait:
                await self._ask(self.account)
                continue
            # A computer can sleep, and its clock can change. So Nexus looks once an hour.
            seconds = max(self._until_due(), wait)
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(min(max(seconds, 0.05), _HOUR)):
                    await self._wake.wait()

    async def _ask(self, account: Account) -> None:
        self._must, self._asking = False, True
        changed: dict[str, Any] = {}
        try:
            changed, said = await self._service.renew(account), ""
        except NoAnswer as error:
            said = "wrong_clock" if error.wrong_clock else "no_answer"
        except Refused as error:
            said = "signed_out" if error.word == "signed_out" else "no_answer"
            changed = {} if error.clock is None else {"clock": error.clock}
        except Exception as error:  # Nothing that a server does ends this task.
            _LOG.error("Nexus could not ask for a new ticket.", exc_info=error)
            said = "no_answer"
        if self.account is not account:  # Signed out, or in again.
            return
        self._asking, self._answered, self._asked_at = False, True, self._clock.now_epoch()
        if changed:
            self.account = account = replace(account, **changed)
        if said == "signed_out" and self._is_over(account):
            self.account, self._ended = None, True
        elif said == "signed_out":  # It can be a mistake of the service. Nexus asks again at the end of the ticket, or in a day.
            self._pause = min(_DAY, account.until - self._now(account) + 1)
        elif said:
            again = self._said in ("no_answer", "wrong_clock")
            self._pause = min(max(2 * self._pause, _MINUTE), _HOUR) if again else _MINUTE
            self._asked_at += random.uniform(-0.1, 0) * self._pause  # Many computers must not come back in the same second.
        else:
            self._pause = _LEAST_SECONDS
        self._said = said
        self._on_change()
        if changed or self._ended:
            await self._try_to_save()

    # -- the page --------------------------------------------------------------

    def describe(self, *, phones: int, entered: int, relay: tuple[str, str], wrong_clock: bool) -> dict[str, Any]:
        """``phones`` is their number, and ``entered`` how many know this sign-in. ``relay`` is the state of the connection."""
        account, tried = self.account, self._tried
        failed = _words(_NOT_SIGNED_IN[tried], self._contact, self._who) if tried else None
        if account is None:
            words = failed or _words(_NOT_SIGNED_IN["ended" if self._ended else ""], None)
            return {"state": "ended" if self._ended else "out", "email": None, "connection": None, "text": f"{words} {LOCAL_ONLY}",
                    "works": False, "problem": bool(tried), "button": None, "failed": None}
        connection, problem, button = self._connection(relay, wrong_clock)
        works = connection == "connected" and entered > 0
        if problem:
            words = _words(problem, account.contact)
        elif not phones:
            words = "Connect a phone, and the app also works away from home."
        elif not entered:
            words = "Now open the app once at home. After that it also works away from home."
        else:
            words = "The app also works away from home." if works else "Connecting to the server…"
        return {"state": "in", "email": account.email, "connection": connection, "text": f"Signed in as {account.email}. {words}",
                "works": works, "problem": bool(problem), "button": button, "failed": failed}

    def _connection(self, relay: tuple[str, str], wrong_clock: bool) -> tuple[str, tuple[str, ...] | None, str | None]:
        """``(connection, texts of the problem, button)``."""
        state, reason = relay
        if self._keeper is None:
            return "idle", None, None
        if state in ("connected", "connecting", "waiting"):
            return "connected" if state == "connected" else "connecting", None, None
        if state == "no_answer":
            return "trying", *(_WRONG_CLOCK if wrong_clock else _NO_ANSWER)
        if reason == "ticket":
            if self._asking:
                return "connecting", None, None
            return "trying", *{"no_answer": _NO_ANSWER, "wrong_clock": _WRONG_CLOCK}.get(self._said, _NOT_NOW)
        return "trying", *_REFUSED.get(reason, _NOT_NOW)
