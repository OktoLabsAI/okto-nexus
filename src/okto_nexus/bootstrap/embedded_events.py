"""Bounded local Core event publication with durable Server ACK recovery."""
import asyncio
import sqlite3
from dataclasses import asdict

from nexus_connector_core import CoreError, EventCursor, R4_PREVIEW_REVISION
from nexus_connector_core.protocol import canonical_json
from nexus_connector_core.event_artifacts import externalize_event, artifact_chunks

from ..application.execution_events import commit_execution_events
from ..errors import ErrorCode, OktoNexusError


class EmbeddedPublicationDeferred(Exception):
    """Core history is durable; only its Server transaction needs a retry."""


class Published:
    """Result of a step that published events. It is always true.

    ``active`` is false when the batch holds only lease renewals. Renewals are
    not work and must not keep the host on its short tick. ``error_seen`` is
    true when the batch holds an event of category ``error``.
    """
    __slots__ = ("active", "error_seen")

    def __init__(self, active, error_seen):
        self.active = active
        self.error_seen = error_seen

    def __bool__(self):
        return True


#: How much Core keeps after Nexus has it. Core refuses new work at 80 % of its
#: own limit and removes nothing before that by itself.
KEPT_EVENTS, KEPT_BYTES = 1024, 4 * 1024 * 1024
_REMOVED_AT_ONCE = 4096


