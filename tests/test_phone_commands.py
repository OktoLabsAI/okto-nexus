"""The number of a command: on the disk first, one run, and the answers of ``docs/phone-port.md``."""

from __future__ import annotations

import asyncio
import uuid

import pytest

from okto_nexus.adapters.outbound.sqlite.phones import SqlitePhoneRepository
from okto_nexus.application.phone_commands import Answer, Command, CommandRefused, PhoneCommands
from okto_nexus.errors import OktoNexusError

DAY = 24 * 3600


class World:
    def __init__(self, factory, clock):
        self.factory, self.clock, self.runs = factory, clock, 0
        self.again()

    def again(self):
        """Another process with the same data."""
        self.commands = PhoneCommands(factory=self.factory, repository=SqlitePhoneRepository(), clock=self.clock)

    def now(self):
        return str(int(self.clock.now_epoch() * 1000))

    def command(self, number, *, phone="p1", method="POST", target="/api/v1/x", at=None):
        return Command.read(phone, number, at or self.now(), method=method, target=target)

    async def work(self):
        self.runs += 1
        return Answer(200, b'{"ok":true}')

    async def send(self, command, work=None):
        """What the gate does with a JSON command."""
        if (answer := await self.commands.known(command)) is not None:
            return answer
        return await self.commands.run(command, work or self.work)

    def refused(self, command):
        with pytest.raises(CommandRefused) as refused:
            asyncio.run(self.send(command))
        return refused.value.status, refused.value.code

    def rows(self):
        with self.factory.unit_of_work(write=False) as uow:
            return [tuple(row) for row in uow.connection.execute("SELECT phone_id, command_id, status FROM phone_commands")]


@pytest.fixture
def nexus(migrated_factory, fake_clock):
    return World(migrated_factory, fake_clock)


@pytest.fixture
def number():
    return str(uuid.uuid4())


def test_the_same_number_gives_the_same_answer_and_runs_once(nexus, number):
    async def go():
        first = await nexus.send(nexus.command(number))
        nexus.clock.tick(3600)
        old = nexus.command(number.upper(), at="1")  # The number comes first, and the time second.
        return first, await nexus.send(old), await nexus.commands.state("p1", number)

    first, second, state = asyncio.run(go())
    assert (first.repeated, second.repeated, nexus.runs, state) == (False, True, 1, "done")
    assert (second.status, second.body) == (first.status, first.body) == (200, b'{"ok":true}')
    nexus.again()
    assert asyncio.run(nexus.send(nexus.command(number))).repeated and nexus.runs == 1


def test_another_method_path_or_query_is_another_command(nexus, number):
    asyncio.run(nexus.send(nexus.command(number, target="/api/v1/x?workspace=a")))
    for changes in ({"target": "/api/v1/x?workspace=b"}, {"target": "/api/v1/x"}, {"method": "PUT", "target": "/api/v1/x?workspace=a"}):
        assert nexus.refused(nexus.command(number, **changes)) == (409, "COMMAND_REUSED")
    assert nexus.runs == 1


def test_a_new_number_needs_a_fresh_time(nexus, number):
    now = int(nexus.now())
    for at in (now - 30_001, now + 30_001, 0):
        assert nexus.refused(nexus.command(number, at=str(at))) == (409, "COMMAND_EXPIRED")
    assert nexus.rows() == [] and nexus.runs == 0
    assert asyncio.run(nexus.send(nexus.command(number, at=str(now - 29_000)))).status == 200


RIGHT = "0d6f7c1e-7a57-4b0e-9d0c-5b0f3c1a2e4d"


@pytest.mark.parametrize("name, at", [
    (None, "1"), ("", "1"), ("1", "1"), ("0" * 36, "1"), (RIGHT + " ", "1"), ("{" + RIGHT + "}", "1"),
    (RIGHT, None), (RIGHT, ""), (RIGHT, "1.5"), (RIGHT, "-1"),
    (RIGHT, "1e3"), (RIGHT, "٣"), (RIGHT, "1" * 5000),
])
def test_a_number_and_a_time_have_one_form(name, at):
    with pytest.raises(CommandRefused) as refused:
        Command.read("p1", name, at, method="POST", target="/x")
    assert (refused.value.status, refused.value.code) == (400, "COMMAND_INVALID")


def test_a_number_that_still_runs(nexus, number):
    async def go():
        ready, go_on = asyncio.Event(), asyncio.Event()

        async def slow():
            ready.set()
            await go_on.wait()
            return await nexus.work()

        first = asyncio.create_task(nexus.send(nexus.command(number), slow))
        await ready.wait()
        assert nexus.rows() == [("p1", number, None)]  # On the disk before it starts.
        assert await nexus.commands.state("p1", number) == "running" and await nexus.commands.state("p2", number) == "unknown"
        for target, code in (("/api/v1/x", "COMMAND_RUNNING"), ("/api/v1/y", "COMMAND_REUSED")):
            with pytest.raises(CommandRefused) as refused:
                await nexus.send(nexus.command(number, target=target))
            assert refused.value.code == code
        assert (await nexus.send(nexus.command(number, phone="p2"))).repeated is False  # Another phone has its own numbers.
        go_on.set()
        return await first, await nexus.send(nexus.command(number))

    first, second = asyncio.run(go())
    assert first.status == second.status == 200 and second.repeated and nexus.runs == 2


