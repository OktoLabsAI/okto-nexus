"""Deep tool-docs + target-grammar MCP resources (Frente 1, card C2).

These resources hold the REFERENCE DEPTH that used to live inline in every
tool's docstring and ``_P_*`` parameter description: full examples, rationale,
enum prose, edge cases, the complete routing-target grammar. The ``tools/list``
surface now carries only a compact one-line summary per tool plus the minimal
per-parameter facts (name/type/required/minimal-enum); an agent reads here on
demand - exactly the Okto Pulse ``okto-pulse://reference/tool-docs/*`` pattern.

DESIGN LOCK (inegociável): only depth moves here. The compact inline surface
must still let an agent call any tool correctly on the FIRST try (verified by
the S7 "harness without resources" gate). The routing-target grammar resource
is referenced by BOTH message_create and handoff_create, eliminating the
~1.000-char duplication of ``_P_TARGET_MSG`` / ``_P_TARGET_HANDOFF``.

Importing this module runs its ``add_resource`` side effects, registering the
target-grammar + the six per-domain tool-docs + the governance and hitl
references into the shared registry in ``resources.py``. ``resources.py``
imports this module at the bottom so a single ``register_resources(server)``
publishes the full closed set (BR9: 12 URIs).
"""

from __future__ import annotations

from okto_nexus.application.inbox import (
    DEFAULT_INBOX_LEASE_TTL_SECONDS,
    DEFAULT_MAX_DELIVERY_ATTEMPTS,
    MAX_LEASE_SECONDS,
    MIN_LEASE_SECONDS,
    PEEK_BODY_PREVIEW_CHARS,
)

from .resources import add_resource

# --------------------------------------------------------------------------- #
# Routing target grammar (FR4): the full prose, relocated out of the two tools.
# --------------------------------------------------------------------------- #
add_resource(
    slug="target-grammar",
    name="Routing target grammar",
    description="The full routing-target grammar (every strategy shape, rules, examples, edge cases) shared by message_create and handoff_create.",
    version="5",
    body="""\
# Routing target

Pass ``target`` as a raw JSON OBJECT (dict), e.g. \
``{"strategy":"direct","agent_id":"<id>"}`` - NEVER a JSON-encoded string. The
target selects the recipient set (message_create: who receives it) or the
eligibility set (handoff_create: who may CLAIM it).

## Strategies and shapes

- **direct** - ``{"strategy":"direct","agent_id":"<id>"}``. Reaches that GLOBAL
  agent in any workspace. message_create: unknown agent -> NOT_FOUND.
  handoff_create: the named agent must be REGISTERED (NOT_FOUND otherwise; for
  an agent that will register later use ``direct_with_fallback``).
- **capability** - ``{"strategy":"capability","capability":"<cap>"}``. ``<cap>``
  is a string OR a list (any-of). Global registry; discover with
  ``capability_list``. FAIL-CLOSED: every referenced name must be REGISTERED
  in the operator-managed capability catalog (VALIDATION_ERROR listing the
  unregistered names otherwise) - also enforced on sub-rules inside ``mixed``
  and on a ``direct_with_fallback`` fallback.
- **role** - ``{"strategy":"role","role":"<role>"}``. Exact, case-sensitive;
  global.
- **tag** - ``{"strategy":"tag","selector":<selector>}``. Agents whose
  operator-set tags satisfy the selector (message_create: present matching
  agents; handoff_create: claimable by matching agents). The selector takes
  either form:
  - FLAT map ``{"<key>":["<value>",...]}`` - AND across keys, OR (non-empty
    intersection) within a key's values. Sugar for one ``In`` expression per
    key.
  - RICH match-expression list (Kubernetes parity)
    ``[{"key":"<k>","operator":"In|NotIn|Exists|DoesNotExist","values":[...]}]``
    - expressions are ANDed. ``In``: the agent's values under ``key``
    intersect ``values``. ``NotIn``: no intersection OR the key is absent.
    ``Exists`` / ``DoesNotExist``: bare presence/absence checks - they FORBID
    ``values`` (In/NotIn REQUIRE a non-empty list).
  - ABSENCE TRAP (K8s parity): ``NotIn`` and ``DoesNotExist`` MATCH agents
    that lack the key entirely - a lone ``NotIn`` matches every untagged
    agent. Compose with ``Exists`` on the same key to mean "has the key AND
    is not X".
  - HIERARCHY: values containing ``/`` match by path SEGMENT - selector value
    ``ENG`` covers tags ``ENG`` and ``ENG/BACKEND`` but never ``ENGX``;
    ``NotIn ENG`` excludes the whole ``ENG/*`` subtree. No inheritance across
    different keys.
  - Every referenced key (all operators) and every In/NotIn value must be
    REGISTERED in the operator-managed tag catalog (fail-closed
    VALIDATION_ERROR otherwise); an empty selector is rejected (use a bare
    broadcast).
- **broadcast** - ``{"strategy":"broadcast"}``. message_create: the workspace's
  active-session (heartbeat-fresh) agents. handoff_create: any agent in the
  workspace.
- **mixed** - ``{"strategy":"mixed","rules":[<sub-target>, ...]}``. OR of
  sub-targets. A ``broadcast`` nested in ``mixed`` is rejected
  (VALIDATION_ERROR).
- **direct_with_fallback** (handoff_create ONLY) -
  ``{"strategy":"direct_with_fallback","agent_id":"<id>",``
  ``"fallback_after_seconds":<n>,"fallback":<sub-target, default broadcast>}``.
  The named worker gets first refusal; after the delay it opens to the fallback
  pool. message_create rejects this strategy - use a handoff for timed
  escalation.

## Rules and edge cases

- message_create: omit ``target`` entirely for a broadcast to the workspace's
  present agents. A group target (capability/role/mixed/broadcast) matching
  NOBODY returns ``recipients:[]`` + a ``warning`` (the message is still
  persisted).
- handoff_create: ``target`` is REQUIRED. Pool targets return ``eligible_count``
  and a ``warning`` when 0 agents currently match (the handoff stays OPEN for
  later registrants; ``handoff_cancel`` retracts a mistake).
- ``direct_with_fallback`` is rejected on message_create (handoff-only - model
  timed escalation as a handoff). A ``broadcast`` nested in ``mixed`` is
  rejected EVERYWHERE (both tools share the grammar; VALIDATION_ERROR).
- A wrong-typed ``target`` (number/boolean/array) returns the canonical
  VALIDATION_ERROR envelope, not an SDK error.""",
)


