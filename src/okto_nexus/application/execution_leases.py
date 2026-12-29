"""Canonical grant evaluation and durable, correlated R4 lease application."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import hashlib
import json
import secrets

from nexus_connector_core import R4_PREVIEW_REVISION, decode_r4_frame, encode_r4_frame
from nexus_connector_core.protocol import canonical_json

from ..adapters.outbound.sqlite.execution_agent_revisions import current_agent_revisions
from ..adapters.outbound.sqlite.execution_leases import SqliteExecutionLeaseRepository
from ..domain.runtime_context import RuntimeRequestContext
from ..errors import ErrorCode, OktoNexusError
from .execution_binding_proposals import _agent_guard
from .executor_inventory import load_current_executor_inventory


# Canonical delegation verbs retain their existing semantics. Native response
# verbs below allow transport only; their dispatch additionally requires the
# committed operator decision, original request, and current operator proof.
_ACTIONS = {'open': 'runtime.open', 'send': 'turn.submit', 'steer': 'turn.steer',
            'interrupt': 'turn.interrupt', 'close': 'runtime.close'}


@dataclass(frozen=True, slots=True)
class ExecutionChannel:
    """Host-authenticated source; never constructed from a received frame."""
    server_id: str
    executor_id: str
    connection_id: str
    connection_generation: int
    control_capabilities: tuple[str, ...] = ()

    @property
    def supports_work_containment(self):
        from nexus_connector_core.lease_denial import LEASE_DENIAL_REVISION
        from nexus_connector_core.session_release import SESSION_RELEASE_REVISION
        return {LEASE_DENIAL_REVISION, SESSION_RELEASE_REVISION} <= set(self.control_capabilities)

    def identity(self):
        """Wire identity only; negotiated host capabilities are not frame fields."""
        return {key: getattr(self, key) for key in
                ('server_id', 'executor_id', 'connection_id', 'connection_generation')}


def _conflict(message, reason=None):
    return OktoNexusError(ErrorCode.CONFLICT, message, {'reason': reason} if reason else {})


def _stamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def require_applied_dispatch_lease(lease, *, scope, owner, action, now,
                                   operator_containment=False, containment=False):
    """Require the exact currently applied lease without spending its grant."""
    states = ('ACTIVE', 'REVOKED') if operator_containment else ('ACTIVE',)
    if (lease is None or lease['status'] not in states or action not in json.loads(lease['allowed_actions_json'])
            or lease['applied_at'] is None or lease['scope_json'] is None or json.loads(lease['scope_json']) != scope
            or lease['connection_id'] != owner['owner_instance_id'] or lease['connection_generation'] != owner['generation']
            or lease['authorization_revision'] != scope['authorization_revision']
            or lease['configuration_revision'] != scope['configuration_revision']
            or lease['credential_epoch'] != scope['credential_epoch']
            or lease['owner_generation'] != scope['session_owner_generation']
            or (not containment and _stamp(lease['valid_until_server']) <= now)):
        raise _conflict('An applied dispatch lease is required.')


def require_execution_lane(uow, *, scope, channel, now, operator_containment=False):
    """Revalidate the binding ticket inside the effect authorization transaction."""
    lane = SqliteExecutionLeaseRepository().lane(uow, scope)
    # Revision changes retire productive lane admission. A separately
    # authenticated operator can still stop its exact applied session while
    # the same host connection and unrevoked ticket remain bound.
    from .execution_native_facts import require_lane_facts
    return require_lane_facts(scope=scope, lane=lane, connection_id=channel.connection_id,
        connection_generation=channel.connection_generation, now=now, operator_containment=operator_containment)


class ExecutionLeaseService:
    def __init__(self, *, factory, access, fresh_publications, max_duration_ms=120000):
        if type(max_duration_ms) is not int or not 1000 <= max_duration_ms <= 120000:
            raise ValueError('The lease duration must be between 1000 and 120000 milliseconds.')
        self.factory, self.access = factory, access
        self.fresh_publications = fresh_publications
        self.max_duration_ms = max_duration_ms
        self.repo = SqliteExecutionLeaseRepository()

    def _parse(self, frame, kind, channel):
        frame = decode_r4_frame(encode_r4_frame(frame))
        if frame['type'] != kind or not isinstance(channel, ExecutionChannel):
            raise _conflict('Invalid lease frame or source channel.')
        scope = frame['scope']
        if (scope['server_id'] != channel.server_id or scope['executor_id'] != channel.executor_id or
                frame['connection_id'] != channel.connection_id or
                frame['connection_generation'] != channel.connection_generation):
            raise _conflict('The lease source channel changed.')
        # Refresh derived revisions before the short issuance transaction.
        server_id, revisions, _ = current_agent_revisions(self.factory, agent_id=scope['agent_id'])
        if (server_id != channel.server_id or
                (revisions.authorization, revisions.configuration, revisions.credential_epoch) !=
                (scope['authorization_revision'], scope['configuration_revision'], scope['credential_epoch'])):
            raise _conflict('The lease authority changed.', 'AGENT_AUTHORITY_CHANGED')
        return frame

    def _authority(self, uow, scope, grant_id, channel, now, *, issued_renewal=None):
        containment = getattr(self.access, 'session_containment', None)
        if containment is not None:
            containment.require_not_pending(uow, scope)
        from .execution_agent_recovery import require_agent_ready
        require_agent_ready(uow.connection, scope['server_id'], scope['executor_id'], scope['agent_id'])
        row = self.repo.authority(uow, scope)
        if (row is None or not row['is_active'] or not row['api_key_hash'] or
                row['agent_id'] != scope['agent_id'] or row['subject_agent_id'] != scope['agent_id'] or
                row['binding_id'] != scope['binding_id'] or row['workspace_id'] != scope['workspace_id'] or
                row['workspace_binding_id'] != scope['workspace_binding_id'] or
                row['binding_workspace_binding_id'] != scope['workspace_binding_id'] or
                row['realization_workspace_binding_id'] != scope['workspace_binding_id'] or
                row['owner_generation'] != scope['session_owner_generation'] or
                row['binding_revision'] != scope['binding_revision'] or
                row['protocol'] != 'nxl-r4' or row['activation_state'] != 'approved' or not row['enabled'] or
                row['health'] == 'quarantined' or row['workspace_status'] != 'READY' or
                row['realization_status'] != 'READY' or row['realization_revision'] != row['current_realization_revision'] or
                row['revoked_at'] is not None or row['control_state'] != 'CONTROL_READY' or
                row['generation'] != channel.connection_generation or row['owner_instance_id'] != channel.connection_id or
                row['lifecycle_state'] not in ('OPEN_PENDING', 'READY') or
                row['admission_state'] not in ('ACCEPTED', 'DISPATCH_PENDING', 'DISPATCHED', 'RESOLVED_TERMINAL') or
                json.loads(row['expected_revisions_json']) != scope):
            raise _conflict('The admitted session authority is no longer current.')
        if not row['source_guard_digest'] or row['source_guard_digest'] != _agent_guard(uow.connection, scope['agent_id']):
            raise _conflict('The admitted session authority is no longer current.', 'AGENT_AUTHORITY_CHANGED')
        from .execution_operator_authority import require_recorded_operator
        require_recorded_operator(uow, actor=row['actor_agent_id'], subject=scope['agent_id'],
                                  guard=row['actor_guard_digest'], access=self.access)
        source = self.repo.source_grant(uow, grant_id)
        if row['dispatch_grant_id'] is not None and row['dispatch_grant_id'] != grant_id:
            raise _conflict('The lease grant does not match the dispatched operation.')
        if (source is None or source['revoked_at'] is not None or (not source['no_expiry'] and _stamp(source['expires_at']) <= now) or
                source['actor_agent_id'] != scope['agent_id'] or source['represented_agent_id'] != scope['agent_id'] or
                source['endpoint_id'] != row['endpoint_id'] or source['workspace_id'] != scope['workspace_id'] or
                source['credential_binding'] != row['api_key_hash']):
            raise _conflict('A current canonical execution grant is required.')
        expires = (now + timedelta(milliseconds=self.max_duration_ms)
                   if source['no_expiry'] else _stamp(source['expires_at']))
        if row["lifecycle_state"] == "OPEN_PENDING":
            from .execution_domain_delivery import require_domain_delivery
            require_domain_delivery(uow, access=self.access, server_id=scope["server_id"],
                executor_id=scope["executor_id"], operation_id=row["open_operation_id"])
        work_authority = getattr(self.access, 'work_lease_authority', None)
        # Old peers cannot contain and report a scoped work refusal without
        # fencing their shared link. Only the authenticated handshake can enable
        # this additional check; capabilities in a lease request have no authority.
        if (row['kind'] == 'embedded' or channel.supports_work_containment) and work_authority is not None:
            work_authority.require(uow, scope, now=now.timestamp())
        if row["boot_authority_json"] is not None and row["lifecycle_state"] == "OPEN_PENDING":
            from .execution_boot_authority import require_boot_authority
            require_boot_authority(uow, access=self.access, agent_id=scope["agent_id"],
                endpoint_id=row["endpoint_id"], proof=json.loads(row["boot_authority_json"]))
        if row["connection_key_id"] is not None:
            from .execution_connection_keys import require_connection_key
            key = require_connection_key(uow, access=self.access,
                agent_id=scope["agent_id"], endpoint_id=row["endpoint_id"],
                key_id=row["connection_key_id"])
            if key["source_grant_id"] is not None and key["source_grant_id"] != grant_id:
                raise _conflict('The opening connection grant changed.')
            if key["expires_at"] is not None:
                expires = min(expires, _stamp(key["expires_at"]))
        if row['kind'] == 'remote':
            expires = min(expires, require_execution_lane(uow, scope=scope, channel=channel, now=now))
        if expires <= now:
            raise _conflict('The lease authority has expired.')
        inventory = self.repo.inventory(uow, scope)
        fresh = self.fresh_publications.get((scope['server_id'], scope['executor_id']))
        from .execution_inventory_revalidation import accepts_binding
        from .execution_inventory_freshness import inventory_is_fresh
        if (inventory is None or fresh is None or fresh[0] != inventory['publication_sequence'] or
                not accepts_binding(uow.connection, row, inventory['inventory_revision'], scope['server_id'], scope['executor_id']) or
                not inventory_is_fresh(inventory, fresh, row['adapter_id'])):
            raise _conflict('The lease inventory is no longer fresh.')
        snapshot = load_current_executor_inventory(inventory['canonical_projection'])
        if not any(item['candidate_ref'] == row['candidate_ref'] and item['adapter_id'] == row['adapter_id']
                   for item in snapshot['evidence']):
            raise _conflict('The lease candidate changed.')
        # The lane has authenticated the current agent epoch. The canonical
        # access service still verifies credential binding, delegation, policy,
        # profile and endpoint for each granted action inside this transaction.
        context = RuntimeRequestContext(
            scope['agent_id'], 'agent_key', execution_grant_id=grant_id,
            credential_binding=row['api_key_hash'], represented_agent_id=scope['agent_id'],
            workspace_id=scope['workspace_id'], endpoint_id=row['endpoint_id'])
        semantic = json.loads(row['semantic_payload'])
        if semantic['action'] != 'runtime.open':
            raise _conflict('The session has no canonical opening operation.')
        from .runtime_requirements import profile_action_allowed
        profile = self.access.endpoints.profile(uow, row['profile_id']) if row['profile_id'] else None
        existing = self.repo.effective(uow, scope)
        applied = bool(existing is not None and existing['status'] == 'ACTIVE'
            and existing['applied_at'] is not None and existing['grant_id'] == grant_id
            and existing['scope_json'] and json.loads(existing['scope_json']) == scope
            and existing['connection_id'] == channel.connection_id
            and existing['connection_generation'] == channel.connection_generation)
        # An exact renewal already committed may have reached the peer before
        # the previous lease expired. Replaying that grant or accepting its ACK
        # reconciles existing authority; it cannot create a new lease request.
        reconciling = bool(applied and issued_renewal is not None
            and issued_renewal['status'] == 'ISSUED'
            and issued_renewal['lease_serial'] == existing['lease_serial'] + 1
            and json.loads(issued_renewal['request_json']).get('purpose') == 'renew'
            and all(issued_renewal[key] == existing[key] for key in (
                'scope_json', 'connection_id', 'connection_generation', 'grant_id',
                'source_grant_revision', 'allowed_actions_json'))
            and _stamp(issued_renewal['valid_until_server']) > now)
        continuing = applied and (_stamp(existing['valid_until_server']) > now or reconciling)
        if not continuing:
            self.access.require_admission('runtime.open')
        actions = []
        for action in json.loads(source['actions']):
            if action not in _ACTIONS:
                continue
            if profile is not None and not profile_action_allowed(profile['config'], action):
                continue
            self.access.authorize(
                context, action=action, endpoint_id=row['endpoint_id'],
                represented_agent_id=scope['agent_id'], workspace_id=scope['workspace_id'],
                substrate='attach' if semantic['payload']['mode'] == 'attach' else 'managed',
                uow=uow, audit=False, check_budget=False,
                _continuation_action='lease.renew' if continuing else None)
            actions.append(_ACTIONS[action])
        native_inputs_allowed = profile is not None and 'approvals' not in profile['config'].get('disabled_capabilities', ())
        if (self.access.config.feature_hitl and native_inputs_allowed and 'turn.submit' in actions and
                row['adapter_id'] in {'codex_app_server', 'claude_stream', 'pi_rpc'}):
            actions.extend(('approval.decide', 'input.provide'))
        if row['lifecycle_state'] == 'OPEN_PENDING' and 'runtime.open' not in actions:
            raise _conflict('The canonical grant does not authorize opening this session.')
        return row, source, sorted(set(actions)), expires

    def issue(self, request, *, channel: ExecutionChannel):
        request = self._parse(request, 'lease.renew', channel)
        scope = request['scope']
        digest = hashlib.sha256(canonical_json(request)).hexdigest()
        with self.factory.unit_of_work() as uow:
            now = _stamp(self.access.clock.now_iso())
            latest = self.repo.latest(uow, scope)
            prior = self.repo.request(uow, scope, request['request_id'])
            recovery = (prior if prior is not None and prior['request_digest'] == digest
                        and latest['lease_serial'] == prior['lease_serial'] else None)
            authority, source, actions, expires = self._authority(
                uow, scope, request['grant_id'], channel, now, issued_renewal=recovery)
            if prior is not None:
                if (prior['request_digest'] != digest or prior['status'] not in ('ISSUED','ACTIVE') or
                        latest['lease_serial'] != prior['lease_serial'] or
                        prior['source_grant_revision'] != source['revision'] or
                        json.loads(prior['allowed_actions_json']) != actions or _stamp(prior['valid_until_server']) <= now):
                    raise _conflict('The lease request cannot be replayed.')
                return json.loads(prior['grant_json'])
            serial = latest['lease_serial'] if latest is not None else 0
            if request['expected_lease_serial'] != serial:
                raise _conflict('The expected lease serial changed.')
            if latest is None:
                if request['purpose'] != 'initial' or authority['lifecycle_state'] != 'OPEN_PENDING':
                    raise _conflict('An initial opening lease is required.')
                if authority['dispatch_phase'] == 'OPEN_AUTHORIZED_PENDING_LEASE' and (
                        authority['dispatch_connection_id'] != channel.connection_id or
                        authority['dispatch_connection_generation'] != channel.connection_generation):
                    raise _conflict('The opening bootstrap belongs to a different connection.')
            else:
                if (latest['grant_id'] != request['grant_id'] or not latest['scope_json'] or
                        json.loads(latest['scope_json']) != scope or latest['status'] == 'REVOKED' or
                        _stamp(latest['valid_until_server']) <= now):
                    raise _conflict('The previous lease requires reconciliation.')
                if request['purpose'] == 'renew':
                    if (latest['status'] != 'ACTIVE' or latest['connection_id'] != channel.connection_id or
                            latest['connection_generation'] != channel.connection_generation):
                        raise _conflict('The previous lease is not applied on this connection.')
                elif request['purpose'] == 'reconnect':
                    if latest['applied_at'] is None:
                        raise _conflict('An unapplied lease requires reconciliation before reconnect.')
                    if (latest['status'] != 'SUPERSEDED' or
                            channel.connection_generation <= latest['connection_generation']):
                        raise _conflict('The reconnect generation has not advanced.')
                else:
                    raise _conflict('The session already has a lease history.')
            duration = min(self.max_duration_ms, int((expires - now).total_seconds() * 1000))
            if duration < 1000:
                raise _conflict('The authority expires too soon to grant a lease.')
            frame = decode_r4_frame(encode_r4_frame(dict(
                protocol_major=1, contract_revision=R4_PREVIEW_REVISION,
                type='lease.granted', request_id=request['request_id'], grant_id=request['grant_id'],
                lease_id='lease_' + secrets.token_hex(16), lease_serial=serial + 1,
                scope=scope, allowed_actions=actions, valid_for_ms=duration)))
            self.repo.issue(uow, request, frame, digest=digest, source_revision=source['revision'],
                            now=now.isoformat(), expires=(now + timedelta(milliseconds=duration)).isoformat())
        return frame  # The transaction committed before the caller can ACK/send.

    def applied(self, acknowledgement, *, channel: ExecutionChannel):
        frame = self._parse(acknowledgement, 'lease.applied', channel)
        scope = frame['scope']
        with self.factory.unit_of_work() as uow:
            now = _stamp(self.access.clock.now_iso())
            row = self.repo.request(uow, scope, frame['request_id'])
            latest = self.repo.latest(uow, scope)
            if (row is None or row['scope_json'] is None or row['connection_id'] != channel.connection_id or
                    row['connection_generation'] != channel.connection_generation or
                    any(frame[k] != row[k] for k in ('lease_id','lease_serial','grant_id')) or
                    json.loads(row['scope_json']) != scope or latest['lease_serial'] != row['lease_serial']):
                raise _conflict('The lease application does not match the current grant.')
            revoked = frame['application_stage'] == 'REVOKED'
            if not self.repo.current_channel(uow, channel):
                raise _conflict('The lease application came from a superseded connection.')
            if revoked:
                # A revocation ACK can only tighten state, never restore it.
                self.repo.applied(uow, scope, serial=row['lease_serial'], now=now.isoformat(), revoked=True)
                return
            _, source, actions, _ = self._authority(
                uow, scope, frame['grant_id'], channel, now, issued_renewal=row)
            expected_stage = 'INSTALLED' if row['lease_serial'] == 1 else 'RENEWED'
            if (frame['application_stage'] != expected_stage or row['status'] not in ('ISSUED','ACTIVE') or
                    row['source_grant_revision'] != source['revision'] or
                    json.loads(row['allowed_actions_json']) != actions or _stamp(row['valid_until_server']) <= now):
                raise _conflict('The lease application is stale or revoked.')
            if row['status'] == 'ISSUED':
                if not self.repo.apply_open_bootstrap(uow, scope, row):
                    raise _conflict('The opening bootstrap changed before lease application.')
                self.repo.applied(uow, scope, serial=row['lease_serial'], now=now.isoformat())
