"""A command of a phone has a number, and runs at most once.

The number is on the disk before the command starts, so a restart of Nexus changes nothing.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from ..domain.phones import is_fresh
from ..errors import OktoNexusError
from .ports import Clock, PhoneRepository

KEEP_SECONDS = 24 * 3600.0
_NUMBER = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_MILLISECONDS = re.compile(r"[0-9]{1,16}", re.ASCII)
_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    repeated: bool = False


class CommandRefused(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _invalid() -> CommandRefused:
    return CommandRefused(400, "COMMAND_INVALID", "This command has no valid number or time.")


def _running() -> CommandRefused:
    return CommandRefused(409, "COMMAND_RUNNING", "This command still runs.")


def _interrupted() -> CommandRefused:
    return CommandRefused(409, "COMMAND_INTERRUPTED",
                          "Nexus ended while this command ran. Look if it had an effect before you repeat it.")


def command_number(text: object) -> str:
    number = text.lower() if isinstance(text, str) else ""
    if not _NUMBER.fullmatch(number):
        raise _invalid()
    return number


@dataclass(frozen=True)
class Command:
    phone_id: str
    number: str
    method: str
    #: Path and query. Nexus does not compare the body.
    target: str
    time: int

    @classmethod
    def read(cls, phone_id: str, number: str | None, time: str | None, *, method: str, target: str) -> Command:
        if not isinstance(time, str) or not _MILLISECONDS.fullmatch(time):
            raise _invalid()
        return cls(phone_id, command_number(number), method, target, int(time))


class PhoneCommands:
    def __init__(self, *, factory, repository: PhoneRepository, clock: Clock) -> None:
        self._factory = factory
        self._repository = repository
        self._clock = clock
        self._running: dict[tuple[str, str], Command] = {}
        self._tasks: set[asyncio.Task] = set()

    async def _work(self, change: Callable[[Any], Any], *, write: bool = True) -> Any:
        def work() -> Any:
            with self._factory.unit_of_work(write=write) as uow:
                return change(uow)

        return await asyncio.to_thread(work)

    def _read(self, uow, phone_id: str, number: str):
        return self._repository.command(uow, phone_id, number, after=self._clock.now_epoch() - KEEP_SECONDS)

    async def _row(self, phone_id: str, number: str):
        def read(uow):
            return self._read(uow, phone_id, number)

        row = await self._work(read, write=False)
        if row is not None and row[2] is None and (phone_id, number) not in self._running:
            row = await self._work(read, write=False)  # It can have finished during the first look.
        return row

    @staticmethod
    def _same(command: Command, method: str, target: str) -> None:
        if (command.method, command.target) != (method, target):
            raise CommandRefused(409, "COMMAND_REUSED", "This number belongs to another command.")

    def _known(self, command: Command, row) -> Answer:
        method, target, status, answer = row
        self._same(command, method, target)
        if status is None:
            raise _interrupted()
        return Answer(status, bytes(answer or b""), repeated=True)

    def _not_running(self, command: Command) -> None:
        running = self._running.get((command.phone_id, command.number))
        if running is not None:
            self._same(command, running.method, running.target)
            raise _running()

    async def known(self, command: Command) -> Answer | None:
        """The number first, and the time only for a new one."""
        self._not_running(command)
        row = await self._row(command.phone_id, command.number)
        self._not_running(command)
        if row is not None:
            return self._known(command, row)
        self.check_time(command)
        return None

    def check_time(self, command: Command) -> None:
        if not is_fresh(command.time, now=self._clock.now_epoch()):
            raise CommandRefused(409, "COMMAND_EXPIRED", "This command arrived too late, so Nexus did not run it.")

    async def run(self, command: Command, work: Callable[[], Awaitable[Answer | None]]) -> Answer | None:
        """``work`` returns None when it had no effect and the number is free again. It goes on when the phone leaves."""
        self._not_running(command)
        self._running[command.phone_id, command.number] = command
        task = asyncio.create_task(self._run(command, work), name="phone-command")
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.cancelled():  # By ``stop``. The phone hears the same as after the restart.
                raise _interrupted() from None
            raise

    async def _run(self, command: Command, work: Callable[[], Awaitable[Answer | None]]) -> Answer | None:
        try:
            now = self._clock.now_epoch()

            def begin(uow):
                new = self._repository.begin_command(uow, command.phone_id, command.number, method=command.method,
                                                     target=command.target, now=now, after=now - KEEP_SECONDS)
                return None if new else self._read(uow, command.phone_id, command.number)

            # Another one with this number can have finished while the body of this one arrived.
            if (row := await self._work(begin)) is not None:
                return self._known(command, row)
            answer = await work()
            try:
                await self._work(
                    lambda uow: self._repository.undo_command(uow, command.phone_id, command.number) if answer is None else
                    self._repository.finish_command(uow, command.phone_id, command.number, status=answer.status, answer=answer.body))
            except OktoNexusError as error:  # The phone still gets the answer. Later, its number says "interrupted".
                _LOG.warning("Nexus could not keep the answer of a command of a phone: %s", error.message)
            return answer
        finally:
            del self._running[command.phone_id, command.number]

    async def state(self, phone_id: str, number: str) -> str:
        row = await self._row(phone_id, number)
        if (phone_id, number) in self._running:
            return "running"
        return "unknown" if row is None else "interrupted" if row[2] is None else "done"

    async def stop(self, seconds: float = 3) -> None:
        """What still runs after this time is "interrupted" when Nexus starts again."""
        if self._tasks:
            await asyncio.wait(self._tasks, timeout=seconds)
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
