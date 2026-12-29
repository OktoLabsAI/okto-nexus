"""Give each message to its persistent agent at once.

An open terminal receives it inside the conversation. Without a terminal the
harness runs, answers and ends. The sender receives the answer in the same way."""

from __future__ import annotations

import asyncio
import logging

from ..domain.agent_console import (
    MAX_TURNS_PER_WINDOW,
    TURN_WINDOW_SECONDS,
    ConsoleTurn,
    fit_answer,
    live_prompt,
    turn_answer,
    turn_prompt,
)
from ..domain.base import iso_plus
from ..domain.approvals import OPERATOR_AGENT_ID
from ..domain.messages import is_no_reply, is_server_notice, parse_target
from ..domain.targets import is_direct_target
from ..errors import OktoNexusError
from .agent_console import AgentConsoleService
from .ports import AgentConsoleRepository, Clock, HarnessTurns

MAX_PARALLEL = 4
# Turns become free by wake. The interval only covers a pause that ended.
_IDLE_SECONDS = 60.0
# A harness that just received a message needs a moment before the next one.
_RETRY_SECONDS = 1.0
_LOG = logging.getLogger(__name__)


class AgentConsoleAnswers:
    """One owner in the Server process. An answer is a final message: the agent
    that asked receives it, and what it says then goes to the person and not back
    to the other agent. A final message to a group never starts a harness. The
    hourly limit also stops two agents that keep writing to each other."""

    def __init__(self, *, factory, repository: AgentConsoleRepository, console: AgentConsoleService,
                 turns: HarnessTurns, messages, inbox, agents, clock: Clock, config) -> None:
        self._factory = factory
        self._repository = repository
        self._console = console
        self._turns = turns
        self._messages = messages
        self._inbox = inbox
        self._agents = agents
        self._clock = clock
        self._config = config
        self._loop: asyncio.AbstractEventLoop | None = None
        self._changed = asyncio.Event()
        self._owner: asyncio.Task | None = None
        self._running: dict[str, asyncio.Task] = {}

    # -- called by the message service, inside and after its transaction --

    def enqueue(self, uow, *, message, recipient_id, stateless, final=False) -> bool:
        if message.from_agent_id == recipient_id or is_server_notice(message.message_id, message.body):
            return False
        if final and recipient_id not in self._console.live() and not is_direct_target(
                parse_target(message.target), recipient_id):
            return False
        return self._repository.enqueue_turn(uow, agent_id=recipient_id, message_id=message.message_id,
                                             stateless=stateless, final=final, now=self._clock.now_iso())

    def enqueue_handoff(self, uow, *, message, recipient_id) -> None:
        """A handoff notice for this agent alone. Its work and its result go
        through the handoff, so no text returns to the other agent."""
        if message.from_agent_id != recipient_id and self._repository.enqueue_turn(
                uow, agent_id=recipient_id, message_id=message.message_id, stateless=False, final=True,
                now=self._clock.now_iso(), tools=True):
            uow.after_commit(self.wake)

    def wake(self) -> None:
        """Safe from any thread."""
        loop = self._loop
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._changed.set)

    # -- lifetime --------------------------------------------------------

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._console.on_free(self.wake)
        self._owner = asyncio.create_task(self._run(), name="agent-console-answers")

    async def shutdown(self) -> None:
        self._loop = None
        tasks = [task for task in (self._owner, *self._running.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        for turn in await asyncio.to_thread(self._interrupted):
            await self._finish(turn, "failed", "Nexus stopped before I finished this message. "
                               "Send it again if you still need an answer.")
        while True:
            self._changed.clear()
            try:
                await self._start_waiting()
            except Exception:
                _LOG.exception("Waiting messages could not be started.")
            retry = True
            while retry:
                try:
                    retry = await self._deliver_waiting()
                except Exception:
                    retry = False
                    _LOG.exception("A message could not enter an open terminal.")
                try:
                    await asyncio.wait_for(self._changed.wait(), _RETRY_SECONDS if retry else _IDLE_SECONDS)
                    break
                except TimeoutError:
                    pass

    def _interrupted(self) -> list[ConsoleTurn]:
        with self._factory.unit_of_work(write=False) as uow:
            return self._repository.interrupted_turns(uow)

    async def _start_waiting(self) -> None:
        free = MAX_PARALLEL - len(self._running)
        if free <= 0:
            return
        _, terminals = self._console.busy()
        for turn in await asyncio.to_thread(self._claim, frozenset(self._running), terminals, free):
            task = asyncio.create_task(self._answer(turn), name="agent-console-answer")
            self._running[turn.agent_id] = task

    def _claim(self, busy, terminals, limit) -> list[ConsoleTurn]:
        now = self._clock.now_iso()
        with self._factory.unit_of_work() as uow:
            return self._repository.claim_turns(uow, busy=busy, terminals=terminals, limit=limit, now=now,
                since=iso_plus(now, -TURN_WINDOW_SECONDS), per_agent=MAX_TURNS_PER_WINDOW)

    # -- into an open terminal -------------------------------------------

    async def _deliver_waiting(self) -> bool:
        """``True`` while a message waits for a harness that cannot take it yet."""
        agents = self._console.live()
        if not agents:
            return False

        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return self._repository.live_turns(uow, agents=agents, per_agent=MAX_TURNS_PER_WINDOW,
                                                   since=iso_plus(self._clock.now_iso(), -TURN_WINDOW_SECONDS))

        return bool(await asyncio.gather(*(self._deliver(turn) for turn in await asyncio.to_thread(read))))

    async def _deliver(self, turn: ConsoleTurn) -> None:
        sender = await asyncio.to_thread(self._name, turn.sender_id)
        if await self._console.deliver(turn.agent_id, live_prompt(turn, sender=sender)):
            await asyncio.to_thread(self._delivered, turn)

    def _delivered(self, turn: ConsoleTurn) -> None:
        with self._factory.unit_of_work() as uow:
            self._repository.delivered(uow, turn.turn_id, self._clock.now_iso())
        try:
            self._inbox.ack(agent_id=turn.agent_id, message_ids=[turn.message_id])
        except OktoNexusError as error:
            _LOG.warning("A delivered message stays unread: %s", error.message)

    # -- one answer ------------------------------------------------------

    async def _answer(self, turn: ConsoleTurn) -> None:
        launch = None
        try:
            launch = await self._console.begin_turn(turn, asyncio.current_task())
            if launch is None:
                await asyncio.to_thread(self._set, turn, "waiting")
                return
            prompt = turn_prompt(turn, sender=await asyncio.to_thread(self._name, turn.sender_id))
            output, code = await self._turns.run(command=launch.command, directory=launch.directory, prompt=prompt,
                                                 environment=launch.environment)
            text = turn_answer(launch.harness, output, code)
            await self._console.confirm(launch.harness)
            await self._finish(turn, "answered", None if is_no_reply(text) else text)
        except asyncio.CancelledError:
            if self._loop is None:
                raise  # The Server stops. The next start reports this turn.
            await self._finish(turn, "failed", "The answer was stopped by the operator.")
        except OktoNexusError as error:
            reason = (error.details or {}).get("reason")
            await self._finish(turn, "failed", "I could not answer this message. " + error.message
                               + (f"\n\n{reason}" if reason else ""))
        except Exception:
            _LOG.exception("An agent could not answer a message.")
            await self._finish(turn, "failed", "I could not answer this message because of an internal error.")
        finally:
            self._console.end_turn(turn, launch)
            self._running.pop(turn.agent_id, None)
            self._changed.set()

    def _name(self, agent_id: str) -> str:
        with self._factory.unit_of_work(write=False) as uow:
            agent = self._agents.get(uow, agent_id)
        name = (agent.metadata or {}).get("display_name") if agent is not None else None
        return f"{name} ({agent_id})" if name and name != agent_id else agent_id

    def _set(self, turn: ConsoleTurn, state: str) -> None:
        with self._factory.unit_of_work() as uow:
            self._repository.set_turn(uow, turn.turn_id, state, self._clock.now_iso())

    async def _finish(self, turn: ConsoleTurn, state: str, answer: str | None) -> None:
        def finish():
            try:
                if answer is not None:
                    self._messages.create_message(
                        workspace_id=turn.workspace_id, from_agent_id=turn.agent_id,
                        subject=f"Re: {turn.subject}"[:200] if turn.subject else None,
                        body=fit_answer(answer, int(self._config.max_inline_bytes) - 1024),
                        target={"strategy": "direct",
                                "agent_id": OPERATOR_AGENT_ID if turn.final else turn.sender_id},
                        parent_message_id=turn.message_id, no_reply=True, _console_answer=True)
                self._inbox.ack(agent_id=turn.agent_id, message_ids=[turn.message_id])
            except OktoNexusError as error:
                _LOG.warning("The answer of an agent was not sent: %s", error.message)
            self._set(turn, state)

        await asyncio.to_thread(finish)