def test_two_equal_ones_where_the_second_has_a_slow_body(nexus, number):
    """Both pass the first look. The first one finishes before the body of the second one is here."""
    async def go():
        first, second = nexus.command(number), nexus.command(number)
        assert await nexus.commands.known(first) is None and await nexus.commands.known(second) is None
        await nexus.commands.run(first, nexus.work)
        return await nexus.commands.run(second, nexus.work)

    assert asyncio.run(go()).repeated and nexus.runs == 1


def test_many_equal_ones_at_once_run_once(nexus, number):
    async def go():
        async def slow():
            await asyncio.sleep(0.05)
            return await nexus.work()

        return await asyncio.gather(*(nexus.send(nexus.command(number), slow) for _ in range(20)), return_exceptions=True)

    found = asyncio.run(go())
    answers = [item for item in found if isinstance(item, Answer)]
    # On a slow computer, some look after the end. They get the kept answer.
    assert nexus.runs == 1 and sum(not item.repeated for item in answers) == 1 and len({item.body for item in answers}) == 1
    assert {item.code for item in found if isinstance(item, CommandRefused)} <= {"COMMAND_RUNNING"}


def test_a_command_goes_on_when_the_phone_leaves(nexus, number):
    async def go():
        ready, go_on = asyncio.Event(), asyncio.Event()

        async def slow():
            ready.set()
            await go_on.wait()
            return await nexus.work()

        call = asyncio.create_task(nexus.send(nexus.command(number), slow))
        await ready.wait()
        call.cancel()
        await asyncio.gather(call, return_exceptions=True)
        go_on.set()
        while await nexus.commands.state("p1", number) == "running":
            await asyncio.sleep(0.01)
        return await nexus.send(nexus.command(number))

    assert asyncio.run(go()).repeated and nexus.runs == 1


def test_nexus_ends_while_a_command_runs(nexus, number):
    async def go():
        ready = asyncio.Event()

        async def for_ever():
            ready.set()
            await asyncio.Event().wait()

        call = asyncio.create_task(nexus.send(nexus.command(number), for_ever))
        await ready.wait()
        await nexus.commands.stop(0.05)
        [found] = await asyncio.gather(call, return_exceptions=True)
        assert isinstance(found, CommandRefused) and found.code == "COMMAND_INTERRUPTED"

    asyncio.run(go())
    nexus.again()
    assert asyncio.run(nexus.commands.state("p1", number)) == "interrupted"
    assert nexus.refused(nexus.command(number)) == (409, "COMMAND_INTERRUPTED") and nexus.runs == 0


def test_a_command_without_effect_gives_its_number_back(nexus, number):
    async def nothing():
        return None

    assert asyncio.run(nexus.send(nexus.command(number), nothing)) is None
    assert nexus.rows() == [] and asyncio.run(nexus.commands.state("p1", number)) == "unknown"
    assert asyncio.run(nexus.send(nexus.command(number))).repeated is False


def test_numbers_stay_for_24_hours(nexus, number):
    asyncio.run(nexus.send(nexus.command(number)))
    nexus.clock.tick(DAY - 1)
    assert asyncio.run(nexus.commands.state("p1", number)) == "done"
    nexus.clock.tick(2)
    assert asyncio.run(nexus.commands.state("p1", number)) == "unknown"
    assert asyncio.run(nexus.send(nexus.command(number))).repeated is False  # Its old row is no conflict.
    nexus.clock.tick(DAY + 1)
    other = str(uuid.uuid4())
    asyncio.run(nexus.send(nexus.command(other)))
    assert nexus.rows() == [("p1", other, 200)]


def test_a_database_that_fails(nexus, number, monkeypatch):
    real, fails = nexus.commands._work, []

    async def work(change, *, write=True):
        if write and fails:
            raise OktoNexusError("DB_ERROR", "locked", {})
        return await real(change, write=write)

    monkeypatch.setattr(nexus.commands, "_work", work)
    fails.append(True)
    with pytest.raises(OktoNexusError):  # Before it ran: the phone may repeat it.
        asyncio.run(nexus.send(nexus.command(number)))
    fails.clear()
    assert nexus.runs == 0 and asyncio.run(nexus.commands.state("p1", number)) == "unknown"

    async def then_full():
        fails.append(True)
        return await nexus.work()

    assert asyncio.run(nexus.send(nexus.command(number), then_full)).status == 200  # After it ran: the phone gets the answer.
    fails.clear()
    assert asyncio.run(nexus.commands.state("p1", number)) == "interrupted"
