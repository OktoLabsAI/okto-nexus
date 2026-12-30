"""The Administrator works for the person in its own chat.

Each request runs in a new session of the harness, which has only the
administration tools. The chat and the changes come with the request, so the
person can change the harness or restart Nexus without losing the conversation.

A change that deletes something or gives more freedom waits for the person.
Nexus then does exactly what it showed, and the model has no part in it.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from nexus_connector_core.console.harness import (
    HARNESS_LABELS,
    ONLY_NEXUS,
    Launch,
    validate_harness,
    validate_model,
)

from ..domain.administrator import (
    ADMINISTRATOR_ID,
    MAX_ACTIONS,
    SYSTEM,
    Administrator,
    AdministratorAction,
    conversation_text,
    validate_request,
)
from ..errors import ErrorCode, OktoNexusError
from .agent_console_keys import AdministratorKeys
from .console_errors import console_errors
from .ports import Administration, AdministratorRepository, Clock

logger = logging.getLogger("okto_nexus.administrator")
_SHOWN = 200
_REMEMBERED = 60
_MAX_RESULT = 20_000
_WAITING = {"state": "waiting_for_person", "message": "The change has not happened. Nexus shows it to the person with the "
            "buttons Allow and Refuse. Do not call it again. Finish the rest and end your answer."}


def _conflict(message: str) -> OktoNexusError:
    return OktoNexusError(ErrorCode.CONFLICT, message, {})


class AdministratorService:
    def __init__(self, *, factory, repository: AdministratorRepository, machine, keys: AdministratorKeys,
                 administration: Administration, folder: str, clock: Clock) -> None:
        self._factory = factory
        self._repository = repository
        self._machine = machine
        self._keys = keys
        self._administration = administration
        self._folder = folder
        self._clock = clock
        self._task: asyncio.Task | None = None
        #: The message that the present turn answers.
        self._turn: int | None = None
        # Two changes at the same time could each undo a part of the other.
        self._one_change = asyncio.Lock()
        self._changes: set[asyncio.Task] = set()

    async def _write(self, work: Callable) -> Any:
        def run():
            with self._factory.unit_of_work() as uow:
                return work(uow)

        return await asyncio.to_thread(run)

    async def start(self) -> None:
        await self._write(lambda uow: self._repository.interrupted(
            uow, message="Nexus stopped before the answer was complete.",
            action="Nexus stopped during this change. Look at the present state before you ask for it again.",
            now=self._clock.now_iso()))

    async def shutdown(self) -> None:
        await self.stop()
        await asyncio.gather(*self._changes, return_exceptions=True)
        await self.stop()  # A decision that just ended began a new turn.

    # -- what the person sees and chooses ------------------------------------

    def describe(self) -> dict[str, Any]:
        with self._factory.unit_of_work(write=False) as uow:
            chosen = self._repository.get(uow)
            if chosen is None:
                return {"administrator": None, "working": False, "messages": []}
            messages = self._repository.messages(uow, chosen.conversation, limit=_SHOWN)
            actions = self._repository.actions(uow, chosen.conversation)
        by_message: dict[int, list] = {}
        for action in actions:
            by_message.setdefault(action.message_id, []).append(self._shown(action))
        return {
            "administrator": {"harness": chosen.harness, "harness_label": HARNESS_LABELS.get(chosen.harness, chosen.harness),
                              "model": chosen.model},
            "working": any(message.state == "working" for message in messages),
            "messages": [{"id": message.message_id, "author": message.author, "state": message.state, "text": message.body,
                          "created_at": message.created_at, "actions": by_message.get(message.message_id, [])}
                         for message in messages]}

    @staticmethod
    def _shown(action: AdministratorAction) -> dict[str, Any]:
        return {"id": action.action_id, "title": action.plan.title, "state": action.state, "reason": action.plan.reason,
                "details": [{"name": name, "value": value} for name, value in action.plan.details],
                # The result of a change that worked is for the model.
                "problem": action.result if action.state == "failed" else None}

    async def choose(self, *, harness, model=None) -> None:
        with console_errors():
            harness = validate_harness(harness)
            chosen = Administrator(harness, validate_model(model))
        if harness not in ONLY_NEXUS:
            raise OktoNexusError(ErrorCode.VALIDATION_ERROR, f"{HARNESS_LABELS[harness]} cannot work with the Nexus tools "
                                 "alone, so it cannot be the Administrator.", {"supported": sorted(ONLY_NEXUS)})

        def save(uow):
            before = self._repository.get(uow)
            self._repository.save(uow, chosen if before is None else replace(chosen, conversation=before.conversation),
                                  now=self._clock.now_iso())

        await self._write(save)

    async def new_conversation(self) -> None:
        """The earlier chat stays as a record. What still waited there can no longer happen."""
        def change(uow):
            chosen = self._ready(uow)
            now = self._clock.now_iso()
            for action in self._repository.actions(uow, chosen.conversation):
                self._repository.move_action(uow, action.action_id, before="waiting", state="refused", now=now)
            self._repository.save(uow, replace(chosen, conversation=chosen.conversation + 1), now=now)

        await self._write(change)

    def _ready(self, uow) -> Administrator:
        chosen = self._repository.get(uow)
        if chosen is None:
            raise _conflict("Choose the harness of the Administrator first.")
        if self._repository.working(uow) is not None:
            raise _conflict("The Administrator still works on your last request. Wait for it, or stop it.")
        return chosen

    # -- one request ---------------------------------------------------------

    async def send(self, text) -> None:
        await self._begin(validate_request(text))

    async def _begin(self, request: str | None) -> None:
        if self._keys.address is None:
            raise _conflict("The Administrator needs the Nexus server. Start it with okto-nexus serve.")

        def begin(uow):
            chosen, now = self._ready(uow), self._clock.now_iso()
            earlier = self._repository.messages(uow, chosen.conversation, limit=_REMEMBERED)
            prompt = conversation_text(earlier, self._repository.actions(uow, chosen.conversation), request)
            if request is not None:
                self._repository.add_message(uow, conversation=chosen.conversation, author="person", state="done",
                                             body=request, now=now)
            return chosen, prompt, self._repository.add_message(uow, conversation=chosen.conversation,
                                                                author="administrator", state="working", body="", now=now)

        chosen, prompt, message_id = await self._write(begin)
        self._turn = message_id
        self._task = asyncio.create_task(self._work(chosen, prompt, message_id), name="administrator")

    async def _work(self, chosen: Administrator, prompt: str, message_id: int) -> None:
        state, body = "failed", "The harness did not complete the answer."
        try:
            with console_errors():
                launch = Launch(agent_id=ADMINISTRATOR_ID, harness=chosen.harness, folder=self._folder, session=None, turn=True,
                                tools=True, model=chosen.model, system=SYSTEM, only_nexus=True)
                result = await self._machine.run_turn(launch, prompt)
            if "answer" in result:
                state, body = "done", result["answer"]
            else:
                _code, message, details = result["error"]
                body = " ".join(filter(None, (message, str((details or {}).get("reason") or ""))))
        except asyncio.CancelledError:
            state, body = "stopped", ""
        except OktoNexusError as error:
            body = error.message
        except Exception:
            logger.exception("The Administrator could not answer.")
        # After a cancellation this write must still end.
        await asyncio.shield(self._write(lambda uow: self._repository.end_message(
            uow, message_id, state=state, body=body, now=self._clock.now_iso())))

    async def stop(self) -> None:
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        def end(uow):  # A task that never started wrote nothing.
            if (message := self._repository.working(uow)) is not None:
                self._repository.end_message(uow, message.message_id, state="stopped", body="", now=self._clock.now_iso())

        await self._write(end)

    # -- its tools -----------------------------------------------------------

    async def call(self, name: str, arguments: dict[str, Any]) -> Any:
        """One call of an administration tool. The key of the turn already allowed it."""
        if self._administration.reads(name):
            return await self._administration.read(name, arguments)
        return await self._to_the_end(self._change(self._turn, name, arguments))

    async def _to_the_end(self, work) -> Any:
        """What began also ends, when the harness or the page goes away in the middle of it."""
        change = asyncio.create_task(work)
        self._changes.add(change)
        change.add_done_callback(self._changes.discard)
        return await asyncio.shield(change)

    async def _change(self, turn: int | None, name: str, arguments: dict[str, Any]) -> Any:
        async with self._one_change:
            plan = await self._administration.plan(name, arguments)

            def note(uow):
                message = self._repository.working(uow)
                if message is None or message.message_id != turn:
                    raise _conflict("This turn has ended. Nothing was changed.")
                actions = [item for item in self._repository.actions(uow, message.conversation)
                           if item.message_id == message.message_id]
                if len(actions) >= MAX_ACTIONS:
                    raise _conflict(f"One request can make {MAX_ACTIONS} changes. End your answer and tell the person what is left.")
                state = "running" if plan.reason is None else "waiting"
                if state == "waiting" and any(item.state == "waiting" and item.plan.calls == _stored(plan.calls)
                                              for item in actions):
                    return None  # The same question again.
                return self._repository.add_action(uow, message_id=message.message_id, operation=name, arguments=arguments,
                                                   plan=plan, state=state, now=self._clock.now_iso())

            action_id = await self._write(note)
            return _WAITING if plan.reason is not None else await self._carry_out(action_id, plan)

    async def _carry_out(self, action_id: int, plan) -> Any:
        """``running`` became the state before this. A result is always written."""
        state, result = "failed", "Nexus could not complete this change."
        try:
            answer = await self._administration.carry_out(plan)
            state, result = "done", json.dumps(answer, ensure_ascii=False)[:_MAX_RESULT]
            return answer
        except OktoNexusError as error:
            result = error.message
            raise
        finally:
            await asyncio.shield(self._write(lambda uow: self._repository.move_action(
                uow, action_id, before="running", state=state, now=self._clock.now_iso(), result=result)))

    # -- the decision of the person ------------------------------------------

    async def decide(self, action_ids: list[int], *, allow: bool) -> None:
        def claim(uow):
            chosen, now = self._ready(uow), self._clock.now_iso()
            waiting = {action.action_id: action for action in self._repository.actions(uow, chosen.conversation)
                       if action.state == "waiting"}
            if not action_ids or not set(action_ids) <= set(waiting):
                raise _conflict("This change was already decided.")
            for action_id in action_ids:
                self._repository.move_action(uow, action_id, before="waiting", state="running" if allow else "refused", now=now)
            return [waiting[action_id] for action_id in dict.fromkeys(action_ids)]

        await self._to_the_end(self._decided(claim, allow))

    async def _decided(self, claim: Callable, allow: bool) -> None:
        actions = await self._write(claim)
        if allow:
            async with self._one_change:
                for action in actions:
                    await self._allowed(action)
        await self._continue(allow)

    async def _allowed(self, action: AdministratorAction) -> None:
        """Do what the person saw, and only when it still means the same."""
        try:
            now = await self._administration.plan(action.operation, dict(action.arguments))
            if (_stored(now.calls), _stored(now.details)) != (action.plan.calls, action.plan.details):
                raise _conflict("Nexus changed after this question, so the change would do something else. Ask for it again.")
        except OktoNexusError as error:
            message = error.message
            await self._write(lambda uow: self._repository.move_action(
                uow, action.action_id, before="running", state="failed", now=self._clock.now_iso(), result=message))
            return
        try:
            await self._carry_out(action.action_id, action.plan)
        except OktoNexusError:
            pass  # The chat shows it, and the Administrator reads it.

    async def _continue(self, allowed: bool) -> None:
        """The Administrator goes on when the last open question has an answer."""
        def open_questions(uow):
            chosen = self._repository.get(uow)
            actions = self._repository.actions(uow, chosen.conversation)
            last = max((action.message_id for action in actions), default=0)
            return (any(action.state in ("waiting", "running") for action in actions),
                    any(action.message_id == last and action.plan.reason and action.state in ("done", "failed") for action in actions))

        waits, happened = await self._write(open_questions)
        if not waits and (allowed or happened):
            try:
                await self._begin(None)
            except OktoNexusError as error:
                if error.code != ErrorCode.CONFLICT:  # The person already wrote something new.
                    raise


def _stored(value) -> tuple:
    """As it comes back from the database."""
    return tuple(tuple(item) for item in json.loads(json.dumps(value)))