# --------------------------------------------------------------------------- #
# Per-domain tool-docs (FR3). Each holds the args/returns/examples/enum prose
# for the tools its module owns; the inline tools/list keeps a 1-line summary.
# --------------------------------------------------------------------------- #
add_resource(
    slug="tool-docs/messages",
    name="Tool docs - messages & channels",
    description="Full reference for message_create / channel_create / channel_list and the migrated message_get/list/wait shims.",
    version="9",
    body="""\
# message_create
Select either ``project_root`` or ``workspace_id``. An explicit ``workspace_id``
must already exist; it requires no local path and never creates a workspace.
Supplying both selectors is rejected. All message permissions, audience rules,
channel/parent scope checks and approval requirements apply to either selector.

Persist a message and emit ``message.created`` in one transaction. ``subject``
is optional: without it (or with the generic ``Runtime result``), the subject is
the first line of ``body``, cut to 80 characters. The response
IS your delivery confirmation: ``recipients`` names exactly who received it in
their inbox (the fan-out commits atomically with the send) and
``delivered_count`` totals it. Track what happens next with
``message_status(message_id)`` or the sender-only receipt events (mechanics:
okto-nexus://reference/tool-docs/inbox). A broadcast (explicit broadcast target
or no target) reaches the workspace's PRESENT agents only; agents excluded for
heartbeat staleness are reported in ``excluded_stale`` + ``warning``. In
trust_mode=strict pass from_session_id + session_secret (from session_open). For
large content, attach artifacts and keep ``body`` a short pointer
(``artifacts``: artifact_id references, at most 20, no exact duplicates - an
over-limit list returns VALIDATION_ERROR with ``{count, max}`` details, a
duplicate names the offending index and reference). ``target``:
see okto-nexus://reference/target-grammar.

Messages are for CONVERSATION and INFORMATION, not task ownership. Use a direct
message for status checks, questions, clarifications, acknowledgements and
informal coordination. Use a broadcast message for shared context, decisions,
announcements, discoveries, risks and alignment. If another agent is expected
to execute work or produce a deliverable, create a handoff; a message may
discuss or reference that handoff but must not be the sole delegation record.
See okto-nexus://reference/communication for the normative decision policy.

Set ``no_reply=true`` on a final message (for example an acknowledgement). The
message reaches the recipient inbox, but the hub starts no runtime turn for it,
so no reply is expected. The default is false. An agent that was created in Nexus
and receives messages at once still gets it in its conversation.

Set ``stateless=true`` to call an agent that was created in Nexus. Nexus starts a
new session of that agent for this message alone. The session answers and ends.
It does not read the saved conversation of the agent and adds nothing to it, so
write everything that it needs. Several calls run at the same time. The response
lists the called agents in ``stateless``, and agent_list shows ``stateless`` in
``you_can`` for the agents that accept calls. The send fails with CONFLICT when no recipient
accepts them. Other recipients of the same message receive it in their inbox.
An answer to a message that the agent sent (``parent_message_id``) never starts a
new session: it goes to the conversation, or the inbox, of the agent that asked.

# Durable creation and recovery (message_create and handoff_create)
Optionally persist a unique ``client_request_id`` before transmission, then pass
it to create. IDs are 1..128 ASCII letters/digits/dot/colon/underscore/hyphen,
starting with a letter or digit. The key is Server installation + authenticated
actor + workspace + operation + ID. The normalized target, content and explicit
context must remain identical: a changed request conflicts. Authentication and
current permissions still apply. No ID preserves the original response shape.

With an ID, create returns metadata only: ``status``, ``workspace_id``,
``request_receipt``, ``reused`` and the original ``message_id``/``handoff_id`` or
``approval_id``. ``status=created`` proves canonical creation, not delivery,
execution or handoff completion. Use message_status or handoff_get for those
facts. Pending approval retries reuse the same approval; approval execution
preserves original authority and request identity. Internal approval fields are
never public parameters. Credentials are not stored in the request receipt.

After a lost response, call ``coordination_request_get(workspace_id, operation,
client_request_id)`` with the same authenticated actor. It reads references only,
without heartbeat or work. A managed session needs this explicit tool action in
its capability and must use its bound workspace. Reads never grant new authority.
References distinguish created, pending_approval, approved_awaiting_execution,
rejected, approval_archived, approval_removed, resource_removed and expired.

The guaranteed window is 30 days from the original receipt, never extended by
retry or approval. Resource deletion leaves a reference/tombstone within it.
After expiry, refuse automatic replay and request human review. Expired receipts
are pruned: NOT_FOUND does not prove that an old request never committed. Never
automatically generate a fresh ID after a timeout. Check nexus_info's
``coordination_requests`` capability first; older Servers cannot promise this
recovery contract. This is not exactly-once execution of external effects.
``coordination_requests.observed_at`` is an informative snapshot of the Server's
UTC clock. It lets a client retain a conservative deadline before transmission
and detect clock regression on recovery. Reading it never extends the original
receipt's expires_at or authorizes replay after its retention window.

# channel_create
Create a channel by name (idempotent). Channels are organizational LABELS, not
ACLs: any agent in the workspace may read/post to any channel; the channel does
NOT decide who receives a message - the message target does. Returns the channel
plus ``created`` (false if the name already existed). Trimmed; max 64 chars;
unique per workspace.

# channel_list
Return the workspace channels (``general`` is seeded by default).

# message_get / message_list / message_wait (MIGRATED, S3)
Replaced by the inbox surface. message_get -> inbox_pull / inbox_peek /
inbox_history. message_list -> inbox_peek / inbox_history (your messages) or
event_get (bus traffic). message_wait -> inbox_count polling or event_wait. The
shims return ``{ok:false,error:{code:"MIGRATED"}}`` naming the exact replacement;
they are kept so a pre-S3 client gets prescriptive guidance instead of an opaque
"unknown tool".

A managed session can call inbox_count, inbox_peek, inbox_history and
message_status. message_status is sender-only for sessions. inbox_pull,
inbox_ack and inbox_extend need a key.""",
)

