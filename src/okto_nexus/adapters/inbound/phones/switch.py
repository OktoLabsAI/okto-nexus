"""The mobile app, on or off. Off is the default, and then nothing here does anything: no port, no connection, no
question to DNS, no key and no task. The parts are imported and built when a person switches it on for the first time.

There is one way from outside: an own server by variable or flag, else the servers of the sign-in, else none.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import socket
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ....config import MOBILE_SIGN_IN_ADDRESS
from ....domain.phones import clean_name
from ....errors import ErrorCode, OktoNexusError

_LOOK_SECONDS = 30.0
_STOP_SECONDS = 8
_LOG = logging.getLogger(__name__)


class PhoneSwitch:
    """The only owner of the port and of the connection to the server. ``app`` answers the calls of the phones."""

    def __init__(self, app, *, config, factory, clock, version: str) -> None:
        self._app = app
        self._config = config
        self._factory = factory
        self._clock = clock
        self._version = version
        self.service = self.commands = self.port = self.relay = self.account = None
        #: Of an own server.
        self._key = None
        #: What the phones learned at their last entry.
        self._known: tuple[str, list[str]] | None = None
        self._problem: str | None = None
        self._lock = asyncio.Lock()
        self._changed = asyncio.Event()
        self._watcher: asyncio.Task | None = None
        self._stopped = False

    @property
    def enabled(self) -> bool:
        return self._config.mobile_app_enabled and not self._stopped

    # -- on and off ----------------------------------------------------------

    async def apply(self) -> None:
        """The settings changed, or Nexus starts. It never raises: ``describe`` has the problem."""
        if not self.enabled and self._watcher is None:
            return
        # A request that is cancelled must not leave a half state.
        self._applying = asyncio.create_task(self._apply(), name="phones-apply")
        await asyncio.shield(self._applying)

    async def _apply(self) -> None:
        async with self._lock:
            if self.enabled:
                if self._watcher is None:
                    self._watcher = asyncio.create_task(self._watch(), name="phones-watch")
                await self._look()
            else:
                await self._close()

    async def _close(self) -> None:
        watcher, self._watcher, self._problem = self._watcher, None, None
        if watcher is not None:
            watcher.cancel()
        if self.service is None:
            return
        self.service.forget_connections()
        if self.account is not None:
            self.account.cancel()
            self.account.need(False)
        self.relay.use(None)
        await self.port.close()
        await self.relay.stop()
        await self.service.close()

    async def _watch(self) -> None:
        while True:
            seconds = min(_LOOK_SECONDS, self.service.next_end() + 0.05) if self.service is not None else _LOOK_SECONDS
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(seconds):
                    await self._changed.wait()
            self._changed.clear()
            async with self._lock:
                if self._watcher is asyncio.current_task():
                    await self._look()

    async def _look(self) -> None:
        """Open and close what somebody needs now."""
        try:
            if self.service is None:
                await self._build()
            if not self.service.loaded:
                await self.service.load()
            await self.service.tidy()
            wanted = self.service.wanted()
            await (self.port.open() if wanted else self.port.close())
            await self._load_key()
            self._tell_phones()
            if self.account is not None:
                self.account.need(wanted)
            self.relay.use(self._way() if wanted else None)
            self.relay.passes_changed()
            self._problem = None
        except Exception as error:  # Nexus runs, and the next look tries again.
            problem = error.message if isinstance(error, OktoNexusError) else str(error)
            if problem != self._problem:
                _LOG.warning("The mobile app cannot start now.", exc_info=error)
            self._problem = f"Nexus could not start the part for phones: {problem}"

    async def _load_key(self) -> None:
        if self._config.mobile_server_address and self._key is None:
            from ...outbound.phone_relay import own_key
            self._key = await asyncio.to_thread(own_key, Path(self._config.home_dir))

    def _tell_phones(self) -> None:
        """After a sign-in or a sign-out, each phone enters again. Else it could know the old servers for up to a day."""
        known, self._known = self._known, self._server()
        if known != self._known:
            self.service.end_sessions()

    def _account_changed(self) -> None:
        """At once. A phone that still uses an old session would look like one that entered after the sign-in."""
        self._tell_phones()
        if self._known is None:
            self.relay.use(None)
        self._changed.set()

    async def _build(self) -> None:
        from ....application.phone_commands import PhoneCommands
        from ....application.phones import PhoneService
        from ...outbound.phone_relay import PhoneRelay
        from ...outbound.sqlite.phones import SqlitePhoneRepository
        from ..machines.certificate import server_certificate
        from .gate import PhoneGate
        from .keys import clean_key, proof_is_right
        from .port import PhonePort

        config, home = self._config, Path(self._config.home_dir)
        context, fingerprint = await asyncio.to_thread(server_certificate, home)
        repository = SqlitePhoneRepository()
        service = PhoneService(
            factory=self._factory, repository=repository, clock=self._clock, fingerprint=fingerprint, version=self._version,
            name=clean_name(socket.gethostname().removesuffix(".local"), "Okto Nexus"), clean_key=clean_key, proof_is_right=proof_is_right,
            addresses=lambda: [self.port.address()], server=self._server)
        self.commands = PhoneCommands(factory=self._factory, repository=repository, clock=self._clock)
        self.port = PhonePort(PhoneGate(self._app, service, self.commands, stopping=self._stopping), context,
                              host=config.mobile_host, port=config.mobile_port)
        self.relay = PhoneRelay(authority=config.mobile_server_ca, version=self._version, passes=service.passes, join=self.port.join)
        service.on_change, service.on_end = self._changed.set, self.port.end
        if config.mobile_sign_in_address and not config.mobile_server_address:
            from ....application.phone_account import PhoneAccount
            from ...outbound.phone_sign_in import PhoneSignInService

            account = PhoneAccount(
                PhoneSignInService(home, service=config.mobile_sign_in_address, authority=config.mobile_server_ca,
                                   local=config.mobile_sign_in_address != MOBILE_SIGN_IN_ADDRESS, now=self._clock.now_epoch),
                clock=self._clock, on_change=self._account_changed, last_seen=service.last_seen)
            await account.load()
            self.account, self.relay.on_ticket = account, account.refused
        self.service = service

    def _server(self) -> tuple[str, list[str]] | None:
        """What the phones have to know."""
        if self._key is not None:
            return self._key.computer, [self._config.mobile_server_address]
        account = self.account and self.account.account
        return (account.key.computer, list(account.relays)) if account else None

    def _way(self):
        from ...outbound.phone_relay import Way

        if self._key is not None:
            return Way(self._key, self._config.mobile_server_ticket, (self._config.mobile_server_address,))
        if self.account is None or not self.account.ready():
            return None
        account = self.account.account
        return Way(account.key, account.ticket, account.relays)

    def _stopping(self) -> bool:
        return self._stopped or getattr(getattr(self._app.state, "server", None), "should_exit", False)

    async def shutdown(self) -> None:
        """Nexus stops. Commands have some seconds, and what still runs then is "interrupted" at the next start."""
        self._stopped = True
        if self.service is None:
            return
        try:
            async with asyncio.timeout(_STOP_SECONDS):
                async with self._lock:
                    self.relay.use(None)
                    await self.commands.stop()
                    await self._close()
        except Exception as error:  # Also the port of the other computers must close after this.
            _LOG.warning("The part for phones did not stop well.", exc_info=error)

    async def forget_all(self) -> None:
        """The database was cleared."""
        if self.service is not None:
            await self.service.forget_all()

    # -- the page ------------------------------------------------------------

    def _on(self) -> Any:
        if not self.enabled:
            raise OktoNexusError(ErrorCode.CONFLICT, "The mobile app is off.", {})
        if self.service is None or not self.service.loaded:
            raise OktoNexusError(ErrorCode.CONFLICT, self._problem or "The mobile app starts now. Try again.", {})
        return self.service

    def describe(self) -> dict[str, Any]:
        config = self._config
        way = "own" if config.mobile_server_address else "sign_in" if config.mobile_sign_in_address else "none"
        ready = self.enabled and self.service is not None and self.service.loaded
        about = self.service.describe() if ready else {"phones": [], "pending": None, "expects_seconds": 0}
        online = self.port.online() if ready else set()
        account = self.account and self.account.account
        # A sign-in ends all sessions. So a phone that was seen after it, or has a session, has entered again and knows the servers.
        # Somebody can set the clock back after the sign-in, and then only the session says it.
        here = self.service.with_session() if ready else set()
        entered = {phone["id"] for phone in about["phones"]
                   if account and (phone["id"] in here or (phone["last_seen_at"] or "") > account.signed_in_at)}
        return {
            "enabled": self.enabled, **about, "way": way,
            "phones": [{**phone, "online": phone["id"] in online, "open_at_home": bool(entered) and phone["id"] not in entered}
                       for phone in about["phones"]],
            "port": config.mobile_port, "problem": (self._problem or (self.port.problem if ready else None)) if self.enabled else None,
            "server": self.relay.describe(config.mobile_server_address, self._key and self._key.computer) if ready and way == "own" else None,
            "sign_in": self._about_sign_in(len(about["phones"]), len(entered)) if ready and way != "own" else None,
        }

    def _about_sign_in(self, phones: int, entered: int) -> dict[str, Any]:
        if self.account is not None:
            return self.account.describe(phones=phones, entered=entered, relay=self.relay.state, wrong_clock=self.relay.wrong_clock)
        from ....application.phone_account import LOCAL_ONLY

        return {"state": "none", "email": None, "connection": None, "text": LOCAL_ONLY, "works": False, "problem": False, "button": None, "failed": None}

    async def invite(self) -> str:
        async with self._lock:
            service = self._on()
            service.check_free_place()
            await self.port.open()  # Else the person would see a code that no phone can use.
            if self.port.problem:
                raise OktoNexusError(ErrorCode.CONFLICT, self.port.problem, {})
            return service.invite()

    async def allow(self, pending_id: str) -> str:
        return await self._on().allow(pending_id)

    def refuse(self, pending_id: str) -> None:
        self._on().refuse(pending_id)

    async def rename(self, phone_id: str, name: str) -> None:
        await self._on().rename(phone_id, name)

    async def remove(self, phone_id: str) -> None:
        await self._on().remove(phone_id)

    def retry(self) -> None:
        self._on()
        if self.account is not None:
            self.account.try_again()
        self.relay.retry()

    # -- the sign-in -----------------------------------------------------------

    def _to_sign_in(self) -> Any:
        self._on()
        if self.account is None:
            raise OktoNexusError(ErrorCode.CONFLICT, "This Nexus has no address of a sign-in service.", {})
        return self.account

    async def sign_in(self, back: str) -> str | None:
        return await self._to_sign_in().begin(back)

    async def signed_in(self, given: Mapping[str, str]) -> None:
        """The browser came back. The page has the result, whatever it is."""
        if self.enabled and self.account is not None:
            # The browser can leave before the end, and a sign-in must not stay half done.
            await self._to_the_end(self.account.finish(given))

    async def sign_out(self) -> None:
        await self._to_the_end(self._to_sign_in().sign_out())

    async def _to_the_end(self, work) -> None:
        async def do() -> None:
            running = asyncio.ensure_future(work)
            await asyncio.sleep(0)  # A sign-out is done now, and only then asks the service.
            await self.apply()
            try:
                await running
            finally:
                await self.apply()

        self._working = asyncio.create_task(do(), name="phones-sign-in")
        await asyncio.shield(self._working)
