"""MCP inbound tools for the handoff lifecycle slice.

Registers eight tools on the FastMCP server, each returning the canonical
envelope (success ``{ok:true,data}`` / failure ``{ok:false,error}``) via
:func:`tool_envelope`, so no exception ever crosses the adapter boundary:

* ``handoff_create``         - create an OPEN handoff (direct targets must
  name a registered agent and land an inbox notification for it); optional
  ``acceptance_criteria``/``verify_by`` make it verification-first (I4);
  optional ``depends_on`` makes it a blocked DAG dependent (I5).
* ``handoff_list_available`` - expire leases then list claimable handoffs.
* ``handoff_claim``          - atomically claim an OPEN handoff.
* ``handoff_complete``       - owner completes a CLAIMED handoff (or parks it
  in VERIFYING when acceptance_criteria were set).
* ``handoff_verify``         - verifier-only pass/fail verdict on a VERIFYING
  handoff (pass -> COMPLETED, fail -> CLAIMED for rework).
* ``handoff_reject``         - owner / direct-target rejects a handoff.
* ``handoff_cancel``         - creator retracts an OPEN handoff.
* ``handoff_get``            - read one handoff by id (status/result/reason).

This module is the slice's composition root: it wires the concrete SQLite
repositories into ``deps.repos`` (only if not already provided) and constructs
the :class:`HandoffService`. It does NOT import the MCP SDK; the live server is
passed into :func:`register`, matching the ``register(server, deps)`` contract.
"""

from __future__ import annotations

import functools
from typing import Annotated, Any

import anyio.to_thread
from pydantic import Field

from okto_nexus.adapters.outbound.sqlite.approvals_repo import (
    SqliteApprovalRepo,
)
from okto_nexus.adapters.outbound.sqlite.governance_repo import (
    SqliteGovernanceRepo,
)
from okto_nexus.adapters.outbound.sqlite.handoff_repo import SqliteHandoffRepo
from okto_nexus.adapters.outbound.sqlite.policy_repo import (
    SqliteAgentPolicyBindingRepo,
    SqlitePolicyRepo,
)
from okto_nexus.adapters.outbound.sqlite.identity_repo import (
    SqliteAgentRepo,
    SqliteSessionRepo,
    SqliteWorkspaceRepo,
)
from okto_nexus.adapters.outbound.sqlite.messages_repo import (
    SqliteMessageDeliveryRepo,
    SqliteMessageRepo,
)
from okto_nexus.adapters.outbound.sqlite.capability_catalog_repo import (
    SqliteCapabilityCatalogRepo,
)
from okto_nexus.adapters.outbound.sqlite.tag_catalog_repo import (
    SqliteTagCatalogRepo,
)
from okto_nexus.application.approvals import ApprovalService
from okto_nexus.application.governance import GovernanceService
from okto_nexus.application.handoff import HandoffService
from okto_nexus.application.identity import SessionTrustGuard
from okto_nexus.domain.governance import ACTION_HANDOFF_CREATE
from okto_nexus.domain.runtime_context import RuntimeRequestContext
from ...http.identity_ctx import coordination_credential, get_authenticated_agent
from okto_nexus.envelope import (
    async_tool_envelope,
    require_json_object_param,
    tool_envelope,
)

from ._guardrails import build_guardrail_service