add_resource(
    slug="tool-docs/inbox",
    name="Tool docs - inbox",
    description="Full reference for the per-recipient inbox tools (pull/ack/extend/peek/count/history/message_status).",
    version="6",
    body=f"""\
The inbox is GLOBAL (keyed by agent_id): a direct message reaches you regardless
of which workspace it was sent in. At-least-once: pulled messages are leased; if
you do not ack them before the lease elapses they are redelivered; a delivery
that exhausts its {DEFAULT_MAX_DELIVERY_ATTEMPTS} claim attempts is parked
(dead-letter - excluded from inbox_count; see it via inbox_peek
include_parked=true). A late inbox_ack is accepted: the message_id of an earlier
pull is enough.

# inbox_pull
Take your unread messages (and your own lease-expired redeliveries) into
in-flight and return them WITH their body. Index-free: the server tracks your
per-recipient read state, so you never pass a cursor. Size the lease with
``lease_seconds`` (default {DEFAULT_INBOX_LEASE_TTL_SECONDS} - the server's
inbox_lease_ttl_seconds knob - clamped
{MIN_LEASE_SECONDS}..{MAX_LEASE_SECONDS}) or renew with inbox_extend.
Pulling emits a ``message.delivered`` receipt to each message's sender. In
trust_mode=strict pass session_id + session_secret.

A ``message.read_receipt`` notification comes with ``status`` = ``read`` and no
lease. The pull itself moves it to history: it needs no inbox_ack, never comes
again and emits no event. Messages take the page first; receipts fill the rest.
"""
    + """\

# inbox_ack
Acknowledge messages into history (read). Returns ``{acknowledged, read_message_ids}``
- the ids that ACTUALLY transitioned. Each transitioned message emits a
``message.read`` receipt to its sender; unless the operator opted out
(inbox_read_receipts) the sender also gets a compact ``message.read_receipt``
notification in its own inbox. Receipts never generate receipts, and the id of a
read receipt is a harmless no-op here. A parked message can still be
acknowledged; that ends its delivery warning.
"""
    + f"""\

# inbox_extend
Renew the lease on in-flight messages you pulled but have not finished. New
lease = now + extend_seconds (clamped {MIN_LEASE_SECONDS}..{MAX_LEASE_SECONDS}).
All-or-nothing: if any id is not in-flight the call fails with a per-message
reason and nothing is extended. Read receipts have no lease and are skipped.

# inbox_peek
READ-ONLY triage of pending (unread + in-flight) WITHOUT consuming. Envelope-only
by default: ``body_preview`` (first {PEEK_BODY_PREVIEW_CHARS} chars) +
``body_bytes`` instead of the full body. ``include_parked=true`` also shows
dead-lettered messages; ``include_bodies=true`` opts into full bodies.
"""
    + """\

# inbox_count
READ-ONLY lane sizes ``{unread, in_flight, read}``. Cheap between-turns check;
an elapsed in-flight lease is counted as ``unread``. Parked excluded.

# inbox_history
List acknowledged (read) messages, newest-first, keyset-paginated (stable pages
even while you keep acknowledging).

# message_status
Track a message you SENT: ``{message_id, deliveries, count}`` where each delivery
is ``{recipient, status, attempts, read_at}`` and status is
unread/delivered/read/parked. Use it instead of re-sending when a recipient
seems silent. A session sees only messages it sent: any other id returns
NOT_FOUND. A result publication also returns ``relay_state`` and
``relay_reason``.

``include_replies=true`` requires the authenticated sender and an original
direct target. It adds ``replies`` (at most 50) and ``replies_truncated``.
Each reply is metadata only: message_id, parent_message_id, workspace_id,
from_agent_id, target, created_at, delivery_status, read_at, authority_kind,
runtime_outcome. The parent, workspace, peer, direct return target and canonical
delivery must all match, across every lane including messages already read by
another session. No pull, ack, heartbeat or presence update occurs. Authentication
is fresh and scope/method authority is checked in the read transaction.

``authority_kind=coordination_request`` means a retained created receipt binds
the reply resource, actor and workspace. Ask the peer to reply with its own
client_request_id. ``runtime_result`` means a published canonical result binds
the reply to the original directed execution; runtime_outcome is completed,
failed or interrupted. Only completed qualifies as a successful exchange.
``unconfirmed`` means retained provenance is insufficient; it does not prove
the peer replied. runtime_outcome is null for non-runtime replies. Successful
confirmed evidence sorts first, then other runtime outcomes, then unconfirmed
rows. Body text and trace_id are never proof. Absence after retention/pruning
does not prove that no reply was ever created. This observation proves a
directed exchange, not handoff completion: use passive handoff_get for that.

Check nexus_info.coordination_cooperation revision 1 with direct_replies and
authority_provenance before creating optional smoke work. Servers without
this capability cannot supply this proof; discovery itself sends no work.
Omitted/false include_replies preserves the previous delivery-status contract.

# profile parameter (inbox_pull/peek/history; also event_get/event_wait)
One of: default (all fields minus dead ones), summary (minimal + follow_up -
trims per-call tokens), full (raw).""",
)

add_resource(
    slug="tool-docs/events",
    name="Tool docs - event log",
    description="Full reference for event_get / event_cursor / event_wait (streams, filters, cursors, the long-poll).",
    version="3",
    body="""\
Events are OBSERVABILITY (audit/monitoring of message.created, handoff.*,
session.* events); they are NOT how you receive messages addressed to you - that
is the inbox. stream is one of: workspace, agent, handoff. message.created, the
sender-only receipts message.delivered/message.read and artifact.created are on
``workspace``. filters (equality, AND-combined) allow keys: type and agent_id
(event columns) plus task_id, handoff_id and trace_id (payload-level).
Visibility is per-event: you only see events you may see.

All three reads accept exactly one project_root or workspace_id. Use the logical
workspace_id for remote workspaces; managed sessions keep their bound actor and
workspace. ``passive=true`` reads without updating agent presence or any session
heartbeat. It never relaxes authentication, current events.read permission or
visibility. Omitted/false keeps the existing presence behavior. The boolean is
strict. Authentication and permissions are rechecked for each page and after a
long-poll timeout. nexus_info.coordination_observation advertises this support.

# event_get
Read a cursor-paginated page (non-blocking). cursor = the last event_id you
consumed (returns event_id > cursor; omit/0 = from the beginning). limit default
100, clamped to the server max (default 1000). Returns
``{events, next_cursor, has_more, timed_out:false}``.

# event_cursor
Return the stream's CURRENT END as a cursor in O(1) (no scan). The pre-flight
monitor anchor: call once at startup and feed the cursor into your
event_get/event_wait loop so you see only events appended AFTER this moment.
Returns ``{cursor}`` (0 for an empty stream).

# event_wait
Snapshot by default (``timeout_seconds`` omitted/0/null = a single non-blocking
scan). ``timeout_seconds > 0`` OPTS IN to a blocking long-poll: it parks until a
matching event arrives or the timeout elapses (clamped to the server ceiling),
then returns the page; loop on next_cursor. This IS the listener surface - call
it on this MCP connection; never `okto-nexus tail`. See
okto-nexus://reference/monitoring for the listener patterns.""",
)

