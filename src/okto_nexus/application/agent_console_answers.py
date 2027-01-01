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
    answer_reminder,
    fit_answer,
    handoff_prompt,
    live_prompt,
    needs_answer,
    refusal,
    turn_prompt,
)
from ..domain.base import iso_plus
from ..domain.approvals import OPERATOR_AGENT_ID
from ..domain.message_files import notice_with_work, work_files
from ..domain.messages import is_no_reply, is_server_notice, parse_target
from ..domain.targets import is_direct_target
from ..errors import ErrorCode, OktoNexusError
from .agent_console import AgentConsoleService
from .console_errors import is_offline
from .ports import AgentConsoleRepository, Clock

MAX_PARALLEL = 4
# Turns become free by wake. The interval only covers a pause that ended.
_IDLE_SECONDS = 60.0
# A harness that just received a message needs a moment before the next one.
_RETRY_SECONDS = 1.0
# How often Nexus looks for the answers of the open terminals, and how long a harness
# rests before it gets a reminder. Another message can start it again in this time.
_ANSWER_LOOK_SECONDS = 3.0
_REST_SECONDS = 5.0
_LOG = logging.getLogger(__name__)


class AgentConsoleAnswers:
    """One owner in the Server process. An open terminal answers with its tools. When
    its harness ends without that, Nexus asks it once for the answer. Without a
    terminal, Nexus sends the answer. It is a final message: the agent
    that asked receives it, and what it says then goes to the person and not back
    to the other agent. A final message to a group never starts a harness. The
    hourly limit also stops two agents that keep writing to each other."""

    def __init__(self, *, factory, repository: AgentConsoleRepository, console: AgentConsoleService,
                 messages, handoffs, inbox, artifacts, agents, clock: Clock,
                 config) -> None:
        self._factory = factory
        self._repository = repository
        self._console = console
        self._messages = messages
        self._handoffs = handoffs
        self._inbox = inbox
        self._artifacts = artifacts
        self._agents = agents
        self._clock = clock
        self._config = config
        self._loop: asyncio.AbstractEventLoop | None = None
        self._changed = asyncio.Event()
        self._owner: asyncio.Task | None = None
        self._running: dict[int, tuple[ConsoleTurn, asyncio.Task]] = {}
        # The computer of each one that runs. One that is away takes no place from the others.
        self._places: dict[int, str | None] = {}
        # The messages in open terminals that still need an answer, and when they entered.
        self._asked: dict[int, tuple[ConsoleTurn, str]] = {}
        self._has_asked = asyncio.Event()
        self._reminder: asyncio.Task | None = None

    # -- called by the message service, inside and after its transaction --

    def callable(self, uow, *, sender_id: str, recipient_ids) -> frozenset[str]:
        """The recipients that Nexus starts for one task of this sender. The
        person can always do it. Raises when there is none, because the sender
        would wait for an answer that never comes."""
        found = set()
        for recipient_id in recipient_ids:
            profile = self._repository.profile(uow, recipient_id) if recipient_id != sender_id else None
            if profile is not None and (profile.accepts_calls or sender_id == OPERATOR_AGENT_ID):
                found.add(recipient_id)
        if not found:
            raise OktoNexusError(ErrorCode.CONFLICT,
                "Nexus cannot start a session of this agent for you. Send it again without stateless: it then waits in "
                "the inbox of the agent. The person can allow it in the settings of the agent.",
                {"stateless": True, "recipients": sorted(recipient_ids)})
        return frozenset(found)

    def call(self, uow, *, message, recipient_id, final=False, handoff_id=None) -> None:
        """Start a separate session for one message or one handoff."""
        self._repository.call(uow, agent_id=recipient_id, message_id=message.message_id, final=final,
                              handoff_id=handoff_id, now=self._clock.now_iso())
        uow.after_commit(self.wake)

    def enqueue(self, uow, *, message, recipient_id, final=False) -> bool:
        if message.from_agent_id == recipient_id or is_server_notice(message.message_id, message.body):
            return False
        if final and recipient_id not in self._console.live() and not is_direct_target(
                parse_target(message.target), recipient_id):
            return False
        return self._repository.enqueue_turn(uow, agent_id=recipient_id, message_id=message.message_id,
                                             final=final, now=self._clock.now_iso())

    def enqueue_again(self, uow, *, message, recipient_id, final) -> None:
        """The person sends an unconfirmed message again. It keeps the turn that it had."""
        if (self._repository.reopen_turn(uow, agent_id=recipient_id, message_id=message.message_id)
                or self.enqueue(uow, message=message, recipient_id=recipient_id, final=final)):
            uow.after_commit(self.wake)

    def enqueue_handoff(self, uow, *, message, recipient_id) -> None:
        """A handoff notice for this agent alone. Its work and its result go
        through the handoff, so no text returns to the other agent."""
        if message.from_agent_id != recipient_id and self._repository.enqueue_turn(
                uow, agent_id=recipient_id, message_id=message.message_id, final=True,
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
        self._reminder = asyncio.create_task(self._look_for_answers(), name="agent-console-reminders")

    async def shutdown(self) -> None:
        self._loop = None
        tasks = [task for task in (self._owner, self._reminder, *(task for _, task in self._running.values())) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        for turn in await asyncio.to_thread(self._interrupted):
            if await asyncio.to_thread(self._console.on_another_machine, turn.agent_id) is not None:
                await self._begin(turn, again=True)  # It may still run there, or its answer waits there.
            else:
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
                    # On Python 3.11, wait_for can lose the cancellation of shutdown().
                    async with asyncio.timeout(_RETRY_SECONDS if retry else _IDLE_SECONDS):
                        await self._changed.wait()
                    break
                except TimeoutError:
                    pass

    def _interrupted(self) -> list[ConsoleTurn]:
        with self._factory.unit_of_work(write=False) as uow:
            return self._repository.interrupted_turns(uow)

    async def _start_waiting(self) -> None:
        online = self._console.reachable()
        free = MAX_PARALLEL - sum(place is None or place in online for place in self._places.values())
        if free <= 0:
            return
        busy = frozenset(turn.agent_id for turn, _ in self._running.values() if not turn.stateless)
        for turn in await asyncio.to_thread(self._claim, busy, self._console.terminals(), free):
            await self._begin(turn)

    async def _begin(self, turn: ConsoleTurn, *, again: bool = False) -> None:
        self._places[turn.turn_id] = await asyncio.to_thread(self._console.on_another_machine, turn.agent_id)
        task = asyncio.create_task(self._answer(turn, again=again), name="agent-console-answer")
        self._running[turn.turn_id] = (turn, task)

    def _claim(self, busy, terminals, limit) -> list[ConsoleTurn]:
        now = self._clock.now_iso()
        with self._factory.unit_of_work() as uow:
            return self._repository.claim_turns(uow, busy=busy, terminals=terminals, limit=limit, now=now,
                since=iso_plus(now, -TURN_WINDOW_SECONDS), per_agent=MAX_TURNS_PER_WINDOW,
                online=self._console.reachable())

    # -- into an open terminal -------------------------------------------

    async def _deliver_waiting(self) -> bool:
        """``True`` while a message waits for a harness that cannot take it yet."""
        agents = self._console.live()
        if not agents:
            return False

        def read():
            with self._factory.unit_of_work(write=False) as uow:
                return self._repository.live_turns(uow, agents=agents, per_agent=MAX_TURNS_PER_WINDOW,
                                                   since=iso_plus(self._clock.now_iso(), -TURN_WINDOW_SECONDS),
                                                   online=self._console.reachable())

        return bool(await asyncio.gather(*(self._deliver(turn) for turn in await asyncio.to_thread(read))))

    async def _deliver(self, turn: ConsoleTurn) -> None:
        sender, entered = await asyncio.to_thread(self._name, turn.sender_id), self._clock.now_iso()
        files, missing = await asyncio.to_thread(self._files, turn)
        try:
            files = await self._console.place(turn.agent_id, turn.workspace_id, files)
            delivered = await self._console.deliver(turn, live_prompt(turn, sender=sender, files=files, missing=missing))
        except OktoNexusError as error:
            if not is_offline(error):
                raise
            return  # It stays unread, and enters when the computer returns.
        if delivered:
            await asyncio.to_thread(self._delivered, turn)
            if needs_answer(turn):
                self._asked[turn.turn_id] = (turn, entered)
                self._has_asked.set()

    def _delivered(self, turn: ConsoleTurn) -> None:
        with self._factory.unit_of_work() as uow:
            self._repository.delivered(uow, turn.turn_id, self._clock.now_iso())
        try:
            self._inbox.ack(agent_id=turn.agent_id, message_ids=[turn.message_id])
        except OktoNexusError as error:
            _LOG.warning("A delivered message stays unread: %s", error.message)

    async def _look_for_answers(self) -> None:
        while True:
            if not self._asked:
                self._has_asked.clear()
                await self._has_asked.wait()
            await asyncio.sleep(_ANSWER_LOOK_SECONDS)
            # One reminder for an agent at a time, because its answer can also cover the next message.
            first: dict[str, tuple[ConsoleTurn, str]] = {}
            for turn, entered in self._asked.values():
                first.setdefault(turn.agent_id, (turn, entered))
            await asyncio.gather(*(self._look_for_answer(*asked) for asked in first.values()))

    async def _look_for_answer(self, turn: ConsoleTurn, entered: str) -> None:
        """Ask once for the answer that a harness wrote only in its terminal."""
        try:
            if turn.agent_id in self._console.terminals():
                if await asyncio.to_thread(self._waits_for_answer, turn, entered):
                    ended = await self._console.at_rest(turn.agent_id)
                    if ended is None or self._clock.now_epoch() - ended < _REST_SECONDS:
                        return
                    sender = await asyncio.to_thread(self._name, turn.sender_id)
                    if not await self._console.deliver(turn, answer_reminder(turn, sender=sender), reminder=True):
                        return
        except OktoNexusError as error:
            if is_offline(error):
                return  # The harness may still work there.
        except Exception:
            _LOG.exception("Nexus could not look for the answer of an agent.")
        self._asked.pop(turn.turn_id, None)

    def _waits_for_answer(self, turn: ConsoleTurn, entered: str) -> bool:
        with self._factory.unit_of_work(write=False) as uow:
            return not self._repository.wrote_to(uow, agent_id=turn.agent_id, recipient_id=turn.sender_id,
                                                 message_id=turn.message_id, since=entered)

    # -- one answer ------------------------------------------------------

    async def _answer(self, turn: ConsoleTurn, *, again: bool = False) -> None:
        try:
            result = await self._result(turn, again)
            if result is None:
                return
            if "error" in result:
                raise OktoNexusError(*result["error"])
            await self._finish(turn, "answered", None if is_no_reply(result["answer"]) else result["answer"])
        except asyncio.CancelledError:
            if self._loop is None:
                raise  # The Server stops. The next start reports this turn.
            await self._finish(turn, "failed", "The answer was stopped by the operator.", stop=True)
        except OktoNexusError as error:
            reason = (error.details or {}).get("reason")
            await self._finish(turn, "failed", "I could not answer this message. " + error.message
                               + (f"\n\n{reason}" if reason else ""))
        except Exception:
            _LOG.exception("An agent could not answer a message.")
            await self._finish(turn, "failed", "I could not answer this message because of an internal error.")
        finally:
            self._running.pop(turn.turn_id, None)
            self._places.pop(turn.turn_id, None)
            self._changed.set()

    async def _result(self, turn: ConsoleTurn, again: bool) -> dict | None:
        """What the harness answered. ``None`` when this turn does not need an answer now."""
        sender, payload = await asyncio.to_thread(self._name, turn.sender_id), None
        if turn.handoff_id is not None:
            payload = await asyncio.to_thread(self._work_of_handoff, turn, again)
            if payload is None:  # The sender took it back, or the agent already has it.
                await asyncio.to_thread(self._set, turn, "skipped")
                return None
        while True:
            try:
                files, missing = await asyncio.to_thread(self._files, turn)
                files = await self._console.place(turn.agent_id, turn.workspace_id, files)
                prompt = (turn_prompt(turn, sender=sender, files=files, missing=missing) if turn.handoff_id is None
                          else handoff_prompt(payload[0], sender=sender, files=files, missing=missing))
                result = await self._console.answer_turn(turn, prompt, files=tuple(item.path for item in files), again=again)
                if result is None:
                    await asyncio.to_thread(self._set, turn, "waiting")
                return result
            except OktoNexusError as error:
                if not is_offline(error):
                    raise
                again = True
                self._changed.set()
                await self._console.returned(turn)

    def _name(self, agent_id: str) -> str:
        with self._factory.unit_of_work(write=False) as uow:
            agent = self._agents.get(uow, agent_id)
        name = (agent.metadata or {}).get("display_name") if agent is not None else None
        return f"{name} ({agent_id})" if name and name != agent_id else agent_id

    def _files(self, turn: ConsoleTurn):
        """The files of the message, and the files of the work that it brings."""
        wanted, handoff = list(turn.artifacts), turn.handoff_id or notice_with_work(turn.body)
        if handoff is not None:
            with self._factory.unit_of_work(write=False) as uow:
                wanted += work_files(self._repository.handoff_payload(uow, handoff))
        return self._artifacts.files_of_message(workspace_id=turn.workspace_id, artifact_ids=wanted,
                                                reader_id=turn.agent_id)

    def _set(self, turn: ConsoleTurn, state: str) -> None:
        with self._factory.unit_of_work() as uow:
            self._repository.set_turn(uow, turn.turn_id, state, self._clock.now_iso())

    def _work_of_handoff(self, turn: ConsoleTurn, again: bool) -> tuple[str | None] | None:
        """Its payload, after Nexus claimed it for the agent."""
        try:
            return (self._handoffs.claim_call(workspace_id=turn.workspace_id, handoff_id=turn.handoff_id,
                                              agent_id=turn.agent_id)["payload"],)
        except OktoNexusError as error:
            if again:  # An earlier process claimed it, and its session may still run.
                with self._factory.unit_of_work(write=False) as uow:
                    return (self._repository.handoff_payload(uow, turn.handoff_id),)
            _LOG.info("A handoff was not started: %s", error.message)
            return None

    def _finish_handoff(self, turn: ConsoleTurn, state: str, answer: str | None) -> None:
        """The result goes to the sender through the handoff itself."""
        text = fit_answer(answer or "", int(self._config.max_inline_bytes) - 1024)
        reason = refusal(text) if state == "answered" else text
        work = dict(workspace_id=turn.workspace_id, handoff_id=turn.handoff_id, agent_id=turn.agent_id)
        self._handoffs.finish_call(**work, **({"result": text or None} if reason is None else {"reason": reason}))

    async def _finish(self, turn: ConsoleTurn, state: str, answer: str | None, *, stop: bool = False) -> None:
        def finish():
            try:
                if turn.handoff_id is not None:
                    self._finish_handoff(turn, state, answer)
                elif answer is not None:
                    self._messages.create_message(
                        workspace_id=turn.workspace_id, from_agent_id=turn.agent_id,
                        subject=f"Re: {turn.subject}"[:200] if turn.subject else None,
                        body=fit_answer(answer, int(self._config.max_inline_bytes) - 1024),
                        target={"strategy": "direct",
                                "agent_id": OPERATOR_AGENT_ID if turn.final else turn.sender_id},
                        parent_message_id=turn.message_id, no_reply=True, _console_answer=True)
            except OktoNexusError as error:  # For example a rule that is newer than the message.
                _LOG.warning("The answer of an agent was not sent: %s", error.message)
            try:
                self._inbox.ack(agent_id=turn.agent_id, message_ids=[turn.message_id])
            except OktoNexusError as error:
                _LOG.warning("An answered message stays unread: %s", error.message)
            self._set(turn, state)

        await asyncio.to_thread(finish)
        await self._console.end_turn(turn, stop=stop)