#: Reused parameter descriptions (kept DRY across the handoff tools).
#: House style (mirrors okto-pulse): enums as "one of: a, b, c (default: x)";
#: optionals marked "(optional)"/"(default: ...)"; cross-refs to sibling tools.
_P_ROOT = "Absolute project path, or bound workspace ID (managed session)."
_P_WSID = "Workspace ID (wsr_... for dashboard workspaces); use instead of project_root."
_P_FROM_AGENT = (
    "Your agent_id (the creator); recorded as the handoff's originator - the owner "
    "is whichever agent later claims it (handoff_claim), not necessarily you."
)
#: Compact routing-target cheat-sheet: every CLAIM-eligibility strategy SHAPE
#: stays inline (so a harness without resources can target correctly - S7); the
#: rules/examples live in okto-nexus://reference/target-grammar (shared with
#: message_create). For a handoff the target controls ELIGIBILITY TO CLAIM
#: (competing consumers: all eligible see it, the first to handoff_claim wins).
_P_TARGET_HANDOFF = (
    "Routing target as a raw JSON object - which agents may CLAIM this handoff "
    '(REQUIRED). strategy one of: direct {"strategy":"direct","agent_id":"<id>"}; '
    'capability {"strategy":"capability","capability":"<cap>"}; role '
    '{"strategy":"role","role":"<role>"}; tag {"strategy":"tag","selector":'
    '{"<key>":["<value>",...]}} (flat: AND across keys, OR within values) or '
    'rich [{"key":"<k>","operator":"In|NotIn|Exists|DoesNotExist","values":'
    '["<v>",...]}] (ANDed; CAUTION: NotIn/DoesNotExist also match agents '
    'MISSING the key); broadcast {"strategy":"broadcast"}; mixed '
    '{"strategy":"mixed","rules":[<sub-target>,...]}; direct_with_fallback '
    '{"strategy":"direct_with_fallback","agent_id":"<id>","fallback_after_seconds":<n>}. '
    "Competing-consumers: the first to handoff_claim wins. Hierarchy/catalog "
    "rules, examples, edge-cases: okto-nexus://reference/target-grammar."
)
_P_VISIBILITY = "Who may SEE the handoff (separate from who may CLAIM it = target). one of: public, eligible, private. REQUIRED (case-insensitive)."
_P_PAYLOAD = "Inline work content (optional; raw JSON object/array, string, or null - NOT JSON-encoded). Returned only to the claimant by handoff_claim / claimant handoff_get. For large content pass an artifact_id."
_P_TRACE = (
    "Trajectory trace_id to stamp on this handoff (optional; non-empty string, "
    "max 128 chars). Needs the feature_trace flag ON, else accepted and ignored; "
    "omitted = generate one."
)
_P_SESSION_OPT = "Session_id attributing this operation to a specific open session of yours (optional)."
#: INVARIANT: the sensitive handoff verbs (claim/complete/reject) share the
#: trust wording with message_create/inbox_* - one credential story bus-wide.
_P_SESSION_TRUST = (
    "Session from session_open; pass its secret in strict mode or for managed external attach work. Otherwise optional."
)
_P_SESSION_SECRET = "Secret of that session; required in strict mode and managed external attach work, validated whenever supplied."
_P_HANDOFF_AGENT = (
    "Your agent_id (the worker); scopes visibility/eligibility and ownership. REQUIRED."
)
_P_HANDOFF_ID = "The handoff_id to act on. REQUIRED."
_P_CURSOR = (
    "Opaque pagination cursor: pass back the next_cursor from the previous page to "
    "continue (optional; omit or '0' to start from the beginning)."
)
_P_LIMIT = "Max handoffs per page (optional; default applied by the server, clamped to the maximum)."
_P_TIMEOUT = "Long-poll bound in SECONDS (optional). 0/omitted = non-blocking snapshot; >0 OPTS IN to blocking until a claimable handoff appears or the timeout elapses."
_P_RESULT = "Completion result (optional; string or JSON) persisted on the handoff, recorded with handoff.completed, and delivered to the creator inbox."
_P_REASON = "Human-readable reason (optional) persisted on the handoff, recorded with the rejection, and delivered to the creator inbox."
_P_CANCEL_REASON = (
    "Human-readable reason recorded with the handoff.cancelled event (optional)."
)
_P_GET_AGENT = "Your agent_id (REQUIRED). Creator and claimant always read; others are gated by the handoff visibility."
#: I4 verification-first params (spec c692da7e). The CONTRACT is fail-closed:
#: while feature_verification is OFF these params are REJECTED (never
#: accepted-and-ignored - the deliberate exception to the flag-gating norm).
_P_CRITERIA = (
    "Verification contract (optional; raw JSON list of 1..20 unique non-empty "
    "strings, max 500 chars each; IMMUTABLE). handoff_complete then parks the "
    "handoff in VERIFYING until the handoff_verify verdict. Needs "
    "feature_verification ON (rejected while OFF, never ignored)."
)
_P_VERIFY_BY = (
    "Who verifies (optional; only WITH acceptance_criteria; raw JSON object). "
    'one of: {"kind":"creator"} (default); {"kind":"agent","agent_id":"<id>"} '
    '(must be registered); {"kind":"capability","capability":"<name>"} (in '
    "the catalog; resolved at verify time). The claimant never verifies "
    "their own delivery."
)
_P_VERDICT = (
    "The verdict. one of: pass (VERIFYING -> COMPLETED; handoff.completed "
    "carries verified_by), fail (VERIFYING -> CLAIMED for rework, lease "
    "renewed). REQUIRED (lowercase)."
)
_P_FEEDBACK = (
    "Rework guidance (optional; max 2000 chars; only with verdict 'fail'). "
    "Persisted (each fail overwrites the previous) and delivered to the "
    "claimant's inbox."
)
_P_VERIFY_AGENT = (
    "Your agent_id (the verifier); must satisfy the handoff's verify_by "
    "resolved AT VERIFY TIME. The claimant (claimed_by) is always refused. "
    "REQUIRED."
)
_P_STATELESS = "New session for this alone: its answer is the result."
#: I5 DAG param (spec 6522ad1f). Fail-closed like the verification contract:
#: while feature_dag is OFF the param is REJECTED, never accepted-and-ignored.
_P_DEPENDS_ON = (
    "Handoff ids this one depends on (optional; raw JSON list of 1..20 unique "
    "existing ids; IMMUTABLE). Blocked - unlisted/unclaimable - until ALL "
    "are COMPLETED. Needs feature_dag ON (rejected while OFF)."
)