add_resource(
    slug="tool-docs/handoff",
    name="Tool docs - handoff",
    description="Full reference for the handoff lifecycle (create/list_available/claim/complete/verify/reject/cancel/get), including the opt-in VERIFYING cycle and DAG dependencies.",
    version="8",
    body="""\
All handoff operations accept exactly one project_root or existing workspace_id.
Use workspace_id for a logical or remote workspace without a Server-local path.
A workspace created in the dashboard has an ID that starts with wsr_. A project_root
path does not resolve to that ID. Always pass workspace_id (wsr_...) for such a workspace.
Managed sessions must use their bound workspace; the selector does not change
actor, claim, visibility, approval or execution-grant authorization.

handoff_create optionally accepts ``client_request_id`` for 30-day deduplication
of the same normalized request, including pending approval. With an ID its
response is metadata references with status=created/pending_approval, not the
handoff's live lifecycle status. Recover a lost response using the same ID with
coordination_request_get; follow the returned handoff_id with handoff_get.
Persist the ID before sending, preserve verified session context, and refuse
automatic replay outside the original window. Full response/expiry contract:
okto-nexus://reference/tool-docs/messages, "Durable creation and recovery".

``stateless=true`` starts a new session of a direct target for this work alone.
Nexus claims the handoff when the session starts. The final answer becomes the
result, and the session ends. When it cannot do the work, the handoff is REJECTED
with the reason. The outcome reaches the creator inbox in both cases. It takes no
acceptance_criteria and no depends_on. The claim does not expire while the session
works, and the creator can cancel the handoff until the session starts.

Handoffs are the CANONICAL mechanism for inter-agent task delegation. Every
request that expects another agent to execute work or produce a deliverable
must use handoff_create; a direct or broadcast message must never be its sole
delegation record. Use a direct target when the intended assignee is known; use
a capability/role/tag/mixed/broadcast pool (or direct_with_fallback) when the
first eligible claimant should own the work. Put the objective, context, scope,
constraints and expected deliverable in ``payload`` and use the optional
acceptance/dependency/verification contract when applicable AND the
corresponding feature flag is enabled (feature_verification / feature_dag;
those fields are rejected while OFF). The lifecycle is the traceable record
agents and users use for ownership, status and result.

Competing-consumers: every eligible agent SEES a handoff but only the first to
handoff_claim wins (others get HANDOFF_ALREADY_CLAIMED); an unfinished claim's
lease expires and the work returns to the pool. A claim made in a managed
session also returns when that session ended: claim it again to continue, with
the new claim_epoch. visibility (who may SEE) is
separate from target (who may CLAIM): one of public / eligible / private.
``payload`` is the inline work content, returned only to the agent that wins
handoff_claim (and later to that same claimant via handoff_get). Discovery,
events and directed inbox notifications stay metadata-only. For ``target`` see
okto-nexus://reference/target-grammar.

Do not confuse target={"strategy":"broadcast"} here with a broadcast message:
on a handoff it defines a CLAIM POOL for ONE executor, not parallel execution by
everyone. If N agents must execute independently, create N handoffs.

Verification-first (opt-in per handoff, needs the feature_verification flag):
creating with ``acceptance_criteria`` adds a VERIFYING stage between the
claimant's delivery and COMPLETED - handoff_complete parks the handoff in
VERIFYING and the ``verify_by`` verifier decides via handoff_verify ('pass' ->
COMPLETED, 'fail' -> back to CLAIMED for rework with feedback + renewed lease).
While the flag is OFF the params are REJECTED (a verification contract is
never accepted-and-ignored); without them nothing changes.

Dependencies / DAG (opt-in per handoff, needs the feature_dag flag): creating
with ``depends_on`` (1..20 unique ids of EXISTING same-workspace handoffs;
IMMUTABLE, so cycles are impossible by construction) makes the handoff a
BLOCKED dependent: it stays OPEN but is excluded from handoff_list_available
and refused at claim (DEPENDENCY_NOT_MET) until EVERY dependency is
COMPLETED - VERIFYING does not satisfy, only the verified/plain COMPLETED
does. When the LAST dependency completes the bus emits ``handoff.unblocked``
({handoff_id: the dependent, unblocked_by}) in the same transaction and
notifies a direct dependent's named agent by inbox - claim then proceeds
normally. If a dependency is REJECTED or CANCELLED the dependent can never
unblock: the bus emits ``handoff.dependency_failed`` and notifies the
dependent's CREATOR, who decides (cancel the dependent, or re-create the
work - edges never reattach). There is NO cascade. While the flag is OFF the
param is REJECTED (never accepted-and-ignored); flipping the flag OFF later
keeps existing dependents fully decidable (the gates read the stored edges,
not the flag).

# handoff_create
Create an OPEN handoff; emit handoff.created. A direct target must name a
REGISTERED agent (the named agent gets a metadata-only inbox notification -
``notified`` in
the response). Pool targets return ``eligible_count`` + a ``warning`` when 0
match (stays OPEN for later registrants). After creating, poll handoff_get for
status/result - do not scan the event stream. payload: a string is returned to
the claimant byte-for-byte; a non-string is stored/returned to the claimant as
opaque JSON TEXT.
Creator affinity: a managed runtime uses its authenticated session automatically.
An ordinary MCP caller may pass ``session_id`` + ``session_secret`` to record a
verified origin in the same workspace. A bare ``session_id`` remains attribution
only; requests without verified origin use the shared missing-origin context.
Approval replay preserves that captured origin without storing the secret or
using the claimant's session as the creator's origin.
Optional verification contract: ``acceptance_criteria`` (1..20 non-empty
strings, max 500 chars each, no exact duplicates, IMMUTABLE after creation) +
``verify_by`` (one of {"kind":"creator"} - the default, materialised at
creation; {"kind":"agent","agent_id":...} - must be registered;
{"kind":"capability","capability":...} - must be in the catalog, resolved
dynamically at verify time). verify_by without acceptance_criteria is
rejected, as is a contract only the claimant could ever verify.
Optional ``depends_on`` (feature_dag): every id must name an EXISTING handoff
in this workspace - unknown ids fail with DEPENDENCY_NOT_FOUND (details
``{missing: [ids]}``; a cross-workspace id reads as nonexistent), and an
already-REJECTED/CANCELLED dependency makes the create statically
unsatisfiable (VALIDATION_ERROR) - drop it or re-create the work first. An
already-COMPLETED dependency is born satisfied. The response echoes
``depends_on`` plus a ``dependencies`` aggregate {total, satisfied, pending,
failed}; a directed dependent born blocked gets the "(blocked)" suffix on its
inbox notification subject.

# handoff_list_available
Expire leases, then list OPEN handoffs visible+eligible to the caller
(paginated). Entries are metadata-only and do not include ``payload``; the
payload is revealed only after a successful claim. ``timeout_seconds > 0`` opts
into a blocking long-poll until a claimable handoff appears.

# handoff_claim
Atomically claim an OPEN handoff; single winner, others get a structured error.
Returns the ``payload`` plus ``claimed_by`` / ``lease_expires_at`` / ``claim_epoch``. strict mode:
session_id + session_secret. A BLOCKED dependent is refused with
DEPENDENCY_NOT_MET (details carry aggregate ``{handoff_id, pending, failed}``
counts only - dependency ids are never disclosed): wait for its
``handoff.unblocked`` event (or the "unblocked" inbox notice on a directed
handoff), then claim again. ``failed > 0`` means it can NEVER unblock - the
creator must decide.

# handoff_complete
Owner-only delivery of a CLAIMED handoff. Without acceptance_criteria:
-> COMPLETED, emit handoff.completed, result delivered to the creator's inbox
(exactly as always). With acceptance_criteria: -> VERIFYING, emit
handoff.verification_requested (metadata-only: the contract, never the
result) and notify a statically resolvable verifier; the outcome then belongs
to handoff_verify. Pass the claim_epoch of this execution; it is mandatory
after reclaim or verification rework. A stale result must not be relabelled
with the current generation. strict mode: session credentials.

# handoff_verify
Verifier-only verdict on a VERIFYING handoff. The verifier is resolved from
``verify_by`` AT VERIFY TIME (creator -> the creator; agent -> that exact
agent; capability -> any agent currently announcing it) and may always read the
handoff with handoff_get. The operator can decide in the dashboard instead; the
claimant can NEVER verify their own delivery, eligible or not. 'pass' -> COMPLETED,
emitting the CANONICAL handoff.completed enriched with ``verified_by`` (there
is no separate passed event) and notifying the creator. 'fail' -> CLAIMED for
rework: ``feedback`` (optional, max 2000 chars, only with 'fail') is persisted
(each fail overwrites the previous; history lives in the event log), the
claimant's lease is RENEWED and handoff.verification_failed is emitted +
delivered to the claimant's inbox. VERIFYING is protected: reject/cancel
refuse it and lease expiry never touches it. Pass the delivery's claim_epoch;
fail advances the generation for rework. strict mode: session credentials.

# handoff_reject
Reject a handoff (owner CLAIMED->REJECTED or direct-target OPEN->REJECTED).
``reason`` is persisted + delivered to the creator's inbox. A VERIFYING
handoff cannot be rejected - only a 'fail' verdict returns it to CLAIMED.
Pass the claim_epoch of claimed work, mandatory after reclaim/rework.

# handoff_cancel
Creator-only OPEN -> CANCELLED; retract a handoff nobody should take (e.g. a
pool target that matched zero agents). Only OPEN handoffs cancel.

# handoff_get
Read one handoff by id: status, claimant, result/rejected_reason; ``payload``
is included only when the reader is the claimant. THIS is the creator's path to
the outcome after handoff_create (do not scan events).
By default an expired claim lease reads as OPEN again. ``passive=true`` instead
reads stored state in a read-only transaction: no lease expiry, notifications,
agent presence update or session heartbeat. An elapsed lease can therefore still
have status CLAIMED; the observer does not reopen work. Access and payload
visibility are unchanged. ``passive`` accepts only a boolean.

For a passive wait, check nexus_info.coordination_observation, obtain event_cursor
for stream=handoff BEFORE handoff_get, then use event_wait with a handoff_id filter.
Reread handoff_get after every event page or timeout: a creator can read an outcome
whose event is invisible to them. COMPLETED is success; VERIFYING is still pending;
REJECTED and CANCELLED are terminal without success. Timeout or interruption stops
only observation, never the work. Unsupported Servers must not fall back silently
to a read that expires leases or updates presence.

Verification-first handoffs also
expose ``acceptance_criteria``/``verify_by`` (decoded) and
``verification_feedback`` - each omitted when NULL. Dependent handoffs expose
``depends_on`` plus the LIVE ``dependencies`` aggregate {total, satisfied,
pending, failed} (derived on-read); both omitted on a dependency-free
handoff.""",
)

