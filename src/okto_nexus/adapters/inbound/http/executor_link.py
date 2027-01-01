"""Ticket-authenticated NXL R4 control link, fenced before execution."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
import secrets
import sqlite3
import traceback
from urllib.parse import urlsplit

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from nexus_connector_core import (
    CoreError, R4_PREVIEW_REVISION, decode_r4_frame, encode_r4_frame,
    CAPACITY_CONTRACT_REVISION, decode_control_frame,
    PREOPEN_REFUSAL_REVISION,
)
from nexus_connector_core.startup_refusal_link import STARTUP_REFUSAL_REVISION
from nexus_connector_core.pi_control_link import PI_RUN_CONTROL_REVISION
from nexus_connector_core.saved_context_link import (
    CLAUDE_SAVED_CONTEXT, PI_SAVED_CONTEXT, SAVED_CODEX_LINK_REVISION, SAVED_CODEX_OPEN_REVISION,
)
from nexus_connector_core.turn_operation import PI_LITERAL_INPUT_REVISION
from nexus_connector_core.targeted_control_link import CLAUDE_OPERATION_INTERRUPT_CODEC, CLAUDE_OPERATION_STEER_CODEC
from nexus_connector_core.presentation_link import (
    CLAUDE_PRESENTATION_LINK_REVISION, CLAUDE_PRESENTATION_RESULT,
    PI_PRESENTATION_LINK_REVISION, PI_PRESENTATION_RESULT, PRESENTATION_LINK_REVISION, PRESENTATION_RESULT,
)

from ....adapters.outbound.execution.core_inventory import protocol_info
from ....adapters.outbound.execution.presentation_link import PresentationLink, SAVED_CONTEXT_RESULTS
from ....adapters.outbound.sqlite.execution_identity import (
    ensure_execution_installation,
)
from ....adapters.outbound.sqlite.execution_tickets import (
    verify_execution_ticket,
)
from ....adapters.outbound.sqlite.execution_agent_revisions import (
    current_agent_revisions,
)
from ....errors import OktoNexusError
from ....application.execution_leases import ExecutionChannel, ExecutionLeaseService
from ....application.execution_dispatch_pump import ExecutionDispatchPump
from ....adapters.outbound.sqlite.execution_dispatch_ownership import recover_fenced_reservations
from ....bootstrap.execution_authority import build_execution_access


SUBPROTOCOL = "nxl.v1"
MAX_FRAME_BYTES = 1024 * 1024


def _safe_transport(ws: WebSocket) -> bool:
    from .transport_security import transport_allowed
    if not transport_allowed(ws.app.state.deps.config, ws.url.scheme):
        return False
    origin = ws.headers.get("origin")
    if origin is None:
        return True  # Non-browser Connector clients need not send Origin.
    parsed = urlsplit(origin)
    expected_scheme = "https" if ws.url.scheme == "wss" else "http"
    expected_port = ws.url.port or (443 if ws.url.scheme == "wss" else 80)
    return (parsed.scheme == expected_scheme and
            parsed.hostname == ws.url.hostname and
            (parsed.port or (443 if parsed.scheme == "https" else 80)) ==
            expected_port and not parsed.username and not parsed.password and
            parsed.path in ("", "/") and not parsed.query and not parsed.fragment)


def _bearer(ws: WebSocket) -> str | None:
    value = ws.headers.get("authorization", "")
    if not value.startswith("Bearer "):
        return None
    token = value[7:]
    return token if token and " " not in token else None


def build_router() -> APIRouter:
    router = APIRouter()

    @router.websocket("/runtime/executors/{executor_id}/link")
    async def executor_link(ws: WebSocket, executor_id: str) -> None:
        if (not _safe_transport(ws) or
                SUBPROTOCOL not in ws.scope.get("subprotocols", ())):
            await ws.close(code=4406)
            return
        ticket = _bearer(ws)
        if ticket is None:
            await ws.close(code=4401)
            return
        factory = ws.app.state.deps.connection_factory

        def _verify():
            installation = ensure_execution_installation(factory)
            verify_execution_ticket(
                factory, ticket=ticket, server_id=installation.server_id,
                executor_id=executor_id, binding_id=None,
                scope="link:connect")
            return installation.server_id

        try:
            server_id = await anyio.to_thread.run_sync(_verify)
        except OktoNexusError:
            await ws.close(code=4401)
            return
        info = protocol_info()
        if (not info["remote_execution_ready"] or
                R4_PREVIEW_REVISION not in info["nxl_accepted"]):
            await ws.close(code=4406)
            return
        await ws.accept(subprotocol=SUBPROTOCOL)
        connection_id: str | None = None
        generation: int | None = None
        pump = None
        capacity_client = capacity_host = None
        presentation = None
        presentations = ws.app.state.remote_codex_presentation.links
        presentation_key = server_id, executor_id
        availability = ws.app.state.deps.runtime_availability
        resumable_disconnect = False
        resume_supported = False
        negotiated_capabilities = ()
        bootstrap_ticket_id = None
        send_lock = asyncio.Lock()

        def _channel():
            return ExecutionChannel(server_id, executor_id, connection_id, generation, negotiated_capabilities)

        async def _send_text(raw):
            async with send_lock:
                await asyncio.wait_for(ws.send_text(raw), timeout=5)

        async def _send_operation(frame):
            # The pump holds the same writer lock used by protocol replies.
            raw = frame if isinstance(frame, bytes) else encode_r4_frame(frame)
            await asyncio.wait_for(ws.send_text(raw.decode("utf-8")), timeout=5)

        async def _close_dispatch_link():
            error = pump.error if pump is not None else None
            authorization_changed = isinstance(error, OktoNexusError) and error.code == 'PERMISSION_DENIED'
            logging.getLogger(__name__).warning('Control dispatch stopped: executor=%s code=%s',
                executor_id, getattr(error, 'code', type(error).__name__))
            async with send_lock:
                await asyncio.wait_for(ws.close(code=4403 if authorization_changed else 1011,
                    reason='authorization changed' if authorization_changed else 'dispatch failure'), timeout=5)

        leases = ExecutionLeaseService(
            factory=factory, access=build_execution_access(ws.app.state.deps),
            fresh_publications=ws.app.state.inventory_fresh_publications)
        from .session_release_owner import SessionReleaseOwner
        from nexus_connector_core.session_release import encode_session_release
        def _validate_session_release(frame):
            _verify()
            return leases.access.session_release.accept(frame,
                channel=_channel())
        async def _send_session_release(frame):
            await _send_text(encode_session_release(frame).decode('utf-8'))
        session_releases = SessionReleaseOwner(validate=_validate_session_release, send=_send_session_release)
        from .startup_refusal_owner import StartupRefusalOwner
        from nexus_connector_core.startup_refusal_link import encode_startup_refusal, startup_refusal_accepted
        def _validate_startup_refusal(frame):
            _verify()
            from ....adapters.outbound.sqlite.execution_receipts import append_execution_receipt
            with factory.unit_of_work() as uow:
                append_execution_receipt(None, uow=uow, startup_owner=_channel(),
                    startup_report=frame, frame=frame['receipt'])
            return startup_refusal_accepted(frame)
        async def _send_startup_refusal(frame):
            await _send_text(encode_startup_refusal(frame).decode('utf-8'))
        startup_refusals = StartupRefusalOwner(validate=_validate_startup_refusal,
            send=_send_startup_refusal)

        def _admit_attach(frame: dict) -> int:
            if (frame["server_id"] != server_id or
                    frame["executor_id"] != executor_id or
                    frame["connection_id"] != connection_id or
                    frame["expected_connection_generation"] != generation):
                raise ValueError("attach scope changed")
            verified = verify_execution_ticket(
                factory, ticket=frame["ticket"], server_id=server_id,
                executor_id=executor_id, binding_id=frame["binding_id"],
                scope="lane:attach")
            if (verified.agent_id != frame["agent_id"] or
                    verified.credential_epoch != frame["credential_epoch"] or
                    verified.authorization_revision !=
                    frame["authorization_revision"]):
                raise ValueError("attach authority changed")
            _, revisions, _ = current_agent_revisions(
                factory, agent_id=verified.agent_id)
            if revisions.configuration != frame["configuration_revision"]:
                raise ValueError("attach configuration changed")
            with factory.unit_of_work() as uow:
                conn = uow.connection
                owner = conn.execute(
                    "SELECT 1 FROM execution_executors WHERE server_id=? "
                    "AND executor_id=? AND owner_instance_id=? AND generation=? "
                    "AND control_state IN ('RECOVERING','CONTROL_READY') "
                    "AND revoked_at IS NULL",
                    (server_id, executor_id, connection_id, generation),
                ).fetchone()
                binding = conn.execute(
                    "SELECT ep.agent_id FROM execution_bindings b JOIN "
                    "agent_endpoints ep ON ep.endpoint_id=b.endpoint_id "
                    "WHERE b.server_id=? AND b.executor_id=? AND b.binding_id=?",
                    (server_id, executor_id, frame["binding_id"]),
                ).fetchone()
                ticket_row = conn.execute(
                    "SELECT revoked_at,expires_at,credential_epoch,"
                    "authorization_revision,bound_connection_id "
                    "FROM execution_link_tickets WHERE ticket_id=?",
                    (verified.ticket_id,),
                ).fetchone()
                current = conn.execute(
                    "SELECT credential_epoch,authorization_revision,"
                    "configuration_revision FROM execution_agent_revisions "
                    "WHERE server_id=? AND agent_id=?",
                    (server_id, verified.agent_id),
                ).fetchone()
                expires = (datetime.fromisoformat(
                    ticket_row["expires_at"].replace("Z", "+00:00"))
                    if ticket_row is not None else None)
                remaining = (int((expires - datetime.now(timezone.utc))
                                 .total_seconds()) if expires is not None else 0)
                if (owner is None or binding is None or
                        binding["agent_id"] != verified.agent_id or
                        ticket_row is None or ticket_row["revoked_at"] is not None or
                        remaining < 1 or
                        ticket_row["bound_connection_id"] not in
                        (None, connection_id) or current is None or
                        tuple(current) != (
                            frame["credential_epoch"],
                            frame["authorization_revision"],
                            frame["configuration_revision"]) or
                        ticket_row["credential_epoch"] !=
                        frame["credential_epoch"] or
                        ticket_row["authorization_revision"] !=
                        frame["authorization_revision"]):
                    # Fixed reason labels only; never log tickets or key material.
                    reasons = []
                    if owner is None: reasons.append('connection_owner')
                    if binding is None or binding['agent_id'] != verified.agent_id: reasons.append('binding_identity')
                    if ticket_row is None: reasons.append('ticket_missing')
                    elif ticket_row['revoked_at'] is not None: reasons.append('ticket_revoked')
                    if remaining < 1: reasons.append('ticket_expired')
                    if ticket_row is not None and ticket_row['bound_connection_id'] not in (None, connection_id): reasons.append('ticket_connection')
                    if current is None or tuple(current) != (frame['credential_epoch'], frame['authorization_revision'], frame['configuration_revision']): reasons.append('revisions')
                    logging.getLogger(__name__).warning('Binding attach denied: executor=%s binding=%s generation=%s reasons=%s',
                        executor_id, frame['binding_id'], generation, ','.join(reasons) or 'ticket_revisions')
                    raise ValueError("attach authority unavailable")
                prior = conn.execute(
                    "SELECT connection_id,connection_generation,"
                    "attach_request_id,ticket_id FROM execution_control_lanes "
                    "WHERE server_id=? AND executor_id=? AND binding_id=?",
                    (server_id, executor_id, frame["binding_id"]),
                ).fetchone()
                if (prior is not None and
                        prior["connection_id"] == connection_id and
                        prior["connection_generation"] == generation and
                        prior["attach_request_id"] != frame["attach_request_id"]):
                    old_ticket = conn.execute(
                        "SELECT revoked_at FROM execution_link_tickets "
                        "WHERE ticket_id=?", (prior["ticket_id"],),
                    ).fetchone()
                    if (prior["ticket_id"] == verified.ticket_id or
                            old_ticket is None or
                            old_ticket["revoked_at"] is None):
                        raise ValueError("attach attempt changed")
                conn.execute(
                    "INSERT INTO execution_control_lanes(server_id,executor_id,"
                    "binding_id,agent_id,ticket_id,attach_request_id,"
                    "connection_id,connection_generation,credential_epoch,"
                    "authorization_revision,configuration_revision,expires_at,"
                    "state) VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'ADMITTED') "
                    "ON CONFLICT(server_id,executor_id,binding_id) DO UPDATE SET "
                    "agent_id=excluded.agent_id,ticket_id=excluded.ticket_id,"
                    "attach_request_id=excluded.attach_request_id,"
                    "connection_id=excluded.connection_id,"
                    "connection_generation=excluded.connection_generation,"
                    "credential_epoch=excluded.credential_epoch,"
                    "authorization_revision=excluded.authorization_revision,"
                    "configuration_revision=excluded.configuration_revision,"
                    "expires_at=excluded.expires_at,state='ADMITTED'",
                    (server_id, executor_id, frame["binding_id"],
                     verified.agent_id, verified.ticket_id,
                     frame["attach_request_id"], connection_id, generation,
                     frame["credential_epoch"],
                     frame["authorization_revision"],
                     frame["configuration_revision"],
                     ticket_row["expires_at"]),
                )
                conn.execute(
                    "UPDATE execution_link_tickets SET bound_connection_id=? "
                    "WHERE ticket_id=? AND revoked_at IS NULL",
                    (connection_id, verified.ticket_id),
                )
                return min(600, remaining)
        try:
            raw = await asyncio.wait_for(ws.receive_text(), timeout=10)
            if len(raw.encode("utf-8")) > MAX_FRAME_BYTES:
                await ws.close(code=4409)
                return
            hello = decode_r4_frame(raw.encode("utf-8"))
            if (hello["type"] != "hello" or
                    hello["server_id"] != server_id or
                    hello["executor_id"] != executor_id or
                    hello["core_version"] != info["core_version"] or
                    hello["management_revision"] !=
                    info["management_revision"] or
                    R4_PREVIEW_REVISION not in hello["supported_nxl"] or
                    info["executor_snapshot_format"] not in
                    hello["snapshot_formats"]):
                await ws.close(code=4406)
                return
            connection_id = "conn_" + secrets.token_hex(16)

            def _claim():
                nonlocal bootstrap_ticket_id
                verified = verify_execution_ticket(
                    factory, ticket=ticket, server_id=server_id, executor_id=executor_id,
                    binding_id=None, scope="link:connect")
                bootstrap_ticket_id = verified.ticket_id
                with factory.unit_of_work() as uow:
                    row = uow.connection.execute(
                        "SELECT generation,revoked_at,owner_instance_id,control_state "
                        "FROM execution_executors "
                        "WHERE server_id=? AND executor_id=? AND kind='remote'",
                        (server_id, executor_id),
                    ).fetchone()
                    if row is None or row["revoked_at"] is not None:
                        raise ValueError("executor unavailable")
                    if 'resume_connection_id' in hello:
                        resume = uow.connection.execute("""
                            SELECT r.* FROM execution_connection_resumes r
                            JOIN execution_link_tickets t ON t.ticket_id=r.ticket_id AND t.server_id=r.server_id
                                AND t.executor_id=r.executor_id AND t.bound_connection_id=r.connection_id
                            JOIN execution_agent_revisions a ON a.server_id=t.server_id AND a.agent_id=t.agent_id
                            WHERE r.server_id=? AND r.executor_id=? AND r.ticket_id=? AND t.revoked_at IS NULL
                              AND julianday(t.expires_at)>julianday('now') AND t.credential_epoch=a.credential_epoch
                              AND t.authorization_revision=a.authorization_revision
                            """, (server_id, executor_id, verified.ticket_id)).fetchone()
                        if (not resume or row['owner_instance_id'] is not None or row['control_state'] != 'DISCONNECTED'
                                or resume['connection_id'] != hello['resume_connection_id']
                                or resume['connection_generation'] != hello.get('resume_connection_generation')
                                or row['generation'] != resume['connection_generation']
                                or datetime.fromisoformat(resume['expires_at']) <= datetime.now(timezone.utc)):
                            raise ValueError('connection resume unavailable')
                        uow.connection.execute("UPDATE execution_executors SET owner_instance_id=?,control_state='CONTROL_READY' "
                            'WHERE server_id=? AND executor_id=?', (connection_id, server_id, executor_id))
                        uow.connection.execute('DELETE FROM execution_connection_resumes WHERE server_id=? AND executor_id=?', (server_id, executor_id))
                        return row['generation']
                    uow.connection.execute('DELETE FROM execution_connection_resumes WHERE server_id=? AND executor_id=?', (server_id, executor_id))
                    next_generation = row["generation"] + 1
                    changed = uow.connection.execute(
                        "UPDATE execution_executors SET generation=?,"
                        "owner_instance_id=?,control_state='RECOVERING',"
                        "last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                        "WHERE server_id=? AND executor_id=? AND generation=?",
                        (next_generation, connection_id, server_id,
                         executor_id, row["generation"]),
                    ).rowcount
                    if changed != 1:
                        raise ValueError("executor generation changed")
                    uow.connection.execute(
                        "UPDATE execution_control_lanes SET state='DISCONNECTED' "
                        "WHERE server_id=? AND executor_id=? AND "
                        "connection_generation<>?",
                        (server_id, executor_id, next_generation),
                    )
                    # Retire a different bootstrap proof from the previous
                    # owner, including one retained during the resume window.
                    uow.connection.execute(
                        "UPDATE execution_link_tickets SET bound_connection_id=NULL, "
                        "revoked_at=COALESCE(revoked_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')) "
                        "WHERE server_id=? AND executor_id=? AND binding_id IS NULL "
                        "AND bound_connection_id IS NOT NULL AND ticket_id<>?",
                        (server_id, executor_id, verified.ticket_id),
                    )
                    if row["owner_instance_id"] is not None:
                        uow.connection.execute(
                            "UPDATE execution_link_tickets SET "
                            "bound_connection_id=NULL WHERE server_id=? "
                            "AND executor_id=? AND bound_connection_id=?",
                            (server_id, executor_id,
                             row["owner_instance_id"]),
                        )
                    # Bind the bootstrap proof to this exact socket owner.
                    # Inventory handoff later checks this binding together
                    # with CONTROL_READY in its own transaction.
                    bound = uow.connection.execute(
                        "UPDATE execution_link_tickets SET bound_connection_id=? "
                        "WHERE ticket_id=? AND server_id=? AND executor_id=? AND "
                        "revoked_at IS NULL AND julianday(expires_at)>julianday('now') "
                        "AND credential_epoch=(SELECT credential_epoch FROM execution_agent_revisions "
                        "WHERE server_id=? AND agent_id=?) AND authorization_revision="
                        "(SELECT authorization_revision FROM execution_agent_revisions WHERE server_id=? AND agent_id=?)",
                        (connection_id, verified.ticket_id, server_id, executor_id,
                         server_id, verified.agent_id, server_id, verified.agent_id),
                    ).rowcount
                    if bound != 1:
                        raise ValueError("bootstrap authority changed")
                    return next_generation

            resume_supported = 'connection_resume_v1' in hello['control_capabilities']
            if 'resume_connection_id' in hello:
                if not resume_supported or 'resume_connection_generation' not in hello:
                    await ws.close(code=4406)
                    return
                connection_id = hello['resume_connection_id']
            try:
                generation = await anyio.to_thread.run_sync(_claim)
            except (ValueError, OktoNexusError):
                await ws.close(code=4403)
                return
            welcome = {
                "protocol_major": 1, "contract_revision": R4_PREVIEW_REVISION,
                "type": "welcome", "link_attempt_id": hello["link_attempt_id"],
                "server_id": server_id, "executor_id": executor_id,
                "connection_id": connection_id,
                "connection_generation": generation,
                "management_revision": info["management_revision"],
                "accepted_nxl": R4_PREVIEW_REVISION,
                "snapshot_format": info["executor_snapshot_format"],
                "control_capabilities": [cap for cap in ('connection_renewal_v1', 'heartbeat_ack_v1', 'connection_resume_v1',
                                                        'nexus-lease-denial-v1', 'nexus-session-release-v1', STARTUP_REFUSAL_REVISION, PREOPEN_REFUSAL_REVISION, 'nexus-event-artifacts-v1', 'nexus-launch-recovery-v1')
                                         if cap in hello['control_capabilities']],
            }
            if availability.enabled and CAPACITY_CONTRACT_REVISION in hello['control_capabilities']:
                welcome['control_capabilities'].append(CAPACITY_CONTRACT_REVISION)
                if (ws.app.state.deps.config.runtime_session_interaction_enabled
                        and ws.app.state.deps.config.feature_harness_integrations):
                    welcome['control_capabilities'].extend(
                        codec.revision for codec in (CLAUDE_OPERATION_STEER_CODEC, CLAUDE_OPERATION_INTERRUPT_CODEC)
                        if codec.revision in hello['control_capabilities'])
            if (ws.app.state.deps.config.runtime_session_interaction_enabled
                    and PRESENTATION_LINK_REVISION in hello['control_capabilities']):
                welcome['control_capabilities'].append(PRESENTATION_LINK_REVISION)
                if SAVED_CODEX_LINK_REVISION in hello['control_capabilities']:
                    welcome['control_capabilities'].append(SAVED_CODEX_LINK_REVISION)
                    if SAVED_CODEX_OPEN_REVISION in hello['control_capabilities']:
                        welcome['control_capabilities'].append(SAVED_CODEX_OPEN_REVISION)
            if (ws.app.state.deps.config.runtime_session_interaction_enabled
                    and ws.app.state.deps.config.feature_harness_integrations
                    and CLAUDE_PRESENTATION_LINK_REVISION in hello['control_capabilities']):
                welcome['control_capabilities'].append(CLAUDE_PRESENTATION_LINK_REVISION)
                saved_claude = (CLAUDE_SAVED_CONTEXT.link_revision, CLAUDE_SAVED_CONTEXT.open_revision)
                if set(saved_claude).issubset(hello['control_capabilities']):
                    welcome['control_capabilities'].extend(saved_claude)
            if (ws.app.state.deps.config.runtime_session_interaction_enabled
                    and ws.app.state.deps.config.feature_harness_integrations
                    and PI_PRESENTATION_LINK_REVISION in hello['control_capabilities']):
                welcome['control_capabilities'].append(PI_PRESENTATION_LINK_REVISION)
                saved_pi = (PI_SAVED_CONTEXT.link_revision, PI_SAVED_CONTEXT.open_revision)
                if set(saved_pi).issubset(hello['control_capabilities']):
                    welcome['control_capabilities'].extend(saved_pi)
                if (CAPACITY_CONTRACT_REVISION in welcome['control_capabilities']
                        and PI_RUN_CONTROL_REVISION in hello['control_capabilities']):
                    welcome['control_capabilities'].append(PI_RUN_CONTROL_REVISION)
                if (CAPACITY_CONTRACT_REVISION in welcome['control_capabilities']
                        and PI_LITERAL_INPUT_REVISION in hello['control_capabilities']):
                    welcome['control_capabilities'].append(PI_LITERAL_INPUT_REVISION)
            negotiated_capabilities = tuple(welcome['control_capabilities'])
            resumed = 'resume_connection_id' in hello
            if resume_supported:
                welcome['resumed'] = resumed
            await _send_text(encode_r4_frame(welcome).decode("utf-8"))

            codex_presentation = PRESENTATION_LINK_REVISION in negotiated_capabilities
            pi_presentation = PI_PRESENTATION_LINK_REVISION in negotiated_capabilities
            claude_presentation = CLAUDE_PRESENTATION_LINK_REVISION in negotiated_capabilities
            if codex_presentation or pi_presentation or claude_presentation:
                async def send_presentation(raw):
                    await anyio.to_thread.run_sync(_verify)
                    await _send_text(raw)

                presentation = PresentationLink(_channel(), send_presentation,
                                                codex_enabled=codex_presentation, pi_enabled=pi_presentation,
                                                claude_enabled=claude_presentation)
                prior = presentations.get(presentation_key)
                if prior is not None:
                    prior.disconnect()
                presentations[presentation_key] = presentation

            if CAPACITY_CONTRACT_REVISION in welcome['control_capabilities']:
                from ....adapters.outbound.execution.capacity_link import CapacityLinkClient
                from ....adapters.outbound.sqlite.execution_capacity_authority import SqliteExecutionCapacityAuthority
                capacity_channel = _channel()
                authority = SqliteExecutionCapacityAuthority(factory=factory, channel=capacity_channel,
                    fresh_publications=ws.app.state.inventory_fresh_publications)
                async def verify_capacity(request, *, action):
                    await anyio.to_thread.run_sync(_verify)
                    reason = await authority.check_capacity_scope(request, action=action)
                    if reason != 'AVAILABLE':
                        raise CoreError(reason, 'capacity_link_authority')
                capacity_client = CapacityLinkClient(channel=capacity_channel, send=_send_text,
                    verify=verify_capacity, capabilities=welcome['control_capabilities'])
                capacity_host = availability.register(capacity_channel, capacity_client)

            from ....application.execution_reconciliation import ExecutionReconciliation
            preopen_recovery = None
            if PREOPEN_REFUSAL_REVISION in negotiated_capabilities:
                from ....application.execution_preopen_recovery import ExecutionPreopenRecovery
                from ....adapters.outbound.sqlite.execution_preopen_recovery import SqlitePreopenRecoveryRepository
                preopen_recovery = ExecutionPreopenRecovery(SqlitePreopenRecoveryRepository())
            reconciliation = ExecutionReconciliation(factory,
                _channel(),
                containment=leases.access.session_containment, preopen_recovery=preopen_recovery,
                launch_recovery='nexus-launch-recovery-v1' in negotiated_capabilities)
            pending_reconcile: dict | None = None

            async def _request_reconcile():
                nonlocal pending_reconcile
                try:
                    pending_reconcile = await anyio.to_thread.run_sync(reconciliation.request)
                except Exception as error:
                    # Storage failure is never represented as an empty report.
                    logging.getLogger(__name__).warning(
                        'R4 reconciliation request unavailable: executor=%s type=%s code=%s stage=%s',
                        executor_id, type(error).__name__, getattr(error, 'code', None),
                        getattr(error, 'stage', None))
                    return
                await _send_text(encode_r4_frame(pending_reconcile).decode("utf-8"))

            def _wake_deliveries():
                dispatcher = getattr(ws.app.state.deps, 'runtime_dispatcher', None)
                if dispatcher is not None:
                    dispatcher.wake()

            if resumed:
                # Same authenticated socket owner and still-current proofs. No
                # new session generation, native replay, or fabricated lease.
                pump = ExecutionDispatchPump(factory=factory,
                    channel=_channel(),
                    access=leases.access, fresh_publications=ws.app.state.inventory_fresh_publications,
                    send=_send_operation, send_lock=send_lock, verify_link=_verify,
                    close_link=_close_dispatch_link,
                    wake_deliveries=_wake_deliveries,
                    resolve_native_input=ws.app.state.deps.native_decisions.inputs.resolve,
                    **getattr(ws.app.state, 'session_input_dispatch_options', {}))
                pump.start()
            else:
                await anyio.to_thread.run_sync(lambda: recover_fenced_reservations(
                    factory, channel=_channel()))
                await _request_reconcile()
            renewal_replies = {}
            while True:
                raw = await asyncio.wait_for(ws.receive_text(), timeout=30)
                if len(raw.encode("utf-8")) > MAX_FRAME_BYTES:
                    await ws.close(code=4409)
                    break
                frame = decode_control_frame(raw.encode("utf-8"), capabilities=welcome['control_capabilities'])
                if frame['type'] in (PRESENTATION_RESULT, PI_PRESENTATION_RESULT, CLAUDE_PRESENTATION_RESULT,
                                     *SAVED_CONTEXT_RESULTS):
                    if presentation is None or presentations.get(presentation_key) is not presentation:
                        raise CoreError('STALE_GENERATION', 'presentation_link')
                    try:
                        await anyio.to_thread.run_sync(_verify)
                    except OktoNexusError:
                        await ws.close(code=4403)
                        break
                    presentation.accept_result(frame)
                    continue
                if frame['type'] == 'event.artifact.put':
                    from nexus_connector_core.event_artifacts import encode_event_artifact, artifact_ack
                    def _store_event_artifact():
                        _verify()
                        return factory.event_artifacts.receive(frame,channel=_channel())
                    try:
                        ack = await anyio.to_thread.run_sync(_store_event_artifact)
                    except OktoNexusError as error:
                        if error.code not in ('QUOTA_EXCEEDED','DB_ERROR'):
                            await ws.close(code=4403)
                            break
                        ack = dict(artifact_ack(frame),type='event.artifact.rejected',
                                   code='QUOTA_EXCEEDED' if error.code=='QUOTA_EXCEEDED' else 'ARTIFACT_STORAGE_UNAVAILABLE')
                    except (ValueError, CoreError):
                        await ws.close(code=4403)
                        break
                    except (OSError, sqlite3.DatabaseError):
                        ack = dict(artifact_ack(frame),type='event.artifact.rejected',code='ARTIFACT_STORAGE_UNAVAILABLE')
                    await _send_text(encode_event_artifact(ack).decode('utf-8'))
                    continue
                if frame['type'] == 'session.release':
                    if any(frame[k] != welcome[k] for k in
                            ('server_id','executor_id','connection_id','connection_generation')):
                        await ws.close(code=4406)
                        break
                    try:
                        await anyio.to_thread.run_sync(_verify)
                    except OktoNexusError:
                        await ws.close(code=4403)
                        break
                    await session_releases.submit(frame)
                    continue
                if frame['type'] == 'startup.refuse':
                    if any(frame[k] != welcome[k] for k in
                            ('server_id','executor_id','connection_id','connection_generation')):
                        await ws.close(code=4406)
                        break
                    try:
                        await anyio.to_thread.run_sync(_verify)
                    except OktoNexusError:
                        await ws.close(code=4403)
                        break
                    await startup_refusals.submit(frame)
                    continue
                if frame['type'] in ('capacity.result', 'capacity.changed', 'capacity.dispatch_state'):
                    if capacity_client is None or any(frame[k] != welcome[k] for k in (
                            'server_id', 'executor_id', 'connection_id', 'connection_generation')):
                        raise CoreError('SCOPE_MISMATCH', 'capacity_link')
                    def verify_capacity_source():
                        _verify()
                        from ....adapters.outbound.sqlite.execution_leases import SqliteExecutionLeaseRepository
                        from ....application.execution_leases import require_execution_lane
                        with factory.unit_of_work(write=False) as unit:
                            if not SqliteExecutionLeaseRepository().current_channel(unit, capacity_channel):
                                raise CoreError('STALE_GENERATION', 'capacity_link')
                            if frame['type'] == 'capacity.changed':
                                lane = unit.connection.execute('SELECT * FROM execution_control_lanes '
                                    'WHERE server_id=? AND executor_id=? AND binding_id=?',
                                    (server_id, executor_id, frame['binding_id'])).fetchone()
                                if lane is None:
                                    raise CoreError('NOT_AUTHORIZED', 'capacity_observation')
                                require_execution_lane(unit, scope=dict(lane), channel=capacity_channel,
                                                       now=datetime.now(timezone.utc))
                    try:
                        await anyio.to_thread.run_sync(verify_capacity_source)
                    except (OktoNexusError, sqlite3.DatabaseError) as error:
                        await ws.close(code=1011 if isinstance(error, sqlite3.DatabaseError) else 4403)
                        break
                    if frame['type'] == 'capacity.dispatch_state':
                        from ....adapters.outbound.sqlite.execution_capacity_flow import record_capacity_dispatch_state
                        try:
                            await anyio.to_thread.run_sync(lambda: record_capacity_dispatch_state(
                                factory, channel=capacity_channel, frame=frame))
                        except (OktoNexusError, sqlite3.DatabaseError) as error:
                            await ws.close(code=1011 if isinstance(error, sqlite3.DatabaseError) else 4403)
                            break
                    elif frame['type'] == 'capacity.result':
                        capacity_client.accept_result(frame)
                    else:
                        availability.observe(capacity_host, binding_id=frame['binding_id'], boot_id=frame['boot_id'],
                            revision=frame['capacity_revision'], reason=frame['reason'], valid_for_ms=frame['valid_for_ms'])
                    continue
                if frame['type'] == 'connection.renew':
                    if ('connection_renewal_v1' not in welcome['control_capabilities'] or
                            any(frame[k] != welcome[k] for k in
                                ('server_id', 'executor_id', 'connection_id', 'connection_generation'))):
                        await ws.close(code=4406)
                        break
                    reply = renewal_replies.get(frame['request_id'])
                    if reply is None:
                        from ....application.execution_continuity import renew_connection
                        try:
                            renewed = await anyio.to_thread.run_sync(lambda: renew_connection(factory,
                                channel=_channel(), ticket=ticket))
                        except OktoNexusError:
                            await ws.close(code=4403, reason='authorization changed')
                            break
                        reply = dict(frame, type='connection.renewed', **renewed)
                        if len(renewal_replies) >= 256:
                            renewal_replies.pop(next(iter(renewal_replies)))
                        renewal_replies[frame['request_id']] = reply
                    await _send_text(encode_r4_frame(reply).decode('utf-8'))
                    continue
                if frame["type"] in {"lease.renew", "lease.applied"}:
                    source_verified = False
                    def _lease_transition():
                        nonlocal source_verified
                        _verify()  # Recheck the authenticated link credential.
                        source_verified = True
                        channel = _channel()
                        if frame["type"] == "lease.renew":
                            return leases.issue(frame, channel=channel)
                        leases.applied(frame, channel=channel)
                        return None
                    try:
                        granted = await anyio.to_thread.run_sync(_lease_transition)
                    except OktoNexusError:
                        from nexus_connector_core.lease_denial import (
                            LEASE_DENIAL_REVISION, lease_denial_frame, encode_lease_denial)
                        if source_verified and LEASE_DENIAL_REVISION in welcome['control_capabilities']:
                            if frame['type'] == 'lease.renew':
                                def _record_containment():
                                    _verify()
                                    return leases.access.session_containment.denied(frame,
                                        channel=_channel())
                                await anyio.to_thread.run_sync(_record_containment)
                                await _send_text(encode_lease_denial(lease_denial_frame(frame)).decode('utf-8'))
                            # lease.applied has no response. The request replay
                            # used as the ordered commit barrier revalidates the
                            # same authority and returns a correlated denial.
                            # Never turn this into a successful application ACK.
                            continue
                        await _send_text(encode_r4_frame({
                            "protocol_major": 1, "contract_revision": R4_PREVIEW_REVISION,
                            "type": "error", "server_id": server_id, "executor_id": executor_id,
                            "connection_id": connection_id, "connection_generation": generation,
                            "code": "LEASE_REVALIDATION_REQUIRED", "stage": frame["type"],
                            "possible_effect": False, "retry_safe": False,
                        }).decode("utf-8"))
                        continue
                    if granted is not None:
                        await _send_text(encode_r4_frame(granted).decode("utf-8"))
                    continue
                if frame["type"] == "event.batch":
                    from ....application.execution_events import commit_execution_events
                    def _commit_events():
                        _verify()
                        return commit_execution_events(factory,
                            channel=ExecutionChannel(server_id,executor_id,connection_id,generation),frame=frame,
                            approvals=ws.app.state.deps.approvals)
                    try:
                        ack = await anyio.to_thread.run_sync(_commit_events)
                    except OktoNexusError:
                        await ws.close(code=4403)
                        break
                    except sqlite3.DatabaseError:
                        await ws.close(code=1011)
                        break
                    if ack is not None:
                        dispatcher = getattr(ws.app.state.deps, "runtime_dispatcher", None)
                        if dispatcher is not None:
                            dispatcher.wake()
                        await _send_text(encode_r4_frame(ack).decode("utf-8"))
                    continue
                if frame["type"] == "reconcile.report":
                    if (pending_reconcile is None or any(
                            frame[field] != pending_reconcile[field]
                            for field in ("reconcile_id", "connection_id",
                                          "connection_generation", "server_id",
                                          "executor_id", "cursor"))):
                        await ws.close(code=4406)
                        break
                    def _accept_reconcile():
                        _verify()
                        return reconciliation.accept(frame)
                    accepted = await anyio.to_thread.run_sync(_accept_reconcile)
                    pending_reconcile = None
                    await _send_text(encode_r4_frame(accepted).decode("utf-8"))
                    if not accepted["recovery_remaining"] and pump is None:
                        pump = ExecutionDispatchPump(
                            factory=factory,
                            channel=_channel(),
                            access=leases.access,
                            fresh_publications=ws.app.state.inventory_fresh_publications,
                            send=_send_operation, send_lock=send_lock,
                            verify_link=_verify, close_link=_close_dispatch_link,
                            wake_deliveries=_wake_deliveries,
                            resolve_native_input=ws.app.state.deps.native_decisions.inputs.resolve,
                            **getattr(ws.app.state, 'session_input_dispatch_options', {}))
                        pump.start()
                    continue
                if frame["type"] == "error" and (
                        frame["stage"] == "reconcile.report" and
                        frame["server_id"] == server_id and
                        frame["executor_id"] == executor_id and
                        frame["connection_id"] == connection_id and
                        frame["connection_generation"] == generation):
                    def _retry_reconcile():
                        _verify()
                        reconciliation.retry()
                    await anyio.to_thread.run_sync(_retry_reconcile)
                    pending_reconcile = None
                    continue
                if frame["type"] == "binding.attach":
                    try:
                        # The commit makes waiting work ready to send. The lock
                        # keeps that work behind the reply on the wire.
                        async with send_lock:
                            expires_in = await anyio.to_thread.run_sync(
                                _admit_attach, frame)
                            await _send_operation({
                                "protocol_major": 1,
                                "contract_revision": R4_PREVIEW_REVISION,
                                "type": "binding.attached",
                                "attach_request_id": frame["attach_request_id"],
                                "server_id": server_id, "executor_id": executor_id,
                                "connection_id": connection_id,
                                "connection_generation": generation,
                                "binding_id": frame["binding_id"],
                                "agent_id": frame["agent_id"],
                                "credential_epoch": frame["credential_epoch"],
                                "authorization_revision":
                                frame["authorization_revision"],
                                "configuration_revision":
                                frame["configuration_revision"],
                                "expires_in": expires_in,
                            })
                    except (OktoNexusError, ValueError) as error:
                        logging.getLogger(__name__).warning(
                            'Binding attach rejected: executor=%s binding=%s generation=%s code=%s reason=%s',
                            executor_id, frame['binding_id'], generation,
                            getattr(error, 'code', 'ATTACH_DENIED'),
                            str(error) if isinstance(error, ValueError) and str(error) in {
                                'attach scope changed', 'attach authority changed',
                                'attach configuration changed', 'attach authority unavailable',
                                'attach attempt changed'} else 'ticket_authority')
                        await _send_text(encode_r4_frame({
                            "protocol_major": 1,
                            "contract_revision": R4_PREVIEW_REVISION,
                            "type": "error", "server_id": server_id,
                            "executor_id": executor_id,
                            "connection_id": connection_id,
                            "connection_generation": generation,
                            "code": "ATTACH_DENIED", "stage": "binding.attach",
                            "possible_effect": False, "retry_safe": False,
                        }).decode("utf-8"))
                    continue
                if (frame["type"] != "heartbeat" or
                        frame["server_id"] != server_id or
                        frame["executor_id"] != executor_id or
                        frame["connection_id"] != connection_id or
                        frame["connection_generation"] != generation):
                    await ws.close(code=4406)
                    break

                def _touch():
                    with factory.unit_of_work() as uow:
                        return uow.connection.execute(
                            "UPDATE execution_executors SET "
                            "last_seen_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                            "WHERE server_id=? AND executor_id=? AND "
                            "owner_instance_id=? AND generation=? AND "
                            "control_state IN ('RECOVERING','CONTROL_READY')",
                            (server_id, executor_id,
                             connection_id, generation),
                        ).rowcount

                try:
                    touched = await anyio.to_thread.run_sync(_touch)
                except (OktoNexusError, sqlite3.DatabaseError) as error:
                    # A heartbeat is not authority to continue through an
                    # unavailable store. Close explicitly before owner cleanup;
                    # do not expose storage diagnostics or retry the frame.
                    storage_failure = (isinstance(error, sqlite3.DatabaseError)
                                       or error.code == "DB_ERROR")
                    await ws.close(code=1011 if storage_failure else 4403)
                    break
                if touched != 1:
                    await ws.close(code=4403)
                    break
                if 'heartbeat_ack_v1' in welcome['control_capabilities']:
                    await _send_text(encode_r4_frame(frame).decode('utf-8'))
                if pending_reconcile is None:
                    with factory.unit_of_work(write=False) as uow:
                        state = uow.connection.execute(
                            "SELECT control_state FROM execution_executors "
                            "WHERE server_id=? AND executor_id=? AND "
                            "owner_instance_id=? AND generation=?",
                            (server_id, executor_id, connection_id,
                             generation),
                        ).fetchone()
                    if state is not None and state["control_state"] == "RECOVERING":
                        await _request_reconcile()
        except WebSocketDisconnect as error:
            # ASGI can report an aborted transport with no close status (1005).
            resumable_disconnect = resume_supported and error.code in (1000, 1001, 1005, 1006)
        except asyncio.TimeoutError:
            resumable_disconnect = resume_supported
        except (CoreError, UnicodeError, ValueError, RecursionError) as error:
            logging.getLogger(__name__).warning(
                'R4 control protocol rejected: executor=%s type=%s code=%s stage=%s location=%s',
                executor_id, type(error).__name__, getattr(error, 'code', None),
                getattr(error, 'stage', None),
                ' > '.join(f'{frame.name}:{frame.lineno}' for frame in traceback.extract_tb(error.__traceback__)))
            await ws.close(code=4406)
        finally:
            if presentation is not None:
                presentation.disconnect()
                if presentations.get(presentation_key) is presentation:
                    del presentations[presentation_key]
            with anyio.CancelScope(shield=True):
                await session_releases.stop()
                await startup_refusals.stop()
            if capacity_host is not None:
                availability.unregister(capacity_host)
                capacity_client.disconnect()
            # Drain the owned database/send producer before releasing the
            # connection identity. AnyIO cancellation must not orphan it.
            if pump is not None:
                with anyio.CancelScope(shield=True):
                    await pump.stop()
            if capacity_client is not None:
                with anyio.CancelScope(shield=True):
                    await capacity_client.aclose()
            if connection_id is not None and generation is not None:
                def _release():
                    with factory.unit_of_work() as uow:
                        conn = uow.connection
                        retained = False
                        if resumable_disconnect:
                            # Record the exact resume proof before clearing the owner, in the same transaction.
                            retained = conn.execute("""
                                INSERT OR REPLACE INTO execution_connection_resumes(
                                    server_id,executor_id,connection_id,connection_generation,ticket_id,expires_at)
                                SELECT e.server_id,e.executor_id,e.owner_instance_id,e.generation,t.ticket_id,?
                                FROM execution_executors e
                                JOIN execution_link_tickets t ON t.server_id=e.server_id AND t.executor_id=e.executor_id
                                    AND t.bound_connection_id=e.owner_instance_id AND t.ticket_id=?
                                JOIN execution_agent_revisions a ON a.server_id=t.server_id AND a.agent_id=t.agent_id
                                WHERE e.server_id=? AND e.executor_id=? AND e.owner_instance_id=? AND e.generation=?
                                  AND e.control_state='CONTROL_READY' AND e.revoked_at IS NULL AND t.revoked_at IS NULL
                                  AND julianday(t.expires_at)>julianday('now') AND t.credential_epoch=a.credential_epoch
                                  AND t.authorization_revision=a.authorization_revision
                                """, ((datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat(), bootstrap_ticket_id,
                                      server_id, executor_id, connection_id, generation)).rowcount == 1
                        conn.execute(
                            "UPDATE execution_executors SET control_state='DISCONNECTED',"
                            "owner_instance_id=NULL WHERE server_id=? "
                            "AND executor_id=? AND owner_instance_id=? "
                            "AND generation=?",
                            (server_id, executor_id, connection_id,
                            generation),
                        )
                        if retained:
                            return
                        # Once a non-resumable owner leaves, a pending
                        # bootstrap replaces its proof as it would offline.
                        conn.execute(
                            "UPDATE execution_link_tickets AS active SET "
                            "revoked_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') "
                            "WHERE active.ticket_id=? AND active.bound_connection_id=? "
                            "AND active.revoked_at IS NULL AND EXISTS ("
                            "SELECT 1 FROM execution_link_tickets AS pending "
                            "WHERE pending.server_id=active.server_id AND pending.executor_id=active.executor_id "
                            "AND pending.agent_id=active.agent_id AND pending.audience=active.audience "
                            "AND pending.binding_id IS NULL AND pending.bound_connection_id IS NULL "
                            "AND pending.revoked_at IS NULL)",
                            (bootstrap_ticket_id, connection_id),
                        )
                        conn.execute(
                            "UPDATE execution_control_lanes SET state='DISCONNECTED' "
                            "WHERE server_id=? AND executor_id=? AND "
                            "connection_id=? AND connection_generation=?",
                            (server_id, executor_id, connection_id, generation),
                        )
                        conn.execute(
                            "UPDATE execution_link_tickets SET "
                            "bound_connection_id=NULL WHERE server_id=? "
                            "AND executor_id=? AND bound_connection_id=?",
                            (server_id, executor_id, connection_id),
                        )

                # Socket cancellation cannot abandon the durable owner release
                # after the retained dispatch producer has finished draining.
                with anyio.CancelScope(shield=True):
                    await anyio.to_thread.run_sync(_release)

    return router