def _request_context():
    actor = get_authenticated_agent()
    return RuntimeRequestContext(actor.agent_id, "agent_key", credential_binding=coordination_credential()) if actor else None


def build_service(deps: Any, *, register_approval_executor: bool = True) -> HandoffService:
    """Wire the SQLite repos into ``deps.repos`` and build the service.

    Idempotent: repositories already present on ``deps.repos`` are reused so the
    handoff slice and any peers (e.g. identity providing ``agents``) share a
    single concrete instance.
    """
    repos = deps.repos
    if getattr(repos, "handoffs", None) is None:
        repos.handoffs = SqliteHandoffRepo(deps.clock)
    if getattr(repos, 'handoff_origins', None) is None:
        from okto_nexus.adapters.outbound.sqlite.handoff_origins import SqliteHandoffOriginRepo
        repos.handoff_origins = SqliteHandoffOriginRepo()
    if getattr(repos, "agents", None) is None:
        repos.agents = SqliteAgentRepo(deps.clock)
    if getattr(repos, "sessions", None) is None:
        repos.sessions = SqliteSessionRepo(deps.clock)
    if getattr(repos, "workspaces", None) is None:
        repos.workspaces = SqliteWorkspaceRepo(deps.clock)
    if getattr(repos, "messages", None) is None:
        repos.messages = SqliteMessageRepo(deps.clock)
    if getattr(repos, "deliveries", None) is None:
        repos.deliveries = SqliteMessageDeliveryRepo(deps.clock)
    if getattr(repos, "tag_catalog", None) is None:
        repos.tag_catalog = SqliteTagCatalogRepo(deps.clock)
    if getattr(repos, "capability_catalog", None) is None:
        repos.capability_catalog = SqliteCapabilityCatalogRepo(deps.clock)
    if getattr(repos, "governance", None) is None:
        repos.governance = SqliteGovernanceRepo(deps.clock)
    if getattr(repos, "policies", None) is None:
        repos.policies = SqlitePolicyRepo(deps.clock)
    if getattr(repos, "policy_bindings", None) is None:
        repos.policy_bindings = SqliteAgentPolicyBindingRepo(deps.clock)
    guardrails = build_guardrail_service(deps)
    # Policy enforcement (spec 80624c1a): per-slice service composing the actor's
    # attached policies; always-on and binding-driven - an actor with no bindings
    # passes untouched (BR2 zero-regression). The handoff slice also uses it to
    # gate a declared direct target's audience at creation (FR6/BR13).
    governance = GovernanceService(
        connection_factory=deps.connection_factory,
        governance=repos.governance,
        clock=deps.clock,
        config=deps.config,
        agents=repos.agents,
        capability_catalog=repos.capability_catalog,
        event_emitter=getattr(deps, "event_emitter", None),
        policies=repos.policies,
        policy_bindings=repos.policy_bindings,
    )
    # HITL approvals (spec 2948b2a2): the PROCESS-WIDE service built in
    # bootstrap; constructed here defensively for hand-rolled test Deps. It
    # must stay a single instance - the executor registered below is what the
    # operator decision path re-executes through.
    approvals = getattr(deps, "approvals", None)
    if approvals is None:
        if getattr(repos, "approvals", None) is None:
            repos.approvals = SqliteApprovalRepo()
        approvals = ApprovalService(
            connection_factory=deps.connection_factory,
            approvals=repos.approvals,
            clock=deps.clock,
            config=deps.config,
            event_emitter=getattr(deps, "event_emitter", None),
        )
        deps.approvals = approvals
    from okto_nexus.bootstrap.execution_authority import build_message_capabilities
    from okto_nexus.adapters.outbound.sqlite.handoff_notifications import SqliteHandoffNotificationRepository
    from okto_nexus.adapters.outbound.sqlite.handoff_runtime_schedule import SqliteHandoffScheduleRepository
    from okto_nexus.adapters.outbound.sqlite.execution_tool_claims import SqliteExecutionClaimRepository
    service = HandoffService(
        connection_factory=deps.connection_factory,
        handoffs=repos.handoffs,
        clock=deps.clock,
        config=deps.config,
        event_emitter=getattr(deps, "event_emitter", None),
        agents=repos.agents,
        messages=repos.messages,
        deliveries=repos.deliveries,
        workspaces=repos.workspaces,
        sessions=repos.sessions,
        origins=repos.handoff_origins,
        capabilities=build_message_capabilities(deps),
        runtime_notifications=SqliteHandoffNotificationRepository(),
        runtime_schedule=SqliteHandoffScheduleRepository(),
        execution_claims=SqliteExecutionClaimRepository(),
        coordination_requests=repos.coordination_requests,
        console_answers=lambda: getattr(deps, "console_answers", None),
        tag_catalog=repos.tag_catalog,
        capability_catalog=repos.capability_catalog,
        governance=governance,
        approvals=approvals,
        guardrails=guardrails,
        request_context_provider=_request_context,
        claim_trust_guard=SessionTrustGuard(
            connection_factory=deps.connection_factory, sessions=repos.sessions,
            trust_mode=getattr(deps.config, "trust_mode", "open")),
    )
    # The same canonical service is used by MCP, REST and the dispatcher.
    # This hook plans transport in the handoff's own UoW; it never calls a peer.
    from okto_nexus.application.runtime_work import RuntimeWorkService
    from okto_nexus.adapters.outbound.sqlite.runtime_outbox_repo import SqliteRuntimeOutboxRepo
    from .harness import build_access_service
    from .messages import wake_runtime
    from okto_nexus.bootstrap.execution_compat import admit_delivery
    from okto_nexus.adapters.outbound.sqlite.capacity_admissions import SqliteCapacityAdmissionRepository
    service.runtime_work = RuntimeWorkService(access=build_access_service(deps), outbox=SqliteRuntimeOutboxRepo(),
        messages=repos.messages, deliveries=repos.deliveries, clock=deps.clock, sessions=repos.sessions,
        origins=repos.handoff_origins,
        capacity_admissions=SqliteCapacityAdmissionRepository(),
        validate_claim=service.validate_managed_claim, wake=lambda: wake_runtime(deps),
        owner_provider=lambda: getattr(deps, "runtime_dispatcher", None),
        canonical_admit=lambda uow, operation_id, **options: admit_delivery(deps, uow, operation_id, **options))

    # Approved re-execution (BR2): the persisted kwargs re-enter the REAL use
    # case with the one-shot interception bypass; every other gate stays live.
    def _execute_handoff(kwargs: dict[str, Any]) -> dict[str, Any]:
        return service.handoff_create(**kwargs, _approved_execution=True)

    if register_approval_executor:
        approvals.register_executor(ACTION_HANDOFF_CREATE, _execute_handoff)

    return service