add_resource(
    slug="tool-docs/identity",
    name="Tool docs - identity & sessions",
    description="Full reference for workspace/agent/session tools (resolve, whoami, register, list, get, capability_list, session open/heartbeat/close, workspace_list).",
    version="33",
    body="""\
# Current R4 execution
An Agent is the authenticated identity. An executor owns provider installations
and physical workspaces; an approved binding selects a realization for that Agent.
Discovery, consent, technical qualification and execution authority are separate.
Local execution embeds Core in Nexus. Remote execution requires a registered
Connector publishing its own inventory over the authenticated R4 link.

Operator setup uses authenticated HTTP: inspect GET /v1/connections/protocol,
GET /v1/runtime/executors/{executor_id}/inventory and
GET /v1/agents/{agent_id}/runtime-options?executor_id=...&workspace_id=... .
Select exact current references, prepare the realization and use
POST /v1/connections/bindings:prepare then POST /v1/connections/bindings:apply.
GET /v1/connections/bindings/{binding_id} reads the current scoped approval.
Do not invent installation IDs, copy remote paths into Server configuration or
create legacy profiles/endpoints as a substitute for R4 onboarding.

The subject resolves runtime.start with POST /v1/runtime/intents:resolve using
the selected binding_id, workspace_binding_id and stable client_intent_id.
Only submit a resolution whose can_submit is true to POST /v1/runtime/operations,
preserving its operation_id, resolution_revision and intent_hash. Admission
revalidates authority; a read preview consumes no grant and starts no process.
Inspect the original operation after uncertainty instead of creating a new one.
Operator inspection of another Agent does not provide that Agent's credentials
or authorize impersonation. The public intent route requires the subject identity.

Core owns the catalog IDs codex_app_server, pi_rpc and claude_stream,
native version qualification, containment and effective capabilities. Read current
inventory and session facts; a catalog entry, configured method, connected socket
or APPROVED binding alone does not establish READY_FOR_RUNTIME. Unknown versions
remain unavailable. Native acceptance and canonical handoff completion differ.
RECONCILING, possible_effect=true and retry_safe=false never authorize blind replay.

Current limitations: the dashboard still contains legacy setup; complete R4
browser onboarding, inventory refresh and embedded explicit version observation
are pending. Remote explicit observation is an operator action on the Connector
host; it does not grant execution. Agents must not shell out to configure providers
or copy credentials. Request operator setup when prerequisites are missing.

Canonical event history: harness_event_list and GET /api/v1/runtime/sessions/{session_id}/events
accept executor_id, stream_epoch, after_sequence (default 0) and limit (1..1000,
default 200). Agent-key authorization matches session reads. Omitted stream_epoch
selects the current stream; use the returned epoch and next_after_sequence for
subsequent pages. Only contiguous committed events are returned, with scope,
committed_contiguous, gap_pending and has_more. Pages are bounded to 512 KiB of
stored event payloads. History remains readable after close. Legacy harness
sessions retain their existing event response; canonical events retain Core fields.

For canonical sessions, harness_send/harness_steer accept payload={"text":"prompt"}
and require a stable idempotency_key. Steer/interrupt targeting is validated by
Core using expected_turn_id where required; inspect effective session capabilities.
Legacy expected_operation_id/expected_owner_epoch guards cannot target R4 sessions.
harness_open is local compatibility only and cannot select a remote path; use the
path-free R4 intent API for explicit remote selection. Connection self-service can
open an already-approved, unambiguous canonical endpoint as its subject.

Retained legacy sessions use conversational command contract v3:
harness_send/harness_steer accept
canonical input {"schema_version":1,"content":[{"type":"text","text":"prompt"}]},
optional subject, intent="conversation" and boolean response_requested. The server
fills identity, operation/root IDs, workspace and untrusted-content provenance;
these fields cannot be supplied by the caller. Native options, artifact references
and executable handoffs use their separately authorized canonical APIs. JSON-string
objects are parsed; invalid JSON is rejected. Legacy text/content strings normalize to text;
both may be present only when equal. Existing v2 alias-key retries remain valid.
The adapter emits the complete canonical envelope for v1 input; legacy prompts
retain their native text representation. Steer uses server intent runtime_control.

Agents are GLOBAL identities; workspaces are per-project. workspace_list /
agent_list / agent_get / capability_list are deliberately cross-workspace
(discovery); everything else is workspace-scoped.

# workspace_resolve
Resolve project_root to its deterministic workspace_id = sha256(realpath) and
upsert it.

# agent_whoami
Return YOUR OWN profile, derived from your API key (no parameters): agent_id,
operator-assigned role, capabilities, metadata, permissions (null = unrestricted).
The recommended FIRST call. HTTP MCP requires an authenticated Agent key;
an agent_id argument cannot replace that credential. When you have
policy/communication bindings the profile ALSO carries
``effective_policies`` (``<policy_id>@<version>`` / ``inline``), a
``governance`` rule list and a ``communication`` style block - each absent
otherwise.

Treat ``role`` and ``communication.content`` as your DEFAULT OPERATING CONTRACT,
not display metadata. Role guides responsibilities, operating perspective and
decision boundaries. Communication content guides tone, format, language,
verbosity, structure and additional instructions in user-facing and
agent-to-agent communication. Apply both unless the user explicitly directs
otherwise for the current task or interaction. That override is task-scoped; it
does not modify your profile and never grants permissions or bypasses
governance, policies, guardrails, approvals, communication scope, safety rules,
or higher-priority host instructions. Capabilities are routing claims, not
authorization or persona.

# agent_register
Update YOUR OWN identity profile (role/capabilities/metadata). SELF-ONLY on an
authenticated connection: your key already names your identity; registering a
new identity or touching another agent's profile returns PERMISSION_DENIED.
Self-updates are permission-gated: role/metadata/capability changes require
``identity.update_profile`` and capability changes also require
``identity.update_capabilities``.
capabilities accepts a flag-map ({"ocr":true}), a list (["ocr","pdf"]), or a
single name. Capability names are FAIL-CLOSED against the central capability
catalog: every announced name must already be registered by an operator
(dashboard Registry or POST /api/v1/capabilities), or the write is rejected
with VALIDATION_ERROR listing the unregistered names. Discover the sanctioned
vocabulary with capability_list; agents never define new names themselves.

# agent_list / agent_get
List registered agents (global), each with role/capabilities and last_seen_at;
or read one agent's details. Discovery surface for addressing. Discovery is
scoped by REACHABILITY: an authenticated caller sees only the agents that its
scope and its policies let it reach (plus itself); agent_get of an unreachable
agent reads as NOT_FOUND, indistinguishable from nonexistent. Anonymous callers
see all.

Each other agent also says what YOU can do with it now, by the permissions and
the policies of both sides. Choose from it instead of trying a call that fails:

* ``you_can`` - ``message_create`` (a direct message), ``handoff_create`` (work
  for it) and ``stateless`` (it accepts ``stateless=true``, in the calls above).
  An empty list means that you can only see it.
* ``needs_approval`` - the calls that wait for a person. Absent when none does.
* ``can_answer_you: false`` - it cannot send you a message. Absent otherwise.

Quotas are not part of it: agent_whoami lists yours.

# capability_list
List the central capability catalog merged with ownership: EVERY registered
name appears (with its description), including names nobody advertises yet
(agent_count 0). Per name, the agents that possess it - normalised exactly as
capability routing matches. Use it to pick a valid name BEFORE agent_register
or a {"strategy":"capability"} target: unregistered names are rejected
fail-closed on every write path.

# session_open
Open a session bound to (agent_id, workspace_id); the server assigns the id and
returns a per-session ``session_secret`` (ONLY here - keep it). In
trust_mode=strict the sensitive verbs require session_id + session_secret.
On an authenticated connection, session_open is self-only: the API-key identity
must match the requested agent_id.
Only heartbeat-fresh sessions receive broadcasts and read PRESENT - but you do
NOT have to spam session_heartbeat. Only verbs that accept and validate session
credentials advance it: message_create (``from_session_id``), handoff
claim/complete/verify/reject/cancel, inbox pull/ack/extend and poll_token_*.
Read-only verbs, discovery and event_* never advance it. Use session_heartbeat
explicitly when you are idle or on a read-only stretch but want to stay present.

# session_heartbeat
Advance a session heartbeat and report the derived status; keeps you PRESENT and
clear of the stale-session reaper. The credential-bearing verbs listed above
already advance your heartbeat; reserve explicit heartbeats for IDLE or
read-only stretches (e.g. while parked on an event_wait long-poll).

# session_close
Close a session (idempotent).

# poll_token_issue / poll_token_renew / poll_token_revoke
Control-plane helpers for remote monitors. ``poll_token_issue(session_id,
session_secret)`` returns a raw ``nxsept_`` bearer exactly once, bound by the
server to this authenticated agent, this session and this workspace. Give that
bearer only to a background process that calls the read-only data plane:
``GET /api/v1/events/cursor``, ``GET /api/v1/events``,
``GET /api/v1/inbox/count`` and ``GET /api/v1/inbox/peek``. The token cannot
call MCP or mutate state, has a short TTL, is stored only as a hash, and must be
renewed before ``expires_at`` or revoked on teardown. See
okto-nexus://reference/monitoring for the full remote-poller loop.

# workspace_list
GLOBAL-ADMIN: enumerate ALL workspaces. By default paths are OMITTED
(workspace_id, display_name, created_at, last_seen_at); pass include_paths=true
only for an explicit admin/ops need (disclosing every project's on-disk layout is
opt-in defense-in-depth). When an actor is known, workspace_list requires
``workspaces.list`` and include_paths additionally requires
``workspaces.include_paths``.

# Retained binding discovery
`harness_list(view="bindings", maintenance={"agent_id":"worker","limit":50})`
and GET /api/v1/harness/bindings expose the retained endpoint projection.
agent_id is an optional filter, never authentication. Discovery grants no control.
Use the R4 inventory, runtime-options and binding reads above for current executor
selection and qualification. Historical compatibility reports and legacy native
version lists do not qualify the current Core/provider tuple.

# Retained connection self-service and recovery
The following surfaces preserve endpoint configuration and legacy history.
An existing canonical endpoint can connect through its approved R4 binding;
legacy endpoint/profile creation is removed. Reads may describe
retained state rather than a live native process. All effects require current
authorization, qualification and canonical admission.

# Runtime attempt and canonical claim recovery (surface 43)
Connection self-service (surface revision 60, identity docs v27):
`harness_list(view="connections", maintenance={"action":"available"})` returns
only the authenticated agent's connection methods and own endpoints. No payload
agent_id is accepted. enabled is configuration; available means the current
configuration, platform, owner lease and open authorization allow requesting an
opening, not that the binary/provider has been probed. unavailable_reasons explain
missing prerequisites. No process paths, profile config, secret refs or keys are
returned. Obtain an operator-approved endpoint and a current open grant first.
Use a returned call:
`harness_list(view="connections", maintenance={"action":"connect","endpoint_id":"own-endpoint","idempotency_key":"unique-opening-id"})`.
This revalidates identity/policy/grants and uses the existing durable open service
and serve owner, over authenticated HTTP MCP. Reuse the same
idempotency key for the same opening; never blindly create a new key after an
uncertain outcome. Opening does not authorize a task or adopt your current chat.
REST equivalents: GET /api/v1/connections/available and POST /api/v1/connections/connect
with endpoint_id and idempotency_key, authenticated using the agent's own API key.

Connect using the original agent API key over MCP HTTP. Scoped connection-key
issuance and the legacy opening route are removed. Historical credentials can
still be listed/revoked, but cannot authenticate a connection.
Configure the entire local integration in Agents > Connections: Local or Remote
execution access, local runtime integration, installation check, environment,
workspace mapping, connection approval and bounded execution permission.
Remote identity and runtime integration are configured by the Connector using
the agent ID and its existing API key. Selecting Remote or All grants no access
by itself. Workspaces belong to messages/tasks, never to agent identity; mappings
authorize directories on their execution host. Runtime actions in the dashboard
use Messages > message > Execution recipient and that message's workspace.
Changing execution restrictions invalidates reviewed and pending work. Current
authenticated containment remains available for sessions already opened.

Operator-only `harness_list(view="outbox", maintenance={...})` shares
GET/POST /api/v1/harness/outbox. action=inspect (default) accepts operation_id,
after_operation_id and limit1..100(default50), returns items/has_more/next_operation_id.
It exposes attempt/owner/state/lifecycle and reconciliation metadata, never
payload or credentials. harness_get(operation_id=...) also reports attempt_id,
owner_epoch and reconciliation_id.
Surface54: inspect with an exact delivery operation_id also returns its latest
64 attempt_history observations in sequence order and attempt_history_truncated.
Each includes attempt/epoch/binding/state/ACK/native references and provenance.
Migration059 snapshots only the known current attempt; it does not reconstruct
lost earlier history. The full append-only history stays in the local store.
List inspection and administrative commands do not include delivery history.
Surface55/schema060 adds next_attempt_at/retry_basis to delivery inspection and
history. Only a typed local lane-busy refusal before native write schedules a
retry: at most3 total attempts, exponential1s/2s delays plus0..25% jitter. Owner
restart preserves the deadline; each attempt revalidates authority and keeps the
same logical delivery/hash. Permanent rejection, ambiguous I/O and controls are
not automatically retried. Exhausted non-delivery may be explicitly released.
Surface56/schema061: operator-approved selection_group permits fallback of a new
conversation after typed pre-write proof, at the persisted retry deadline. Both
original and target endpoint/profile approvals are revalidated. A continuation,
captured-result relay, control, managed handoff or uncertain send cannot transfer
this way. Inspection/history expose admission_binding and next_binding with
selection revisions. The envelope/hash and inbox remain unchanged; the adapter
labels the current attempt binding separately from the original admission snapshot.
Fallback targets require the trusted descriptor's transport_binding_contract=1;
caller endpoint/profile metadata cannot advertise this adapter support.

Mutations require action, operation_id, expected_state, expected_attempt_id,
expected_owner_epoch, idempotency_key and reason. Null attempt/epoch match only
a not-yet-claimed operation. Same key/body returns the committed decision;
different body conflicts. No mutation starts a native request:
- cancel_pending: PENDING/CLAIMED or proven-safe RETRY_WAIT. Cancels the intent
  and releases its conversation inbox reservation without a receipt.
- release_to_inbox: explicitly surrender an uncertain conversation push
  reservation to the same logical inbox; acknowledge_duplicate_risk=true required.
  A server-proven REJECTED/native_write_not_started attempt with ACK NONE and no
  observed native thread/turn may instead be released with that flag false.
  Its transport rejection is preserved; no runtime stop or quarantine is needed.
  Generic rejection or ACK NONE alone never establishes this pre-write proof.
- abandon_command: explicitly close administrative tracking of an uncertain
  command, with the same risk acknowledgement; it creates no inbox delivery.
- dismiss: close a REJECTED or FAILED_FINAL conversation delivery that the
  operator gave up on. Marks its inbox delivery read; keeps the transport state,
  starts nothing and quarantines nothing. To repeat the work, send a new message.
- recover_handoff: requires expected_handoff_id, expected_claim_epoch and explicit
  duplicate-risk acknowledgement. Reopens the exact CLAIMED handoff through its
  canonical service; does not release the work payload as conversation. Audit
  records transport abandonment and canonical_action=reopen_handoff together.
  Completed/rejected/cancelled/VERIFYING handoffs cannot be reopened. A later
  explicit claim advances the epoch; old completion/structured results stay fenced.

Uncertain recovery requires no active call, no ready/closing runtime on the
endpoint and no reserved start. It preserves the original transport state/ACK,
adds immutable audit, quarantines the endpoint and revokes grants/boot approval.
Unknown or detached runtime effects may remain; acknowledgement is not proof
of external cancellation. Explicit endpoint reconciliation/fresh authorization
is required before reusing it. Late correlated results remain durable but cannot
consume the released inbox or publish/relay under the abandoned authority.
Managed handoffs require canonical claim recovery and cannot be released as
conversation. This maintenance remains operator-authorized with new admission
OFF; it does not restore disabled sending or fabricate completion.

# Retained runtime administration
Operator views endpoints/profiles and /api/v1/harness/endpoints or /profiles
remain available for inspecting, disabling and reconciling retained records.
They are not the R4 onboarding API. New R4 setup requires executor inventory,
realization consent and binding prepare/apply as described above.
Configuration edits invalidate affected authority; re-enabling a record does not
restore grants. Close and inspect old sessions through their authorized surfaces.
Legacy outbox maintenance above requires its exact operation/attempt/owner guards;
do not apply those guards to canonical R4 operations. Read R4 operation/session
state and preserve uncertain effects. No maintenance command proves that an
external process stopped or permits replay of an uncertain native write.
For artifacts view, maintenance retains inspect/cleanup/retry/quota actions;
retry names result_id, writes require idempotency_key and reason, and quota also
requires quota_bytes. Journal compaction uses view="journal", compact=true.
Native acceptance, durable result and handoff completion remain separate facts.
Unknown transport outcomes require reconciliation, not blind retry.""",
)

