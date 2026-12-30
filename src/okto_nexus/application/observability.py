"""Dashboard read-model (Nexus v2, spec S1 / C6).

``ObservabilityService`` assembles everything the web dashboard renders: the
graph snapshot (agents with DERIVED presence, channels, aggregated message
edges with in-flight lanes, handoffs), paginated histories and the event feed
behind the SSE stream. Strictly read-only by rule br_5865bb88 - the only
write on an authenticated read path is the auth layer's ``last_seen_at``
touch, which happens OUTSIDE this service.

Presence is derived in read-time from session heartbeats, never persisted
(same predicate family as the V1 identity slice), collapsed into the three
exclusive dashboard states:

* ``present``  - an active session heartbeated within ``session_stale_ttl``.
* ``stale``    - an active session, but the heartbeat is older than the
  stale TTL and still inside the ``presence_ttl`` window.
* ``offline``  - no active session, or the heartbeat fell out of the
  presence window entirely.

Pure application code: ports + stdlib only (import boundary enforced).
"""

from __future__ import annotations

from typing import Any

from ..config import NexusConfig
from ..domain.approvals import OPERATOR_AGENT_ID
from ..domain.base import iso_to_epoch
from ..domain.trace import TRACE_ID_MAX_LEN
from .ports import Clock, ObservabilityQueries, UnitOfWork

#: Default aggregation window for graph edges (hours).
DEFAULT_GRAPH_WINDOW_HOURS = 24

#: Hard ceiling for history pages (defensive LIMIT, FR5).
MAX_PAGE_SIZE = 200

#: Prevent minute-level timelines over huge ranges from allocating unbounded rows.
MAX_TIMELINE_BUCKETS = 2_000

PRESENCE_PRESENT = "present"
PRESENCE_STALE = "stale"
PRESENCE_OFFLINE = "offline"

_LANES = ("unread", "delivered", "read", "parked")