def register(server: Any, deps: Any) -> None:
    """Register the handoff tools on ``server`` (FastMCP ``@server.tool()``)."""
    service = build_service(deps)
    # M10: the sensitive verbs (claim/complete/reject) are credential-gated
    # according to NexusConfig.trust_mode; the guard validates BEFORE the
    # service runs, in its own read-only transaction.
    trust = SessionTrustGuard(
        connection_factory=deps.connection_factory,
        sessions=deps.repos.sessions,
        trust_mode=getattr(deps.config, "trust_mode", "open"),
    )

    @server.tool()
    @tool_envelope
    def handoff_create(
        from_agent_id: Annotated[str, Field(description=_P_FROM_AGENT)],
        target: Annotated[Any, Field(description=_P_TARGET_HANDOFF)],
        visibility: Annotated[str, Field(description=_P_VISIBILITY)],
        payload: Annotated[Any, Field(description=_P_PAYLOAD)] = None,
        trace_id: Annotated[str | None, Field(description=_P_TRACE)] = None,
        acceptance_criteria: Annotated[Any, Field(description=_P_CRITERIA)] = None,
        verify_by: Annotated[Any, Field(description=_P_VERIFY_BY)] = None,
        depends_on: Annotated[Any, Field(description=_P_DEPENDS_ON)] = None,
        session_id: Annotated[str | None, Field(description=_P_SESSION_OPT)] = None,
        session_secret: Annotated[str | None, Field(description="Optional session proof for creator affinity; never persisted.")] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
        client_request_id: Annotated[str | None, Field(description="Optional durable request ID: 30-day deduplication with metadata references. Recover via coordination_request_get; details in tool docs.")] = None,
        stateless: Annotated[bool, Field(description=_P_STATELESS)] = False,
    ) -> dict[str, Any]:
        """Create an OPEN handoff (validates target/visibility); emit handoff.created. The outcome reaches your inbox. Full docs: okto-nexus://reference/tool-docs/handoff."""
        require_json_object_param("target", target, required=True)
        return service.handoff_create(
            project_root=project_root,
            workspace_id=workspace_id,
            from_agent_id=from_agent_id,
            target=target,
            visibility=visibility,
            payload=payload,
            trace_id=trace_id,
            acceptance_criteria=acceptance_criteria,
            verify_by=verify_by,
            depends_on=depends_on,
            session_id=session_id,
            session_secret=session_secret,
            client_request_id=client_request_id,
            stateless=stateless,
        )

    @server.tool()
    @async_tool_envelope
    async def handoff_list_available(
        agent_id: Annotated[str, Field(description=_P_HANDOFF_AGENT)],
        cursor: Annotated[Any, Field(description=_P_CURSOR)] = None,
        limit: Annotated[Any, Field(description=_P_LIMIT)] = None,
        timeout_seconds: Annotated[Any, Field(description=_P_TIMEOUT)] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Expire leases, then list OPEN handoffs visible+eligible to the caller (paginated); entries are metadata-only until claimed."""
        # Long-poll OFF the event loop (mirrors event_wait): the blocking wait
        # runs in a worker thread so a parked listener never freezes the shared
        # serve event loop (dashboard REST + every other MCP tool over HTTP).
        return await anyio.to_thread.run_sync(
            functools.partial(
                service.handoff_list_available,
                project_root=project_root,
                workspace_id=workspace_id,
                agent_id=agent_id,
                cursor=cursor,
                limit=limit,
                timeout_seconds=timeout_seconds,
            )
        )

    @server.tool()
    @tool_envelope
    def handoff_claim(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[str, Field(description=_P_HANDOFF_AGENT)],
        session_id: Annotated[str | None, Field(description=_P_SESSION_TRUST)] = None,
        session_secret: Annotated[
            str | None, Field(description=_P_SESSION_SECRET)
        ] = None,
        runtime_endpoint_id: Annotated[str | None, Field(description="Optional approved endpoint for one managed execution of this claim.")] = None,
        execution_grant_id: Annotated[str | None, Field(description="Explicit execute_work grant; required with runtime_endpoint_id.")] = None,
        idempotency_key: Annotated[str | None, Field(description="Stable client key for managed claim admission and safe lost-response retry.")] = None,
        claim_epoch: Annotated[int | None, Field(description="Required when dispatching an already-owned claim or rework.", strict=True)] = None,
        completion_mode: Annotated[str, Field(description="Managed completion contract: authenticated_nexus_call (default) or explicitly authorize structured_result_v1 on the correlated native result. Neither permits self-verification.")] = "authenticated_nexus_call",
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Atomically claim an OPEN handoff; single winner, others get a structured error. Returns the payload + claimed_by/lease_expires_at. In strict mode pass session_id + session_secret."""
        return service.handoff_claim(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            session_id=session_id,
            session_secret=session_secret,
            runtime_endpoint_id=runtime_endpoint_id,
            execution_grant_id=execution_grant_id,
            idempotency_key=idempotency_key,
            claim_epoch=claim_epoch,
            completion_mode=completion_mode,
        )

    @server.tool()
    @tool_envelope
    def handoff_complete(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[str, Field(description=_P_HANDOFF_AGENT)],
        result: Annotated[Any, Field(description=_P_RESULT)] = None,
        claim_epoch: Annotated[int | None, Field(description="Generation returned by claim/get. Required after reclaim or verification rework; never replace an old result's generation with the current one.", strict=True)] = None,
        session_id: Annotated[str | None, Field(description=_P_SESSION_TRUST)] = None,
        session_secret: Annotated[
            str | None, Field(description=_P_SESSION_SECRET)
        ] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Owner-only delivery of a CLAIMED handoff: -> COMPLETED, or -> VERIFYING when acceptance_criteria were set (verifier decides via handoff_verify). In strict mode pass session creds."""
        trust.require(
            tool="handoff_complete",
            agent_id=agent_id,
            session_id=session_id,
            session_secret=session_secret,
        )
        return service.handoff_complete(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            result=result,
            claim_epoch=claim_epoch,
            session_id=session_id, session_secret=session_secret,
        )

    @server.tool()
    @tool_envelope
    def handoff_verify(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[str, Field(description=_P_VERIFY_AGENT)],
        verdict: Annotated[str, Field(description=_P_VERDICT)],
        feedback: Annotated[str | None, Field(description=_P_FEEDBACK)] = None,
        claim_epoch: Annotated[int | None, Field(description="Generation of the delivery being verified; required after reclaim/rework.", strict=True)] = None,
        session_id: Annotated[str | None, Field(description=_P_SESSION_TRUST)] = None,
        session_secret: Annotated[
            str | None, Field(description=_P_SESSION_SECRET)
        ] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Verifier-only verdict on a VERIFYING handoff: 'pass' -> COMPLETED (verified_by), 'fail' -> CLAIMED for rework (feedback + renewed lease). In strict mode pass session creds."""
        trust.require(
            tool="handoff_verify",
            agent_id=agent_id,
            session_id=session_id,
            session_secret=session_secret,
        )
        return service.handoff_verify(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            verdict=verdict,
            feedback=feedback,
            claim_epoch=claim_epoch,
        )

    @server.tool()
    @tool_envelope
    def handoff_reject(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[str, Field(description=_P_HANDOFF_AGENT)],
        reason: Annotated[str | None, Field(description=_P_REASON)] = None,
        claim_epoch: Annotated[int | None, Field(description="Generation of the claimed work being rejected; required after reclaim/rework.", strict=True)] = None,
        session_id: Annotated[str | None, Field(description=_P_SESSION_TRUST)] = None,
        session_secret: Annotated[
            str | None, Field(description=_P_SESSION_SECRET)
        ] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Reject a handoff (owner CLAIMED->REJECTED or direct-target OPEN->REJECTED). In trust_mode=strict pass session_id + session_secret."""
        trust.require(
            tool="handoff_reject",
            agent_id=agent_id,
            session_id=session_id,
            session_secret=session_secret,
        )
        return service.handoff_reject(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            reason=reason,
            claim_epoch=claim_epoch,
            session_id=session_id, session_secret=session_secret,
        )

    @server.tool()
    @tool_envelope
    def handoff_cancel(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[
            str,
            Field(
                description="Your agent_id; must be the handoff's creator. REQUIRED."
            ),
        ],
        reason: Annotated[str | None, Field(description=_P_CANCEL_REASON)] = None,
        session_id: Annotated[str | None, Field(description=_P_SESSION_TRUST)] = None,
        session_secret: Annotated[
            str | None, Field(description=_P_SESSION_SECRET)
        ] = None,
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
    ) -> dict[str, Any]:
        """Creator-only OPEN -> CANCELLED; retract a handoff nobody should take (e.g. a pool target matching zero agents). Only OPEN handoffs cancel. In strict mode pass session creds."""
        trust.require(
            tool="handoff_cancel",
            agent_id=agent_id,
            session_id=session_id,
            session_secret=session_secret,
        )
        return service.handoff_cancel(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            reason=reason,
        )

    @server.tool()
    @tool_envelope
    def handoff_get(
        handoff_id: Annotated[str, Field(description=_P_HANDOFF_ID)],
        agent_id: Annotated[str, Field(description=_P_GET_AGENT)],
        project_root: Annotated[str | None, Field(description=_P_ROOT)] = None,
        workspace_id: Annotated[str | None, Field(description=_P_WSID)] = None,
        passive: Annotated[bool, Field(strict=True, description="Read stored state without presence updates or lease expiry (default false); access checks still apply.")] = False,
    ) -> dict[str, Any]:
        """Read a handoff by id: status, claimant, payload, result/rejected_reason + verification/dependency fields if set. The creator's path to the outcome. Full docs: okto-nexus://reference/tool-docs/handoff."""
        return service.handoff_get(
            project_root=project_root,
            workspace_id=workspace_id,
            handoff_id=handoff_id,
            agent_id=agent_id,
            passive=passive,
        )