class EmbeddedEventPublisher:
    def __init__(self, owner):
        self.owner = owner
        self.after = 0
        # Last event sequence this process sent to Core as an ACK, by stream.
        self._acked = {}
        # What Core still keeps of it: the last removed sequence and the bytes since then.
        self._kept = {}

    async def _remove_committed(self, journal, stream, sequence, size=0):
        """Nexus has these events. Without this, a long session refuses its next turn."""
        removed, kept = self._kept.get(stream, (0, 0))
        if sequence - removed < KEPT_EVENTS and kept + size < KEPT_BYTES:
            self._kept[stream] = removed, kept + size
            return
        while (await journal.compact_acked(max_rows=_REMOVED_AT_ONCE))[0] == _REMOVED_AT_ONCE:
            pass
        self._kept[stream] = sequence, 0

    def _page(self, *, after=None, agent_id=None, session_id=None, live_only=False, unretired_only=False):
        predicates = ["l.server_id=?", "l.executor_id=?", "l.rowid>?"]
        parameters = [self.owner.channel.server_id, self.owner.channel.executor_id,
                      self.after if after is None else after]
        for column, value in (("agent_id", agent_id), ("session_id", session_id)):
            if value is not None:
                predicates.append(f"l.{column}=?")
                parameters.append(value)
        if live_only:
            predicates.append("l.drained=0")
        source = "execution_local_streams l"
        if unretired_only and not live_only:
            source = ("execution_sessions s CROSS JOIN execution_local_streams l "
                      "USING(server_id,executor_id,session_id)")
            predicates.append("s.local_retirement_json IS NULL")
        elif unretired_only:
            predicates.append("EXISTS (SELECT 1 FROM execution_sessions s "
                "WHERE s.server_id=l.server_id AND s.executor_id=l.executor_id "
                "AND s.session_id=l.session_id AND s.local_retirement_json IS NULL)")
        with self.owner.factory.unit_of_work(write=False) as uow:
            self.owner.verify(uow=uow)
            rows = uow.connection.execute("SELECT l.rowid,l.* FROM " + source +
                " WHERE " + " AND ".join(predicates) + " ORDER BY l.rowid LIMIT 128",
                parameters).fetchall()
            return [dict(row) for row in rows]

    def _watermark(self, scope):
        with self.owner.factory.unit_of_work(write=False) as uow:
            self.owner.verify(uow=uow)
            row = uow.connection.execute("SELECT committed_contiguous FROM execution_event_watermarks "
                "WHERE server_id=? AND executor_id=? AND session_id=? AND stream_epoch=?",
                tuple(scope[k] for k in ("server_id","executor_id","session_id","stream_epoch"))).fetchone()
            return row[0] if row else 0

    async def step(self, scope):
        async def publish(journal):
            after = await asyncio.to_thread(self._watermark,scope)
            cursor = EventCursor(scope["server_id"],scope["executor_id"],scope["session_id"],scope["stream_epoch"],after)
            # This ACK was committed in Nexus even if a previous Core ACK failed.
            # Skip it when this process already sent the same value.
            stream = (scope["session_id"],scope["stream_epoch"])
            if self._acked.get(stream) != after:
                await journal.acknowledge_events(cursor,after)
                self._acked[stream] = after
                await self._remove_committed(journal, stream, after)
            iterator = journal.events(cursor)
            events, size, stored = [], 0, 0
            try:
                async for event in iterator:
                    value = asdict(event)
                    if value["operation_id"] is None:
                        value.pop("operation_id")
                    raw = canonical_json(value)
                    original = len(raw)
                    value, artifact = externalize_event(value)
                    if artifact is not None:
                        channel = self.owner.channel
                        base = {k:scope[k] for k in ('server_id','executor_id','binding_id','agent_id')}
                        base.update(protocol_major=1,connection_id=channel.connection_id,
                                    connection_generation=channel.connection_generation)
                        for chunk in artifact_chunks(base,value,artifact):
                            await asyncio.to_thread(self.owner.factory.event_artifacts.receive,chunk,
                                channel=channel,embedded_owner=self.owner)
                        raw = canonical_json(value)
                    if value["sequence"] != after+len(events)+1:
                        raise CoreError("EVENT_GAP","embedded_event")
                    if size+len(raw)>768*1024:
                        break
                    events.append(value)
                    size += len(raw)
                    stored += original
                    if len(events)==128:
                        break
            finally:
                await iterator.aclose()
            if not events:
                return False
            active = any(e.get("native_type") != "core.lease_renewed" for e in events)
            error_seen = any(e.get("category") == "error" for e in events)
            channel = self.owner.channel
            frame = {k:scope[k] for k in ("server_id","executor_id","binding_id","agent_id","session_id","stream_epoch")}
            frame.update(type="event.batch",protocol_major=1,contract_revision=R4_PREVIEW_REVISION,
                connection_id=channel.connection_id,connection_generation=channel.connection_generation,events=events)
            try:
                ack = await asyncio.to_thread(commit_execution_events,self.owner.factory,
                    channel=channel,frame=frame,embedded_owner=self.owner,approvals=self.owner.deps.approvals)
            except (OSError, sqlite3.OperationalError) as error:
                raise EmbeddedPublicationDeferred() from error
            except OktoNexusError as error:
                if error.code != ErrorCode.DB_ERROR:
                    raise
                raise EmbeddedPublicationDeferred() from error
            if ack is None or ack["sequence"]!=events[-1]["sequence"]:
                raise CoreError("EVENT_GAP","embedded_event_ack")
            dispatcher = self.owner.deps.runtime_dispatcher
            if dispatcher is not None:
                dispatcher.wake()
            await journal.acknowledge_events(cursor,ack["sequence"])
            self._acked[stream] = ack["sequence"]
            await self._remove_committed(journal, stream, ack["sequence"], stored)
            return Published(active, error_seen)
        return await self.owner.host.with_history(executor_id=scope["executor_id"],
            session_id=scope["session_id"],read=publish)

    async def pass_once(self, *, drain=False):
        rows = await asyncio.to_thread(self._page)
        self.after = rows[-1]["rowid"] if rows else 0
        for scope in rows:
            if drain:
                for _ in range(4096):
                    if not await self.step(scope):
                        break
                else:
                    raise CoreError("CAPACITY_EXCEEDED","embedded_event_recovery")
            else:
                await self.step(scope)
        return bool(rows)

    async def recover(self, *, agent_id=None, session_id=None, live_only=False, progress=None, stats=None):
        """Publish pending events. ``stats`` collects ``active`` and ``error_seen`` flags."""
        after = 0
        published = False
        while True:
            rows = await asyncio.to_thread(self._page, after=after, agent_id=agent_id,
                                          session_id=session_id, live_only=live_only, unretired_only=True)
            if not rows:
                return published
            for scope in rows:
                for _ in range(4096):
                    advanced = await self.step(scope)
                    published = published or bool(advanced)
                    if stats is not None and advanced:
                        stats["active"] = stats.get("active", False) or advanced.active
                        stats["error_seen"] = stats.get("error_seen", False) or advanced.error_seen
                    if progress is not None:
                        progress()
                    # Live streams have no finite tail. Publish a bounded page
                    # per stream so receipts and other sessions get a turn.
                    if live_only or not advanced:
                        break
                else:
                    raise CoreError("CAPACITY_EXCEEDED", "embedded_event_recovery")
            after = rows[-1]["rowid"]