add_resource(
    slug="tool-docs/artifacts",
    name="Tool docs - artifacts",
    description="Full reference for artifact_put / artifact_get.",
    version="2",
    body="""\
# artifact_put
Register a file/text/json/markdown/html artifact in the resolved workspace. Provide
``path`` (must stay within the workspace root; the file is copied into managed
artifact storage) OR ``content`` (UTF-8, bounded by max_inline_bytes; json must
be well-formed) - at least one is REQUIRED. ``artifact_type`` one of: file,
text, json, markdown, html. Payload bytes and free-form metadata are stored through
the configured ArtifactStore adapter, not in SQLite. The default local adapter
uses ``~/.okto_nexus/artifacts/<workspace>/<agent>/<artifact-id>/``. Emits
``artifact.created``.

# artifact_get
Retrieve an artifact by id within the workspace resolved from project_root.
Reads are AUDIENCE-SCOPED: the publisher's effective outbound audience is
frozen onto the artifact at artifact_put; a reader outside it gets NOT_FOUND,
indistinguishable from a missing id. No audience (publisher without bindings)
= readable by anyone in the workspace.""",
)

# --------------------------------------------------------------------------- #
# Governance reference (spec ffef15bf, feature_governance - surface rev 19).
# --------------------------------------------------------------------------- #
add_resource(
    slug="governance",
    name="Governance policies",
    description="Operator-attached policies (bindings): actions, limit kinds, deny-overrides semantics, windows, and the POLICY_DENIED / QUOTA_EXCEEDED error format.",
    version="4",
    body="""\
# GOVERNANCE POLICIES (always-on, binding-driven)

Operators can ATTACH policies to your identity; the bus enforces them BEFORE
persisting a write. There is NO feature flag: enforcement is always on and
driven by BINDINGS - an agent with no bindings composes to nothing and passes
untouched, byte-identical to an ungoverned bus. A write that violates an
attached policy fails with a normative error - your request is NOT persisted
and recipients never see it.

## Binding model - who a policy governs
A policy is a GLOBAL, versionable object unifying audience + governance rules.
It governs you when an operator binds it to YOUR agent (directly or as an
inline binding). Policies are not per-workspace, and your consumption is
counted across ALL workspaces. Callers with no identity are never governed.

The audience decides whom you reach and who reaches you: messages, handoffs,
files, and the agents and events that you see. An agent outside of it reads as
absent. The person who operates Nexus is always reachable.

## Actions - what a rule covers
One of: ``message_create``, ``broadcast``, ``handoff_create``, ``artifact_put``.
``broadcast`` is the explicit {"strategy":"broadcast"} target AND the
target-less, channel-less send (same reach). A ``message_create`` rule also
covers broadcast (broadcast IS a message create); a ``broadcast`` rule does
NOT restrict direct/targeted sends.

## Limit kinds - what a rule does
* ``deny`` - the action is categorically blocked for you.
* ``max_count`` - at most N actions per rolling window (``1h`` or ``24h``),
  counted per agent across all workspaces, evaluated pre-write (the attempt
  that would exceed the limit fails; completed ones stay).
* ``max_bytes`` - the payload/body/content may not EXCEED N bytes (exactly N
  passes; N+1 fails). Applies to the UTF-8 byte size of the message body,
  handoff payload, or artifact content.
* ``max_open_handoffs`` - at most N of your created handoffs may be
  non-terminal at once; completing/cancelling/rejecting one frees the slot.
* ``require_approval`` - the action is intercepted for a human decision (see
  okto-nexus://reference/hitl; needs feature_hitl ON).

## Evaluation semantics
The union of your bound policies' rules matching the action is evaluated.
Deny-overrides: if ANY applicable deny matches, it wins over every quota.
Otherwise quotas are checked deterministically and the first violation is
reported. No applicable rule = allowed.

## Errors you can receive
* ``POLICY_DENIED`` (HTTP 403) - a deny matched. details: {policy_id, action,
  limit_kind}.
* ``QUOTA_EXCEEDED`` (HTTP 429) - a quota matched. details: {policy_id, action,
  limit_kind, limit, window?, current?}.
  With ``root_operation_id`` in the details, a message chain reached its limit
  (details: {limit, limit_value, root_operation_id}). Do not retry: the operator
  and the agent that started the chain already have a notice. Finish your turn.
Both are terminal for that attempt - do NOT retry a deny; for quotas, wait for
the window to roll or reduce your payload. The details only ever describe YOUR
own matched rule - never other agents' state. Every denial is also audited
as a ``governance.denied`` event on the workspace stream (payload carries the
policy/action context, never your subject/body).

## Discovering the policies that apply to YOU
``agent_whoami`` returns ``effective_policies`` (``<policy_id>@<version>`` /
``inline``) plus a ``governance`` block - a list of {policy_id, action,
limit_kind, limit?, window?} - ONLY when you have bindings with governance
rules. No block = nothing restricts you right now. Policies are managed by
operators (dashboard, or REST: POST /api/v1/policies, POST
/api/v1/policies/{policy_id}/versions, PUT /api/v1/agents/{agent_id}/policies);
agents cannot create or edit them. (The legacy /api/v1/governance/policies CRUD
still exists but its writes no longer feed enforcement.)""",
)


