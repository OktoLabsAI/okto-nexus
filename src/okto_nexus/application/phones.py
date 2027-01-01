"""The phones of the person: QR code, binding, entry, sessions and removal.

``docs/phone-port.md`` of okto-nexus-mobile is the contract. Everything here runs in the event loop,
so nothing needs a lock except the changes that wait for the database.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hmac
import logging
import re
import secrets
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass, field, replace
from typing import Any

from nexus_connector_core.console.pairing import digest, new_secret

from ..domain.phones import MAX_PHONES, PROTOCOL, Phone, app_is_new_enough, clean_name, qr_text, time_left
from ..errors import ErrorCode, OktoNexusError
from .ports import Clock, PhoneRepository

BINDING_SECONDS = 600.0
MAX_PASSES = 32
_WAIT_SECONDS = 25.0
_CHALLENGE_SECONDS = 30.0
_SESSION_SECONDS = _NEXT_CHALLENGE_SECONDS = 24 * 3600.0
_REMOVED_SECONDS = 7 * 24 * 3600.0
#: The last answer that used a pass can still be on its way.
_LAST_ANSWER_SECONDS = 30.0
_SAVE_SECONDS = 300.0
_MAX_SESSIONS = _MAX_CHALLENGES = 4
_LETTERS = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_LOG = logging.getLogger(__name__)


def phone_code(*, fingerprint: str, key: str, phone: str, nexus: str) -> str:
    """``pairing_code`` of the Connector Core with another first text."""
    data = bytes.fromhex(digest("okto-nexus phone pairing 1", fingerprint, digest(key), phone, nexus))
    letters = base64.b32encode(data[:5]).decode()[:6].translate(_LETTERS)
    return f"{letters[:3]}-{letters[3:]}"


class PhoneRefused(Exception):
    """``closed``, ``denied``, ``version``, ``removed`` or ``session``."""

    def __init__(self, status: int, word: str) -> None:
        super().__init__(word)
        self.status, self.word = status, word


@dataclass(eq=False)
class Session:
    phone_id: str
    began: float
    ended: bool = False


@dataclass(eq=False)
class _Invitation:
    secret: str
    relay_pass: str
    began: float


@dataclass(eq=False)
class _Binding:
    """A phone that came with the secret of the QR code, until it entered once."""

    asked: dict[str, Any]
    key: str
    relay_pass: str
    began: float
    seconds: float = BINDING_SECONDS
    binding_id: str = field(default_factory=lambda: secrets.token_hex(8))
    number: str = field(default_factory=new_secret)
    phone_number: str | None = None
    code: str | None = None
    #: The first ``wait`` came, so the phone has all answers before it.
    waited: bool = False
    state: str | None = None
    decided: asyncio.Event = field(default_factory=asyncio.Event)
    phone_id: str | None = None

    def decide(self, state: str) -> None:
        self.state = state
        self.decided.set()


class PhoneService:
    """``server()`` is ``(number of this computer, names of relays)``, or None when the app works only at home."""

    def __init__(self, *, factory, repository: PhoneRepository, clock: Clock, fingerprint: str, name: str, version: str,
                 clean_key: Callable[[str], str | None], proof_is_right: Callable[[str, str, bytes], bool],
                 addresses: Callable[[], list[str]], server: Callable[[], tuple[str, list[str]] | None]) -> None:
        self._factory = factory
        self._repository = repository
        self._clock = clock
        self._fingerprint = fingerprint
        self._name = name
        self._version = version
        self._clean_key = clean_key
        self._proof_is_right = proof_is_right
        self._addresses = addresses
        self._server = server
        #: Somebody must look at ``wanted`` and ``passes`` again.
        self.on_change: Callable[[], None] = lambda: None
        self.on_end: Callable[[Session], None] = lambda session: None
        #: Without the list of phones, each phone would get ``removed`` and delete its data.
        self.loaded = False
        self._writing = asyncio.Lock()
        self._phones: dict[str, Phone] = {}
        #: When the disk got ``last_seen_at``, and the phones that were here since then.
        self._saved: dict[str, float] = {}
        self._seen: set[str] = set()
        self._clear()

    def _clear(self) -> None:
        self._invitation: _Invitation | None = None
        self._bindings: dict[str, _Binding] = {}
        self._sessions: dict[str, Session] = {}
        self._challenges: dict[str, dict[str, float]] = {}
        self._next: dict[str, tuple[str, float]] = {}
        self._old_passes: dict[str, float] = {}

    def _left(self, began: float, seconds: float) -> float:
        return time_left(began, seconds, now=self._clock.now_epoch())

    async def _write(self, change: Callable[[Any], None]) -> None:
        def write() -> None:
            with self._factory.unit_of_work() as uow:
                change(uow)

        await asyncio.to_thread(write)

    # -- on and off ----------------------------------------------------------

    async def load(self) -> None:
        def read() -> list[Phone]:
            with self._factory.unit_of_work(write=False) as uow:
                return self._repository.all(uow)

        phones = await asyncio.to_thread(read)
        self._phones = {phone.phone_id: phone for phone in phones}
        self._saved = {phone.phone_id: self._clock.now_epoch() for phone in phones}
        self.loaded = True

    async def close(self) -> None:
        """Sessions, QR code and bindings end. The phones stay on the disk."""
        self.forget_connections()
        async with self._writing:  # A change that runs now ends first.
            phones, self.loaded = self._phones, False
            self._phones = {}
        await self._save_seen(phones.values())

    def forget_connections(self) -> None:
        for binding in self._bindings.values():
            binding.decide("closed")
        for session in self._sessions.values():
            self._end(session)
        self._clear()

    async def tidy(self) -> None:
        """What is too old ends. Each use looks at the time too."""
        if self._invitation and not self._left(self._invitation.began, BINDING_SECONDS):
            self._invitation = None
        for binding in list(self._bindings.values()):
            if not self._left(binding.began, binding.seconds):
                self._drop(binding)
        for old in [old for old, began in self._old_passes.items() if not self._left(began, _LAST_ANSWER_SECONDS)]:
            del self._old_passes[old]
        for token, session in list(self._sessions.items()):
            if not self._left(session.began, _SESSION_SECONDS):
                self._end(self._sessions.pop(token))
        with self._logged("Nexus could not delete an old phone"):
            async with self._writing:
                bound = {binding.phone_id for binding in self._bindings.values()}
                # A phone that never entered lost its number with its binding, so it can never come.
                for phone in [phone for phone in self._phones.values() if phone.phone_id not in bound and (
                        phone.last_seen_at is None if phone.removed_at is None
                        else not self._left(phone.removed_at, _REMOVED_SECONDS))]:
                    await self._delete(phone)
        await self._save_seen([phone for phone in self._phones.values()
                               if self._clock.now_epoch() - self._saved.get(phone.phone_id, 0) >= _SAVE_SECONDS])

    def next_end(self) -> float:
        """Seconds until ``tidy`` has something to do."""
        def ends() -> Iterator[float]:
            if self._invitation:
                yield self._left(self._invitation.began, BINDING_SECONDS)
            yield from (self._left(binding.began, binding.seconds) for binding in self._bindings.values())
            yield from (self._left(began, _LAST_ANSWER_SECONDS) for began in self._old_passes.values())

        return min(ends(), default=float("inf"))

    async def _save_seen(self, phones) -> None:
        phones = [phone for phone in phones if phone.last_seen_at and phone.phone_id in self._seen]
        if not phones:
            return

        def change(uow) -> None:
            for phone in phones:
                self._repository.seen(uow, phone.phone_id, at=phone.last_seen_at, app_version=phone.app_version)

        with self._logged("Nexus could not save when a phone was here"):
            await self._write(change)
            for phone in phones:
                self._seen.discard(phone.phone_id)
                self._saved[phone.phone_id] = self._clock.now_epoch()

    @staticmethod
    @contextlib.contextmanager
    def _logged(what: str) -> Iterator[None]:
        """The next look tries it again."""
        try:
            yield
        except OktoNexusError as error:
            _LOG.warning("%s: %s", what, error.message)

    # -- the person at the computer --------------------------------------------

    def _living(self) -> list[Phone]:
        return [phone for phone in self._phones.values() if phone.removed_at is None]

    def describe(self) -> dict[str, Any]:
        waiting = next((binding for binding in self._bindings.values()
                        if binding.code and not binding.state and self._left(binding.began, binding.seconds)), None)
        invitation = self._invitation
        return {
            "phones": [{"id": phone.phone_id, "name": phone.name, "model": phone.model, "app_version": phone.app_version,
                        "created_at": phone.created_at, "last_seen_at": phone.last_seen_at} for phone in self._living()],
            "pending": waiting and {"id": waiting.binding_id, "name": self._names(waiting)[0], "model": self._names(waiting)[1],
                                    "code": waiting.code},
            "expects_seconds": round(self._left(invitation.began, BINDING_SECONDS)) if invitation else 0,
        }

    def check_free_place(self) -> None:
        if len(self._living()) >= MAX_PHONES:
            raise OktoNexusError(ErrorCode.CONFLICT, f"Nexus can have {MAX_PHONES} phones. Remove one that you do not use any more.", {})

    def invite(self) -> str:
        """The text of a new QR code. It replaces the older one and the phone that waits."""
        self.check_free_place()
        for binding in list(self._bindings.values()):
            if binding.state != "allowed":
                self._drop(binding)
        self._invitation = _Invitation(new_secret(), new_secret(), self._clock.now_epoch())
        computer, relays = self._server() or (None, [])
        text = qr_text(fingerprint=base64.urlsafe_b64encode(bytes.fromhex(self._fingerprint)).decode().rstrip("="),
                       secret=self._invitation.secret, name=self._name, addresses=self._addresses(), computer=computer,
                       relays=relays, relay_pass=self._invitation.relay_pass)
        self.on_change()
        return text

    def _pending(self, binding_id: str) -> _Binding:
        binding = self._bindings.get(binding_id)
        if binding is None or not binding.code or binding.state or not self._left(binding.began, binding.seconds):
            raise OktoNexusError(ErrorCode.NOT_FOUND, "This phone does not wait any more. Connect it again.", {})
        return binding

    async def allow(self, binding_id: str) -> str:
        async with self._writing:
            binding = self._pending(binding_id)
            known = next((phone for phone in self._phones.values() if phone.public_key == binding.key), None)
            if known is None or known.removed_at is not None:
                self.check_free_place()
            name, model = self._names(binding)
            phone = Phone(binding.binding_id, name, model, binding.key, new_secret(), binding.asked["app"], self._clock.now_iso())
            if known is not None:
                phone = replace(phone, phone_id=known.phone_id, created_at=known.created_at, last_seen_at=known.last_seen_at,
                                name=known.name if known.removed_at is None else name)
            await self._write(lambda uow: self._repository.save(uow, phone))
            self._phones[phone.phone_id] = phone
            if known is not None:
                self._give_up(known.relay_pass)
                self.end_phone(known.phone_id)
            if not binding.state:  # The person can ask for a new QR code at the same moment.
                binding.phone_id, binding.began = phone.phone_id, self._clock.now_epoch()
                binding.decide("allowed")
        self.on_change()
        return phone.phone_id

    def refuse(self, binding_id: str) -> None:
        binding = self._pending(binding_id)
        binding.began, binding.seconds = self._clock.now_epoch(), _LAST_ANSWER_SECONDS
        binding.decide("refused")
        self.on_change()

    def _known(self, phone_id: str) -> Phone:
        phone = self._phones.get(phone_id)
        if phone is None or phone.removed_at is not None:
            raise OktoNexusError(ErrorCode.NOT_FOUND, "Nexus does not know this phone.", {})
        return phone

    async def rename(self, phone_id: str, name: str) -> None:
        name = clean_name(name, "")
        if not name:
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, "Enter a name for this phone.", {})
        async with self._writing:
            phone = replace(self._known(phone_id), name=name)
            await self._write(lambda uow: self._repository.save(uow, phone))
            self._phones[phone_id] = replace(self._phones[phone_id], name=name)

    async def remove(self, phone_id: str) -> None:
        async with self._writing:
            phone = self._known(phone_id)
            if phone.last_seen_at is None:
                await self._delete(phone)
            else:
                removed = replace(phone, removed_at=self._clock.now_epoch())

                def change(uow) -> None:
                    self._repository.save(uow, removed)
                    self._repository.forget_commands(uow, phone_id)

                await self._write(change)
                self._phones[phone_id] = removed
        self.end_phone(phone_id)
        self.on_change()

    async def forget_all(self) -> None:
        """The database has no phone any more."""
        async with self._writing:
            self._phones.clear()
            self.forget_connections()
        self.on_change()

    async def _delete(self, phone: Phone) -> None:
        await self._write(lambda uow: self._repository.delete(uow, phone.phone_id))
        self._phones.pop(phone.phone_id, None)
        self._saved.pop(phone.phone_id, None)
        self._give_up(phone.relay_pass)

    # -- port and relay --------------------------------------------------------

    def wanted(self) -> bool:
        """The port is open, and the server connected, only while somebody can use it. A removed phone counts until
        it knows that, also the last one: it can be a stolen one, and it deletes its data then."""
        return bool(self._phones or self._bindings or self._old_passes or (
            self._invitation and self._left(self._invitation.began, BINDING_SECONDS)))

    def passes(self) -> list[str]:
        """Their digests. The phones that the person uses come first."""
        removed = sorted((phone for phone in self._phones.values() if phone.removed_at is not None),
                         key=lambda phone: -phone.removed_at)
        passes = [phone.relay_pass for phone in self._living()]
        passes += [self._invitation.relay_pass] if self._invitation else []
        passes += [binding.relay_pass for binding in self._bindings.values()]
        passes += [*self._old_passes, *(phone.relay_pass for phone in removed)]
        return [digest(relay_pass) for relay_pass in passes[:MAX_PASSES]]

    def _give_up(self, relay_pass: str) -> None:
        self._old_passes[relay_pass] = self._clock.now_epoch()

    def _drop(self, binding: _Binding) -> None:
        if self._bindings.pop(binding.binding_id, None):
            self._give_up(binding.relay_pass)
        if not binding.state:
            binding.decide("closed")

    def _end(self, session: Session) -> None:
        session.ended = True
        self.on_end(session)

    def end_sessions(self) -> None:
        """The way from outside is another one, or there is none any more. The phones enter again alone and learn it."""
        for session in self._sessions.values():
            self._end(session)
        self._sessions.clear()

    def with_session(self) -> set[str]:
        return {session.phone_id for session in self._sessions.values()}

    def last_seen(self) -> str:
        return max((phone.last_seen_at or "" for phone in self._phones.values()), default="")

    def end_phone(self, phone_id: str) -> None:
        for token, session in list(self._sessions.items()):
            if session.phone_id == phone_id:
                self._end(self._sessions.pop(token))
        self._challenges.pop(phone_id, None)
        self._next.pop(phone_id, None)
        for binding in list(self._bindings.values()):
            if binding.phone_id == phone_id:
                self._drop(binding)

    # -- binding, from the phone -------------------------------------------------

    @staticmethod
    def _names(binding: _Binding) -> tuple[str, str]:
        return clean_name(binding.asked["name"], "Phone"), clean_name(binding.asked["model"], "")

    @staticmethod
    def _texts(body: dict[str, Any], *names: str) -> list[str]:
        values = [body.get(name) for name in names]
        if not all(isinstance(value, str) for value in values):
            raise PhoneRefused(403, "denied")
        return values

    def pair(self, body: dict[str, Any]) -> dict[str, Any]:
        secret, key, promise, *_ = self._texts(body, "secret", "key", "promise", "name", "model")
        for binding in self._bindings.values():
            if binding.asked == body and not binding.phone_number and self._left(binding.began, binding.seconds):
                return {"id": binding.binding_id, "number": binding.number}
        invitation = self._invitation
        if invitation is None or not self._left(invitation.began, BINDING_SECONDS) \
                or not hmac.compare_digest(digest(invitation.secret), digest(secret)):
            raise PhoneRefused(403, "closed")
        if not app_is_new_enough(body.get("app")):  # The person can update the app and use the same QR code.
            raise PhoneRefused(403, "version")
        clean = self._clean_key(key)
        if clean is None or not _DIGEST.fullmatch(promise):
            raise PhoneRefused(403, "denied")
        self._invitation = None
        binding = _Binding(asked=dict(body), key=clean, relay_pass=invitation.relay_pass, began=self._clock.now_epoch())
        self._bindings[binding.binding_id] = binding
        return {"id": binding.binding_id, "number": binding.number}

    def number(self, body: dict[str, Any]) -> dict[str, Any]:
        binding_id, number = self._texts(body, "id", "number")
        binding = self._bindings.get(binding_id)
        if binding is None or binding.waited or not self._left(binding.began, binding.seconds):
            raise PhoneRefused(403, "closed")
        if digest(number) != binding.asked["promise"]:
            if not binding.phone_number:  # One try only.
                self._drop(binding)
                self.on_change()
            raise PhoneRefused(403, "denied")
        binding.phone_number = number
        binding.code = phone_code(fingerprint=self._fingerprint, key=binding.asked["key"], phone=number, nexus=binding.number)
        return {"wait": self._name}

    def wait(self, body: dict[str, Any]) -> Awaitable[dict[str, Any]]:
        [binding_id] = self._texts(body, "id")
        binding = self._bindings.get(binding_id)
        if binding is None or not binding.code or not self._left(binding.began, binding.seconds):
            raise PhoneRefused(403, "closed")
        binding.waited = True
        return self._decision(binding)

    async def _decision(self, binding: _Binding) -> dict[str, Any]:
        try:
            async with asyncio.timeout(_WAIT_SECONDS):
                await binding.decided.wait()
        except TimeoutError:
            return {"state": "waiting"}
        phone = self._phones.get(binding.phone_id or "")
        if binding.state == "allowed" and phone is not None:
            return {"state": "allowed", "phone": phone.phone_id, **self._reach(phone)}
        if binding.state == "refused":
            return {"state": "refused"}
        raise PhoneRefused(403, "closed")

    def _reach(self, phone: Phone) -> dict[str, Any]:
        """What the phone needs away from home."""
        found = self._server()
        return {} if found is None else {"computer": found[0], "relays": found[1], "pass": phone.relay_pass}

    # -- entry, from the phone ---------------------------------------------------

    def challenge(self, body: dict[str, Any]) -> dict[str, Any]:
        [phone_id] = self._texts(body, "phone")
        value = new_secret()
        if phone_id in self._phones:  # Else the answer looks the same, and the next step says it.
            own = self._challenges.setdefault(phone_id, {})
            while len(own) >= _MAX_CHALLENGES:
                del own[next(iter(own))]
            own[value] = self._clock.now_epoch()
        return {"challenge": value}

    def _take(self, phone_id: str, challenge: str) -> bool:
        began = self._challenges.get(phone_id, {}).pop(challenge, None)
        if began is not None:
            return self._left(began, _CHALLENGE_SECONDS) > 0
        if phone_id not in self._next or self._next[phone_id][0] != challenge:
            return False
        return self._left(self._next.pop(phone_id)[1], _NEXT_CHALLENGE_SECONDS) > 0

    async def enter(self, body: dict[str, Any]) -> dict[str, Any]:
        phone_id, challenge, proof = self._texts(body, "phone", "challenge", "proof")
        phone = self._phones.get(phone_id)
        taken = self._take(phone_id, challenge)
        signed = bytes.fromhex(digest("okto-nexus phone 1", self._fingerprint, phone_id, challenge))
        proved = phone is not None and self._proof_is_right(phone.public_key, proof, signed)
        if phone is None or phone.removed_at is not None:
            if proved:  # Nobody else ends the wait for this phone, or it would lose its last way to learn this.
                await self._learned(phone)
            raise PhoneRefused(401, "removed")
        if not app_is_new_enough(body.get("app")):
            raise PhoneRefused(403, "version")
        if not taken or not proved:
            raise PhoneRefused(403, "denied")
        first = phone.last_seen_at is None
        self._touch(phone_id, app_version=body["app"])
        own = [token for token, session in self._sessions.items() if session.phone_id == phone_id]
        for token in own[:max(0, len(own) - _MAX_SESSIONS + 1)]:
            self._end(self._sessions.pop(token))
        token, following = new_secret(), new_secret()
        now = self._clock.now_epoch()
        self._sessions[digest(token)] = Session(phone_id, now)
        self._next[phone_id] = (following, now)
        for binding in list(self._bindings.values()):
            if binding.phone_id == phone_id:
                self._drop(binding)
        if first:  # Without this row, a restart of Nexus would take the phone for one that never came.
            await self._save_seen([self._phones[phone_id]])
        self.on_change()
        return {"session": token, "protocol": PROTOCOL, "nexus": self._version, "now": int(self._clock.now_epoch() * 1000),
                "addresses": self._addresses(), **self._reach(phone), "challenge": following}

    async def _learned(self, phone: Phone) -> None:
        with self._logged("Nexus could not delete a removed phone"):
            async with self._writing:
                if self._phones.get(phone.phone_id) == phone:
                    await self._delete(phone)
        self.on_change()

    def _touch(self, phone_id: str, **changed: Any) -> None:
        self._phones[phone_id] = replace(self._phones[phone_id], last_seen_at=self._clock.now_iso(), **changed)
        self._seen.add(phone_id)

    def session(self, token: str) -> Session | None:
        """Only a dictionary, never the disk: everybody in the network can ask."""
        session = self._sessions.get(digest(token))
        if session is None or not self._left(session.began, _SESSION_SECONDS):
            return None
        phone = self._phones.get(session.phone_id)
        if phone is None or phone.removed_at is not None:
            return None
        self._touch(session.phone_id)
        return session

    async def forget(self, session: Session) -> dict[str, Any]:
        """The wish of the phone. The caller sends the answer and then ends its connections with ``end_phone``."""
        async with self._writing:
            phone = self._phones.get(session.phone_id)
            if phone is not None:
                await self._delete(phone)
        self.on_change()
        return {"forgotten": True}