def _epoch_or_none(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return iso_to_epoch(iso)
    except Exception:  # noqa: BLE001 - malformed stamps read as absent
        return None


def activity_presence(clock, config, *, has_active_session, last_heartbeat_at, last_seen_at=None):
    """Shared activity fallback for dashboard and agent discovery."""
    candidates = []
    if has_active_session:
        heartbeat = _epoch_or_none(last_heartbeat_at)
        if heartbeat is not None:
            candidates.append(heartbeat)
    seen = _epoch_or_none(last_seen_at)
    if seen is not None:
        candidates.append(seen)
    if not candidates:
        return PRESENCE_OFFLINE
    age = clock.now_epoch() - max(candidates)
    if age < config.session_stale_ttl_seconds:
        return PRESENCE_PRESENT
    if age < config.presence_ttl_seconds:
        return PRESENCE_STALE
    return PRESENCE_OFFLINE


#: What the start page shows of the last day.
TEAM_HOURS, TEAM_EXCHANGES, TEAM_WORK, TEAM_ENDED = 24, 8, 30, 5


class ObservabilityService:
    """Read-only aggregates for the dashboard surfaces."""

    def __init__(
        self,
        queries: ObservabilityQueries,
        clock: Clock,
        config: NexusConfig,
    ) -> None:
        self._q = queries
        self._clock = clock
        self._config = config

    # ------------------------------------------------------------------ #
    # Presence derivation
    # ------------------------------------------------------------------ #
    def classify_presence(
        self,
        *,
        has_active_session: bool,
        last_heartbeat_at: str | None,
        last_seen_at: str | None = None,
    ) -> str:
        """Collapse liveness into present/stale/offline (read-time only).

        Presence is the FRESHEST of two activity signals:

        * the heartbeat of an ACTIVE session (``last_heartbeat_at`` when
          ``has_active_session``) - an agent that opened a session and keeps it
          warm; and
        * the agent's own ``last_seen_at``, bumped by every active coordination
          verb (receiving, sending, claiming). Folding it in makes an agent that
          is plainly working show present even with NO live session - e.g. it
          pulls its durable inbox without ``session_open`` - which is what an
          operator means by "online".

        Pass ``last_seen_at`` only at the AGENT level (graph node, workspace
        rollup). A per-SESSION view leaves it ``None`` so a closed session is
        never lifted by the agent's activity in a different session; omitting it
        reproduces the original session-only rule exactly.
        """
        return activity_presence(self._clock, self._config,
            has_active_session=has_active_session, last_heartbeat_at=last_heartbeat_at,
            last_seen_at=last_seen_at)

    # ------------------------------------------------------------------ #
    # Graph snapshot (FR3 / AC5)
    # ------------------------------------------------------------------ #
    def graph_snapshot(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None,
        window_hours: int = DEFAULT_GRAPH_WINDOW_HOURS,
    ) -> dict[str, Any]:
        """The full graph payload for GET /api/v1/graph.

        Nodes are GLOBAL (agents are global identities; presence is global);
        edges, channels and handoffs are scoped to ``workspace_id`` when one
        is given (``None`` = the opt-in "All workspaces" view).
        """
        window_seconds = max(1, int(window_hours)) * 3600
        since_epoch = self._clock.now_epoch() - window_seconds
        since_iso = _epoch_to_iso(since_epoch)

        inbox = self._q.inbox_counts(uow)
        # ONE aggregate for the whole graph: each agent's most-recent event
        # verb + stamp, workspace-scoped. Folded per node below; agents absent
        # from the map (no events in scope) keep last_action=None (FR: the card
        # body reads "no recent activity" for them).
        last_actions = self._q.last_actions_by_agent(uow, workspace_id=workspace_id)
        # Two workspace-scoped anti-N+1 aggregates for the enriched card body:
        # pending-inbox depth (physical unread+delivered) and open-handoff
        # involvement (origin or holder). Computed ONCE here, folded O(1) per
        # node below; an agent absent from a map has 0.
        pending = self._q.inbox_depth_by_agent(uow, workspace_id=workspace_id)
        open_handoffs = self._q.open_handoffs_by_agent(uow, workspace_id=workspace_id)
        from .agent_connection_status import agent_connection_statuses, connection_presence
        connections = agent_connection_statuses(uow, self._clock.now_iso())
        nodes: list[dict[str, Any]] = []
        for row in self._q.agent_rows(uow):
            lanes = inbox.get(row["agent_id"], {})
            nodes.append(
                {
                    "agent_id": row["agent_id"],
                    "role": row.get("role"),
                    "capabilities": row.get("capabilities") or {},
                    "tags": row.get("tags") or {},
                    "color": row.get("color"),
                    "avatar": row.get("avatar"),
                    "name": (row.get("metadata") or {}).get("display_name"),
                    "is_active": bool(row.get("is_active", True)),
                    "has_key": bool(row.get("api_key_hash")),
                    "last_seen_at": row.get("last_seen_at"),
                    "last_action": last_actions.get(row["agent_id"]),
                    "presence": connection_presence(connections.get(row['agent_id']),
                        is_active=bool(row.get('is_active', True))) or self.classify_presence(
                        has_active_session=bool(row.get("active_sessions")),
                        last_heartbeat_at=row.get("last_heartbeat_at"),
                        last_seen_at=row.get("last_seen_at"),
                    ),
                    "sessions": int(row.get("active_sessions") or 0),
                    "inbox": {lane: int(lanes.get(lane, 0)) for lane in _LANES},
                    "pending_inbox": int(pending.get(row["agent_id"], 0)),
                    "open_handoffs": int(open_handoffs.get(row["agent_id"], 0)),
                }
            )
        visible_agents = {node["agent_id"] for node in nodes}
        message_edges = self._q.message_edges(
            uow, workspace_id=workspace_id, since_iso=since_iso
        )
        handoff_edges = self._q.handoff_rows(
            uow, workspace_id=workspace_id, statuses=("OPEN", "CLAIMED")
        )

        return {
            "workspace_id": workspace_id,
            "generated_at": self._clock.now_iso(),
            "window_hours": int(window_hours),
            "nodes": nodes,
            "channels": self._q.channel_rows(uow, workspace_id=workspace_id),
            "edges": {
                "messages": [
                    edge for edge in message_edges
                    if edge["from"] in visible_agents and edge["to"] in visible_agents
                ],
                "handoffs": [
                    edge for edge in handoff_edges
                    if edge["from_agent_id"] in visible_agents
                    and (edge["claimed_by"] is None or edge["claimed_by"] in visible_agents)
                ],
            },
        }

    def team_snapshot(self, uow: UnitOfWork) -> dict[str, Any]:
        """Who talks with whom, and which work moves, in all projects."""
        since_iso = _epoch_to_iso(self._clock.now_epoch() - TEAM_HOURS * 3600)
        links = self._q.message_edges(uow, workspace_id=None, since_iso=since_iso)
        exchanges, _total = self._q.messages_page(
            uow, workspace_id=None, agent_id=None, channel_id=None, lane=None, since_iso=since_iso, until_iso=None,
            page=1, page_size=TEAM_EXCHANGES, between_agents=True)
        return {"generated_at": self._clock.now_iso(), "window_hours": TEAM_HOURS, "exchanges": exchanges,
                "links": [{name: link[name] for name in ("from", "to", "count", "last_at")} for link in links],
                "work": self._q.team_work(uow, since_iso=since_iso, limit=TEAM_WORK, ended_limit=TEAM_ENDED)}

    # ------------------------------------------------------------------ #
    # Histories (FR5)
    # ------------------------------------------------------------------ #
    def messages_history(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None = None,
        agent_id: str | None = None,
        channel_id: str | None = None,
        lane: str | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
        page: int = 1,
        page_size: int = 50,
        peer_id: str | None = None,
        from_agent_id: str | None = None,
        to_agent_id: str | None = None,
        undelivered_only: bool = False,
        include_body: bool = False,
        message_id: str | None = None,
        include_receipts: bool = False,
    ) -> dict[str, Any]:
        if lane is not None and lane not in _LANES:
            raise ValueError(f"invalid lane: {lane!r} (one of {', '.join(_LANES)})")
        if peer_id is not None and agent_id is None:
            raise ValueError("peer requires agent (the conversation is a pair)")
        page = max(1, int(page))
        page_size = min(MAX_PAGE_SIZE, max(1, int(page_size)))
        items, total = self._q.messages_page(
            uow,
            workspace_id=workspace_id,
            agent_id=agent_id,
            channel_id=channel_id,
            lane=lane,
            since_iso=since_iso,
            until_iso=until_iso,
            page=page,
            page_size=page_size,
            peer_id=peer_id,
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            undelivered_only=undelivered_only,
            include_body=include_body,
            message_id=message_id,
            include_receipts=include_receipts,
        )
        return {"items": items, "page": page, "page_size": page_size, "total": total}

    def operator_unread(
        self,
        uow: UnitOfWork,
        *,
        since_iso: str | None = None,
        limit: int = 5,
    ) -> dict[str, Any]:
        """Unread messages addressed to the operator (dashboard badge and toast).

        ``count`` is the number of operator deliveries still in the unread
        state (the same state as the Messages "Unread" lane). ``items`` holds
        the newest ``limit`` of them. ``since_iso`` keeps only deliveries
        created after that timestamp. Read-only.
        """
        limit = min(MAX_PAGE_SIZE, max(1, int(limit)))
        items, count = self._q.agent_unread_deliveries(
            uow, agent_id=OPERATOR_AGENT_ID, since_iso=since_iso, limit=limit
        )
        return {
            "count": count,
            "latest_created_at": items[0]["created_at"] if items else None,
            "items": items,
        }

    def conversation_peers(self, uow: UnitOfWork, *, agent_id: str) -> dict[str, Any]:
        """The agent's conversation partners (SQL aggregate; chat peer picker)."""
        if not agent_id:
            raise ValueError("agent is required")
        return self._q.conversation_peers(uow, agent_id=agent_id)

    def handoffs(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None = None,
        status: str | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
        from_agent_id: str | None = None,
        to_agent_id: str | None = None,
        handoff_id: str | None = None,
    ) -> list[dict[str, Any]]:
        statuses = (status,) if status else None
        rows = self._q.handoff_rows(
            uow,
            workspace_id=workspace_id,
            statuses=statuses,
            since_iso=since_iso,
            until_iso=until_iso,
            from_agent_id=from_agent_id,
            to_agent_id=to_agent_id,
            handoff_id=handoff_id,
        )
        if rows:
            from .handoff_runtime_views import progress
            broadcast_ids = [row['handoff_id'] for row in rows if isinstance(row.get('target'), dict)
                             and row['target'].get('strategy') == 'broadcast']
            runtime_facts = self._q.handoff_runtime_facts(uow, broadcast_ids) if broadcast_ids else {}
            for row in rows:
                if row['handoff_id'] in runtime_facts:
                    row['runtime_progress'] = progress(runtime_facts[row['handoff_id']], automation_enabled=bool(
                        self._config.runtime_handoff_auto_claim_enabled and self._config.feature_harness_integrations))
            # Claimant containment (#84): updated_at stands in for the claim
            # time. A contained session cannot renew the lease or update the handoff.
            claims = {row['handoff_id']: (row['claimed_by'], row['updated_at'] or row['created_at'])
                      for row in rows if row['status'] == 'CLAIMED' and row['claimed_by']}
            by_id = {row['handoff_id']: row for row in rows}
            for handoff_id, lost in self._q.contained_claimant_sessions(uow, claims).items():
                by_id[handoff_id]['claimant_session_lost'] = lost
            # Dependency exposure (I5/FR7): ONE extra aggregate query for the
            # WHOLE page (never per-row - AC9's anti-N+1). Ids absent from
            # the map have no dependency rows, so a dependency-free handoff
            # keeps its exact pre-I5 row shape (the non-NULL pattern).
            aggregates = self._q.handoff_dependency_aggregates(
                uow,
                workspace_id=workspace_id,
                handoff_ids=[row["handoff_id"] for row in rows],
            )
            for row in rows:
                aggregate = aggregates.get(row["handoff_id"])
                if aggregate is not None:
                    row["depends_on"] = aggregate["depends_on"]
                    row["dependencies"] = {
                        "total": aggregate["total"],
                        "satisfied": aggregate["satisfied"],
                        "pending": aggregate["pending"],
                        "failed": aggregate["failed"],
                    }
        return rows

    def sessions(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self._q.session_rows(uow, workspace_id=workspace_id, status=status)
        for row in rows:
            row["presence"] = self.classify_presence(
                has_active_session=row.get("status") == "active",
                last_heartbeat_at=row.get("last_heartbeat_at"),
            )
        return rows

    def events_page(
        self,
        uow: UnitOfWork,
        *,
        cursor: int = 0,
        workspace_id: str | None = None,
        stream: str | None = None,
        limit: int = 100,
        type_: str | None = None,
        actor_agent_id: str | None = None,
        trace_id: str | None = None,
        recipient_agent_id: str | None = None,
        since_iso: str | None = None,
        until_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        if trace_id is not None and not (1 <= len(str(trace_id)) <= TRACE_ID_MAX_LEN):
            raise ValueError(
                "trace must be a non-empty string of at most "
                f"{TRACE_ID_MAX_LEN} characters"
            )
        limit = min(self._config.max_event_limit, max(1, int(limit)))
        return self._q.events_after(
            uow,
            cursor=max(0, int(cursor)),
            workspace_id=workspace_id,
            stream=stream,
            limit=limit,
            type_=type_,
            actor_agent_id=actor_agent_id,
            trace_id=trace_id,
            recipient_agent_id=recipient_agent_id,
            since_iso=since_iso,
            until_iso=until_iso,
        )

    def event_timeline(
        self,
        uow: UnitOfWork,
        *,
        workspace_id: str | None = None,
        stream: str | None = None,
        type_: str | None = None,
        actor_agent_id: str | None = None,
        recipient_agent_id: str | None = None,
        trace_id: str | None = None,
        since_iso: str,
        until_iso: str,
        bucket_seconds: int = 3600,
    ) -> dict[str, Any]:
        """Aggregate event-type distribution across an explicit time range."""
        if trace_id is not None and not (1 <= len(str(trace_id)) <= TRACE_ID_MAX_LEN):
            raise ValueError(
                "trace must be a non-empty string of at most "
                f"{TRACE_ID_MAX_LEN} characters"
            )
        start = iso_to_epoch(since_iso)
        end = iso_to_epoch(until_iso)
        if end < start:
            raise ValueError("until must be greater than or equal to since")
        bucket_seconds = min(31 * 86400, max(60, int(bucket_seconds)))
        bucket_count = int(end // bucket_seconds) - int(start // bucket_seconds) + 1
        if bucket_count > MAX_TIMELINE_BUCKETS:
            raise ValueError(
                f"range produces {bucket_count} timeline buckets; "
                f"increase the interval to stay at or below {MAX_TIMELINE_BUCKETS}"
            )
        raw = self._q.event_timeline(
            uow,
            workspace_id=workspace_id,
            stream=stream,
            type_=type_,
            actor_agent_id=actor_agent_id,
            recipient_agent_id=recipient_agent_id,
            trace_id=trace_id,
            since_iso=since_iso,
            until_iso=until_iso,
            bucket_seconds=bucket_seconds,
        )
        first = int(start // bucket_seconds) * bucket_seconds
        last = int(end // bucket_seconds) * bucket_seconds
        by_epoch = {int(row["bucket_epoch"]): row for row in raw}
        types = sorted(
            {
                str(event_type)
                for row in raw
                for event_type in row.get("by_type", {})
            }
        )
        buckets: list[dict[str, Any]] = []
        total = 0
        cursor = first
        while cursor <= last:
            by_type: dict[str, int] = {}
            for event_type in types:
                row = by_epoch.get(cursor, {}).get("by_type", {})
                count = int(row.get(event_type, 0))
                if count:
                    by_type[event_type] = count
                    total += count
            buckets.append(
                {
                    "bucket_start": _epoch_to_iso(cursor),
                    "total": sum(by_type.values()),
                    "by_type": by_type,
                }
            )
            cursor += bucket_seconds
        return {
            "since": since_iso,
            "until": until_iso,
            "bucket_seconds": bucket_seconds,
            "total": total,
            "types": types,
            "buckets": buckets,
        }

    def event_types(
        self, uow: UnitOfWork, *, workspace_id: str | None = None
    ) -> list[str]:
        """Distinct event types present (scoped by workspace), for the filter."""
        return self._q.distinct_event_types(uow, workspace_id=workspace_id)


def _epoch_to_iso(epoch: float) -> str:
    from datetime import datetime, timezone

    dt = datetime.fromtimestamp(epoch, tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")