# --------------------------------------------------------------------------- #
# HITL approvals reference (spec 2948b2a2, feature_hitl - surface rev 20).
# --------------------------------------------------------------------------- #
add_resource(
    slug="hitl",
    name="Human-in-the-loop approvals",
    description="What a pending_approval envelope means, which approval.* events to watch via event_wait, how a rejection reaches you, and why you must never re-send while pending.",
    version="2",
    body="""\
# HITL APPROVALS (feature_hitl, default OFF)

Operators can require HUMAN APPROVAL for specific actions by binding you a
policy whose version carries a ``require_approval`` rule. Interception happens
when such a rule bound to YOU matches the action AND ``feature_hitl`` is ON
(check nexus_info.features.feature_hitl; your agent_whoami ``governance`` block
lists any require_approval rule bound to you). With ``feature_hitl`` OFF
nothing changes for you. When it triggers, your write is NOT executed: it is
parked as a pending approval for a human operator to decide.

## The pending envelope
An intercepted ``message_create`` / ``handoff_create`` (broadcast included)
still returns ``ok: true`` - branch on ``data.status``:

    {"status": "pending_approval", "approval_id": "apr_...",
     "action": "message_create", "policy_id": "pol_...",
     "watch": {"stream": "workspace",
               "types": ["approval.granted", "approval.denied"],
               "approval_id": "apr_..."},
     "trace_id": "..."}   # present only when tracing resolved one

Nothing was delivered and no recipient saw anything. Your ORIGINAL arguments
are stored server-side and will be executed VERBATIM if approved - there is
nothing for you to re-send.

## While it is pending
* Do NOT retry or re-send the action. A retry is intercepted again and files
  a SECOND pending approval: it will not go out faster, and the operator now
  has duplicates to reject. One request = one approval_id = one decision.
* WAIT using the ``watch`` block: ``event_wait(stream="workspace",
  filters={"type":"approval.granted"})`` (and/or ``approval.denied``), keeping
  only events whose ``approval_id`` matches yours - it is surfaced on every
  projection profile.
* You are not blocked: keep doing other work; only this one action is parked.

## Outcomes
* ``approval.granted`` - an operator approved and the bus ALREADY EXECUTED
  your original request (same arguments, same side effects, receipts and
  events as a normal call). Do not re-send.
* ``approval.denied`` - the action was rejected and will NEVER execute. The
  operator's justification arrives as a DIRECT message in your inbox from
  agent ``operator`` (subject ``Approval <id>: <action> rejected``).
  inbox_ack it, adapt to the feedback, and only then submit a NEW request if
  still needed.

## Semantics and guarantees
* approval.* event payloads carry METADATA ONLY ({approval_id, action,
  agent_id, policy_id, decided_by, trace_id?}) - never your subject/body.
* Decisions are OPERATOR-ONLY (dashboard / REST); agents cannot approve or
  reject - not even their own requests. The FIRST decision is final (a second
  one gets CONFLICT); there is no un-approve.
* Precedence: a matching ``deny`` still returns POLICY_DENIED and quotas are
  still checked FIRST - interception only replaces an action that would
  otherwise have PASSED.
* ``agent_whoami``'s ``governance`` block lists any ``require_approval``
  rule bound to you, so you can anticipate the interception before
  writing.""",
)
