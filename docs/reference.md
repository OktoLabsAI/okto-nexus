# Technical reference

This page is for people who integrate with Okto Nexus, operate it or change it: the protocol, the
settings, the database and the error codes. To use Nexus, read the [guide](guide/README.md).

| Fact | Value |
|---|---|
| Python | `>=3.11` |
| MCP surface | Use `tools/list` for the active configuration |
| MCP resources | 12 versioned reference resources |
| MCP prompts | 0 |
| Surface revision | 71 |
| Database schema | Read the installed revision through `nexus_info` |
| Storage | Local SQLite/WAL catalog, and artifact files |

- [Agent pre-flight](#agent-pre-flight)
- [Architecture](#architecture)
- [HTTP surfaces and authentication](#http-surfaces-and-authentication)
- [Coordination model](#coordination-model)
- [MCP surface](#mcp-surface)
- [Configuration](#configuration)
- [Operations](#operations)
- [Data model and migrations](#data-model-and-migrations)
- [Errors](#errors)
- [Managed connections](#managed-connections)
- [Troubleshooting](#troubleshooting)
- [Security and limitations](#security-and-limitations)
- [Development](#development)

## Agent pre-flight

Every authenticated agent should do this on its first turn:

1. Call `agent_whoami()`, use the returned `agent_id` consistently, and treat
   its `role` and `communication.content` as the default operating contract.
2. Call `workspace_resolve(project_root=<absolute cwd>)`.
3. Call `session_open(agent_id=<you>, workspace_id=<resolved id>)` and retain
   the returned `session_id` and one-time `session_secret`.
4. Check `inbox_count(agent_id=<you>)`; pull and acknowledge backlog.
5. Anchor monitoring with
   `event_cursor(project_root=..., agent_id=<you>, stream="workspace")`.

The full procedure is available at
`okto-nexus://reference/preflight`.

The role guides responsibilities, operating perspective, and decision
boundaries. The communication block guides tone, format, language, verbosity,
structure, and agent-to-agent as well as user-facing communication. Follow both
unless the user explicitly directs otherwise for the current task or
interaction. That task-scoped override does not modify the Nexus profile or
bypass permissions, policies, guardrails, approvals, communication scope,
safety rules, or higher-priority host instructions. Capabilities are routing
claims, not authorization or persona.

### Direct message

```json
{
  "project_root": "/absolute/path/to/project",
  "from_agent_id": "researcher",
  "subject": "API findings",
  "body": "The endpoint is idempotent; details are attached.",
  "target": {
    "strategy": "direct",
    "agent_id": "implementer"
  },
  "from_session_id": "ses_...",
  "session_secret": "..."
}
```

The response names the resolved recipients and delivery count. The recipient
uses:

```text
inbox_count(agent_id="implementer")
inbox_pull(agent_id="implementer", session_id="ses_...", session_secret="...")
inbox_ack(agent_id="implementer", message_ids=[...],
          session_id="ses_...", session_secret="...")
```

Messages are delivered through the inbox. `event_get` and `event_wait` are
observability tools, not delivery.

### Long-poll

`event_wait` is a snapshot when `timeout_seconds` is omitted, null, or `0`.
Long-poll is explicit:

```text
event_wait(
  project_root="/absolute/path/to/project",
  agent_id="researcher",
  stream="workspace",
  cursor=123,
  timeout_seconds=25,
  profile="summary"
)
```

Always continue from `next_cursor`. The waiter uses SQLite
`PRAGMA data_version` plus bounded sleep polling; HTTP runs the blocking wait
in a worker thread so it does not block the shared event loop.

## Architecture

```text
MCP HTTP              REST / SSE / SPA        CLI
    \                         |                 /
     +----------- inbound adapters and transport auth ----------+
                                      |
                             application services
       identity · messages · inbox · handoffs · events · artifacts
       permissions · policies · approvals · guardrails · memory · health
                                      |
                         domain models and pure rules
                                      |
      +------------------------- outbound ports ---------------------------+
      | SQLite repositories | files/shared.md | waiter | telemetry | embed |
      +--------------------------------------------------------------------+
```

`bootstrap()` resolves configuration, creates the store, applies migrations,
wires repositories, telemetry, embeddings, and approval execution, then seeds
the reserved `operator`, backfills the capability catalog, and creates built-in
permission/communication presets. `create_server()` lazily imports FastMCP and
registers the effective tools and resources. `serve` wraps the same composition
in FastAPI/Uvicorn; `tail` and `admin` are separate CLI adapters.

Important boundaries:

- domain code contains state machines, routing, IDs, and invariants;
- application services own the core coordination use cases; operator
  CRUD/maintenance routes may drive repositories and units of work directly;
- inbound adapters translate MCP, HTTP, SSE, and CLI calls;
- outbound adapters implement SQLite, files, telemetry, tokenization,
  embeddings, and waiting;
- coordination truth is durable in SQLite; bounded process caches are
  implementation details, not authoritative state.

## HTTP surfaces and authentication

| Surface | Direct loopback client | Remote client |
|---|---|---|
| SPA shell/assets | Public | Refused while `dashboard_local_only` is on (default) |
| `/healthz`, info, license | Public | Public |
| Dashboard REST data/control plane | Keyless operator trust | Human operator session, while `dashboard_local_only` is off |
| MCP `/mcp` | Active `nxs_` key required | Active `nxs_` key required |
| MCP `/administration/mcp` | Key of the present request of the Administrator | Refused |
| EPT monitor endpoints | Scoped `nxsept_` accepted | Scoped `nxsept_` accepted |
| Port 8211, for [phones](guide/phones.md) | Phone that you allowed | Phone that you allowed |

MCP-over-HTTP connections always represent an agent. The dashboard/REST loopback trust path represents
the local operator. Browser-origin checks protect mutating operator routes, and
binding to `0.0.0.0` preserves direct loopback access. The trust needs a loopback
peer, a loopback `Host`, and no sign of a proxy. The name that `hostname` shows, its
first part, also with `.local`, and `0.0.0.0` work too, with the port of Nexus, but not
for terminals. Signs of a proxy: HTTP/1.0,
`Forwarded`, `Via`, `X-Forwarded-*`, `X-Original-*`, `X-Real-IP`, `X-Client-IP`,
`X-Cluster-Client-IP`, `True-Client-IP`, `CDN-Loop`, `CF-*` or `Tailscale-*`.
A proxy that shows none of these cannot be recognized, for example nginx 1.29.7 or
later and HAProxy with their defaults, or a plain TCP forward. Never point one at Nexus.
Agent REST/MCP credentials remain separate from UI sessions.

By default, `dashboard_local_only` is on: another computer gets no dashboard page,
and Nexus refuses its operator sign-in and operator sessions with
`DASHBOARD_LOCAL_ONLY` (403). Agent keys, MCP, `/v1`, EPTs and the
port for connected computers do not change. A window that calls the network address
of Nexus on the same computer is local for this rule, and still needs the sign-in.
While the option is on, only the computer of Nexus can change it, also with a key of
`operator`.

For remote UI access, open the dashboard locally at `http://127.0.0.1:8202`,
clear **Open Nexus only on this computer** under **Advanced → System settings**,
then set a username and password under **Operator access**. Remote
browsers use **Operator sign-in**, not an agent API key. Passwords require at
least 12 characters and are salted and hashed. Sessions expire after eight
hours and use HttpOnly, SameSite cookies (Secure over HTTPS). Sign out revokes
the session; changing the password revokes all sessions. Local access can reset
a forgotten password; remote changes require the current password.
The separate `operator-auth.db` in the Nexus home stores credential hashes,
session hashes, and bounded human-action audit records, without agent keys.
Startup no longer issues an agent key for dashboard login. `okto-nexus serve` has
no HTTPS, so use an [SSH tunnel](guide/settings.md#use-everything-also-from-another-network)
across a network that you do not trust.

### Phones

While `mobile_app_enabled` is off (default), Nexus does nothing for phones. While it is on, port 8211 is open as long as a
phone is connected to this Nexus, or you connect one. It uses TLS 1.3 with the certificate of the port for computers.

- A phone proves its own key and gets a session for at most 24 hours. Sessions end with Nexus.
- The port answers `/phone/v1/*` and the fixed list of calls that the mobile app uses, and refuses everything else. With them the
  phone is the person at this computer, also for terminals and the Administrator, and also while `dashboard_local_only` is on. No
  header can make a request look like that. The audit shows `phone <id>`.
- A file that an agent uploaded goes to the phone in pieces while Nexus reads it, and one `Range` can ask for a part. A phone loads
  at most two files at the same time, beside its four connections for everything else. A download ends when you remove the phone,
  when you switch the mobile app off, when Nexus stops, or when the phone takes less than about half a megabyte of it in 90 seconds.
- Each change has a number (`Okto-Command`) and a time (`Okto-Time`). Nexus keeps the number and its answer for 24 hours, so a
  change that arrives twice runs once, and one that is older than 30 seconds does not run.
- Away from home, the phones use a relay: a server that passes on encrypted bytes. It sees the network addresses, the times and the amount
  of data. Nexus opens an outgoing connection to it, only while the port must be open.
- With `mobile_sign_in_address`, a person signs in on the page **Phones** (code flow with PKCE, return to `/phones/signed-in` on
  `127.0.0.1`, `localhost` or `[::1]`). The service then gives this computer a ticket for some days and the names of the relays. Nexus
  proves its own key for each next ticket and keeps no token of the account. Before somebody selects **Sign in**, Nexus never
  contacts the service, and later only when a phone needs the relay. The file `phones/sign-in.json` in the home of Nexus has this
  key, the ticket and the e-mail address. **Sign out** deletes it, and a reset of the database does not. Each sign-in makes a new
  key, and ends the sessions of all phones, so that they learn the relays at their next entry at home.
- With `mobile_server_address`, Nexus uses this relay and there is no sign-in. The number that the relay knows belongs to the key
  `phones/relay-key.pem` in the home of Nexus, and the page **Phones** shows it.
- After you remove a phone, its access ends at once. The port and the connection to the relay stay until the phone knows it, for at
  most seven days, so that the phone can delete its data.
- `mobile_app_enabled` changes only where Nexus also opens terminals, and only there a person can sign in or out. A phone, the
  Administrator and a key of `operator` from another computer cannot do it. Who resets all settings switches the app off,
  also from there.

Permanent agent keys can authenticate REST and MCP, but helper monitors should
receive only a short-lived ephemeral poll token (`nxsept_...`). EPTs are bound
to the issuing session, agent, and workspace and are accepted only as
`Authorization: Bearer nxsept_...`; query `api_key` and `x-api-key` are rejected
for this token type. The bearer is valid only on:

- `GET /api/v1/events` and `GET /api/v1/events/cursor`;
- `GET /api/v1/inbox/count` and `GET /api/v1/inbox/peek`.

They cannot call MCP or mutate state.

## Coordination model

### Workspaces, agents, and sessions

- Agents are global identities; workspaces represent canonical project roots.
- An agent can have one group, a name that puts agents together in the lists of the person. It is the field `group` of
  `GET /api/v1/agents` and `GET /api/v1/consoles` (a name or null). `POST /api/v1/consoles`,
  `PUT /api/v1/consoles/{id}/profile`, `POST /api/v1/agents` and `PATCH /api/v1/agents/{id}` accept it: without the field nothing
  changes, and null or an empty text removes the group. `PUT /api/v1/agents/group` with
  `{"agents": ["id"], "group": "Backend"}` sets it for 1 to 200 agents, for all or for none of them. A name has 1 to 40 characters
  in one line. Names that differ only in upper and lower case are one group, and the spelling that other agents have stays. No rule
  uses it. It is not the agent group of guardrails. A phone may make these calls too, except `POST` and `PATCH` of `/agents`.
- Only an agent with **Create other agents** knows groups, with the tools `agent_options`, `agent_create`, `agent_update` and
  `agent_group_set` (1 to 50 agents, for all or for none of them). They show and change only the agent itself, the agents that
  `agent_list` shows to it and the ones that it created. Any other agent does not exist for them, and its group neither. With the key
  of an agent, `GET /api/v1/agents` and `GET /api/v1/agents/{id}` always say `null`.
- Most coordination tools accept `project_root`.
- `session_open` and `shared_md_render` consume a resolved `workspace_id`.
- An authenticated agent can update only its own profile with
  `agent_register`, subject to `identity.update_profile` and
  `identity.update_capabilities`. Operators create identities.
- Authenticated discovery is reachability-scoped. `agent_list` and
  `agent_get` hide unreachable peers and say in `you_can` what the caller can do
  with each visible one; `capability_list` returns the complete catalog but
  filters owner identities.
- `workspace_list` is permission-gated; absolute paths require a separate
  permission.
- Cross-workspace errors are intentionally operation-specific:
  `WORKSPACE_MISMATCH` for ownership guards, `NOT_FOUND` for hidden artifact or
  memory reads, and `DEPENDENCY_NOT_FOUND` for dependency creation.

Presence is explicit. A session is considered present while its heartbeat is
within `presence_ttl_seconds`. A trust-sensitive write advances the heartbeat
only when it authenticates with that session's credentials; in
`trust_mode=open`, a credential-free write advances no session. Read-only tools
do not heartbeat. Call `session_heartbeat` during long read-only or idle periods
and `session_close` when finished.

### Messages and inboxes

`message_create` persists one message and resolves recipients at send time.
Each recipient gets a durable delivery row in its global inbox. The lanes are:

| Lane | Meaning |
|---|---|
| `unread` | Available to pull |
| `delivered` | Pulled and protected by an in-flight lease |
| `read` | Acknowledged, or a read receipt that was pulled |
| `parked` | Dead-lettered after exhausting delivery claims; not redelivered automatically. `inbox_ack` still moves it to `read` |

Attention shows each `parked` delivery to the operator, who can answer it there
or in the phone app. **Send again** makes the same delivery `unread` again, with
five new tries. No copy of the message appears. The recipient gets it in the same
way as a new message: through its connection, through its terminal, or through a
`message.created` event for this recipient only, with `sent_again: true`. A
message that started no turn the first time (sent with `no_reply`, a result, or a
notice of Nexus) starts none now.
**Dismiss** moves the delivery to `read` without `message.read` and without a
receipt to the sender. Nexus then emits `message.dismissed` for the operator.
`message_status` shows `read` in both cases, so only `message.read` or a receipt
proves that the agent confirmed the message.

An expired `delivered` lease becomes pullable again. Delivery is therefore
at-least-once until acknowledgement. `message_status` lets the sender inspect
each recipient's lane. Every pull/redelivery emits `message.delivered`; ack
emits `message.read`. By default, ack also sends one synthetic read-receipt
message to the sender; receipts do not recursively create receipts.
`inbox_pull` returns a read receipt once, already `read`: it has no lease, needs
no ack and emits no event. Only Nexus writes them: `message_create` refuses a
JSON body under a subject that starts with `read receipt: ` or
`runtime processing receipt: `.

Channels are organizational labels, not ACLs or delivery mechanisms. Access
still intersects with permissions, policy, guardrails, and communication
reachability. Message retention can remove aged messages and their deliveries,
including unread or in-flight rows, so durability is bounded by configured
retention and explicit database reset.

### Communication intent

Choose the coordination mechanism by intended outcome: if another agent is
expected to perform work or produce a deliverable, create a handoff. If the
recipient only needs to know something or reply, use a message.

- **Handoff — executable work.** Any request to execute, investigate, change,
  build, test, review, validate, or otherwise produce a deliverable must use
  `handoff_create`; a direct message must not be its sole record. Target the
  intended assignee directly when known, or use a capability, role, tag, mixed,
  broadcast, or direct-with-fallback target when the first eligible claimant
  should own the work. The handoff is the canonical, operator-visible record of
  ownership, lifecycle, result, and verification. Include the objective,
  context, scope, constraints, and expected deliverable; add acceptance
  criteria, dependencies, and a verifier when applicable and the corresponding
  `feature_verification` / `feature_dag` flag is enabled. Those fields are
  rejected while their feature is off.
- **Broadcast message — shared alignment.** Use it for shared context,
  decisions, announcements, discoveries, risk or blocker alerts, and general
  alignment across every selected reachable recipient. It informs recipients
  but assigns no owner and creates no task lifecycle. If anyone is expected to
  act, create one or more handoffs.
- **Direct message — conversation and informal coordination.** Use it for
  status checks, questions, clarifications, acknowledgements, focused context
  exchange, and informal coordination. It may discuss an existing handoff, but
  new executable work requires a handoff; reference that handoff in the
  conversation. Use `handoff_get` for canonical lifecycle state and direct
  messages for contextual updates or blocker explanations.

A broadcast message is informational fan-out to many recipients. A handoff
with a `broadcast` target is a claim pool for one executor. If several agents
must produce independent results, create separate handoffs.

### Routing

There are seven strategies:

| Strategy | Descriptor | Notes |
|---|---|---|
| `direct` | `{"strategy":"direct","agent_id":"a"}` | One named identity |
| `capability` | `{"strategy":"capability","capability":"review"}` | One or any of several registered capabilities |
| `role` | `{"strategy":"role","role":"reviewer"}` | Exact role match |
| `tag` | `{"strategy":"tag","selector":{"team":["platform"]}}` | Registered tag selector |
| `broadcast` | `{"strategy":"broadcast"}` | Present workspace agents for messages; globally registered eligible agents for handoffs |
| `mixed` | `{"strategy":"mixed","rules":[...]}` | Non-empty union of non-broadcast rules |
| `direct_with_fallback` | direct plus `fallback_after_seconds` and optional `fallback` | Handoffs only |

Messages support direct, capability, role, tag, broadcast, and mixed.
Omitting a message target means broadcast. Handoffs require an explicit target
and additionally support direct-with-fallback.

Tag selectors use AND across keys and OR across values. Rich
`In`/`NotIn`/`Exists`/`DoesNotExist` expressions are also supported.
Capability and tag names fail closed against operator-managed catalogs.

Target resolution is intersected with presence where applicable and with the
caller's effective communication reach/audience (its own scope and the audience
of each attached policy; the operator is always reachable). Separate enforcement layers
then allow, deny, limit, or intercept the write:

- per-agent permissions and recipient/rate limits;
- versioned policy action rules and quotas;
- content guardrails;
- optional HITL approval interception.

A channel itself adds no ACL. Visibility controls who may see an item;
eligibility controls who may claim it.

### Event log

Events are immutable after insertion during normal operation. `event_id` is
globally monotonic and never reused. Retention may delete old rows, so retained
history can contain gaps.

Streams are `workspace`, `agent`, and `handoff`. Supported filters are
`type`, `agent_id`, `task_id`, `handoff_id`, and `trace_id`. Authenticated event
reads require `events.read` and omit actors outside the caller's communication
reach, except the caller's own and system events.

Response profiles:

| Profile | Behavior |
|---|---|
| `default` | Safe trim: preserves contextual fields while removing empty or duplicated data; oversized event payloads can yield a follow-up hint |
| `summary` | Aggressive projection: omits heavy bodies/payloads and returns follow-up hints |
| `full` | Raw debugging escape hatch |

`event_get` is non-blocking. `event_cursor` returns the current end in O(1).
`event_wait` long-polls only when `timeout_seconds > 0`. Dashboard SSE already
provides operator UI updates; agent monitoring remains MCP polling/long-poll or
the EPT read-only REST plane.

### Handoffs

```text
OPEN      -> CLAIMED
OPEN      -> REJECTED | CANCELLED
CLAIMED   -> COMPLETED
CLAIMED   -> VERIFYING        when acceptance criteria exist
CLAIMED   -> REJECTED         claimant rejects
CLAIMED   -> OPEN             lease expires, or the claimant's session ended
VERIFYING -> COMPLETED        verifier passes
VERIFYING -> CLAIMED          verifier fails; executor reworks
```

Only one agent wins `handoff_claim`. A claim returns the confidential payload.
Available-list responses omit payload; `handoff_get` includes it only for the
claimant. Events and synthetic notifications never carry the payload.

A claim made inside a managed session belongs to that session. When Nexus has a
proof that the session stopped, it reopens the handoff without waiting for the
lease, emits `handoff.recovered` and tells the creator. The next session of the
same agent can claim it at once, with a new `claim_epoch`. This applies to local
and Connector sessions. A Connector host that is offline gives no proof, so its
claims wait for the lease. A claim made with an agent key has no session and also
waits for the lease.

With `feature_verification=true`, creation may include
`acceptance_criteria` and `verify_by`. The verifier may read the handoff, also
when it is private. In the dashboard, the operator can decide in place of the
verifier. The executor cannot verify its own result. A failed verdict persists
feedback, returns the handoff to `CLAIMED`, and renews the lease.

With `feature_dag=true`, creation may include `depends_on`. The persisted
status remains `OPEN`, but blockedness is derived. Blocked items are excluded
from `handoff_list_available` and claim returns `DEPENDENCY_NOT_MET` until every
dependency is `COMPLETED`.

### Artifacts and `shared.md`

Artifacts are published as `text`/`json`/`markdown`/`html` content or imported from a
workspace-contained file. Path containment is checked after canonical
resolution; escapes return `PATH_OUTSIDE_WORKSPACE`. Text content is bounded by
`max_inline_bytes`.

Payload bytes and free-form metadata do not live in SQLite. The database keeps
only the minimal searchable and authorization catalog. The default local
`ArtifactStore` adapter writes each payload and its `manifest.json` below
`~/.okto_nexus/artifacts/<workspace>/<agent>/<artifact-id>/`. Imported files
are copied into that managed location, so the artifact survives later changes
to the original workspace file. The dashboard's **Files** page pages
through the managed payload catalog, filters by one or more producing agents
and a production date interval, and previews or downloads the selected payload.

The publisher's effective outbound audience is frozen on the artifact. The
same audience controls `artifact.created` visibility and `artifact_get`.
Unauthorized, cross-workspace, and missing reads all return `NOT_FOUND`.

`shared_md_render` atomically rewrites a derived workspace `shared.md` with four
fixed sections: relevant agents/sessions, open tasks, open handoffs, and recent
events. It never becomes the source of truth and never renders handoff payloads.
Authenticated callers need `shared_md.render`.

### Permissions, policies, guardrails, and approvals

The operator control plane manages:

- permission presets and per-agent effective permissions;
- capability/tag catalogs and communication scopes;
- versioned attachable policies with deny-overrides and quota windows;
- versioned communication guidance returned privately by `agent_whoami`;
- agent groups and versioned guardrails assigned by scope and priority;
- one-shot HITL approval decisions and operator steering.

Guardrail denials persist scrubbed metadata, not rejected raw content. When
`feature_hitl=true` and a policy requires approval, `message_create` or
`handoff_create` may return `status: "pending_approval"`. Do not resend the
action; watch the returned approval ID.

### Opt-in features

All seven flags default to off:

| Flag | Effect |
|---|---|
| `feature_trace` | Accept and project `trace_id` correlation |
| `feature_hitl` | Enable new `require_approval` interception |
| `feature_verification` | Enable handoff acceptance criteria and verdicts |
| `feature_dag` | Enable handoff dependencies |
| `feature_memory` | Register three memory MCP tools and show Memory UI; restart required |
| `feature_health` | Enable `coordination_health` MCP execution |
| `feature_replay` | Enable REST replay export |

Nuances:

- approval history and decisions remain available when interception is off;
- disabling verification or DAG blocks new contracts/dependencies, while
  already persisted workflow state remains enforceable and decidable;
- workspace health REST remains available when the MCP health flag is off;
- CLI replay export is operator-shell access and is not gated by
  `feature_replay`;
- memory REST supports operator curation independently, but MCP memory tools
  are registered only when the flag is on at startup.

### Chain limits

Each root message has limits for the chain that it starts. A new root copies
the values when the hub creates it. A change in **Settings** applies to new
roots only. A cap error returns `QUOTA_EXCEEDED` to the caller. Its details give
`limit`, `limit_value` and `root_operation_id`.

| Setting | Default | Range | Env var | Flag |
|---|---|---|---|---|
| `max_relay_depth` | 4 | 0 to 64 | `OKTO_NEXUS_MAX_RELAY_DEPTH` | `--max-relay-depth` |
| `max_generated_messages_per_root` | 32 | 1 to 4096 | `OKTO_NEXUS_MAX_GENERATED_MESSAGES_PER_ROOT` | `--max-generated-messages-per-root` |
| `max_executions_per_root` | 16 | 1 to 1024 | `OKTO_NEXUS_MAX_EXECUTIONS_PER_ROOT` | `--max-executions-per-root` |
| `root_deadline_seconds` | 1800 | 1 to 86400 | `OKTO_NEXUS_ROOT_DEADLINE_SECONDS` | `--root-deadline-seconds` |

- `max_relay_depth` stops agents that relay work to each other without end.
- `max_generated_messages_per_root` limits the messages that agents add to one
  chain.
- `max_executions_per_root` limits the work that one root can start.
- `root_deadline_seconds` closes a chain that runs too long.

When a chain reaches a limit, Nexus sends one inbox message to the operator and
one to the agent that started the chain. The agent that hit the limit gets the
error instead. The message names the limit, its value and the setting to change.
**Conversations** shows it in the conversation with the agent that stopped. It starts
no agent turn. To continue the work, send a new message: it starts a new chain.

## MCP surface

HTTP MCP publishes the tools enabled by the startup configuration. Use
`tools/list` and `nexus_info` for the effective surface and resource revisions.
Memory adds three tools; enabled harness integration adds the runtime
tools listed below. Nexus MCP stdio is no longer supported.

| Area | Tools |
|---|---|
| Metadata | `nexus_info` |
| Identity/workspace | `workspace_resolve`, `agent_register`, `agent_whoami`, `session_open`, `session_heartbeat`, `session_close`, `workspace_list`, `agent_list`, `agent_get`, `capability_list` |
| Events | `event_get`, `event_cursor`, `event_wait` |
| Messages/channels | `message_create`, `channel_create`, `channel_list`, `message_get`, `message_list`, `message_wait` |
| Inbox | `inbox_pull`, `inbox_ack`, `inbox_extend`, `inbox_peek`, `inbox_count`, `inbox_history`, `message_status` |
| Handoffs | `handoff_create`, `handoff_list_available`, `handoff_claim`, `handoff_complete`, `handoff_verify`, `handoff_reject`, `handoff_cancel`, `handoff_get` |
| Artifacts | `artifact_put`, `artifact_get` |
| Derived view | `shared_md_render` |
| Health | `coordination_health` |
| Catalog | `tag_list` |
| Ephemeral monitor tokens | `poll_token_issue`, `poll_token_renew`, `poll_token_revoke` |
| Creating agents | `agent_options`, `agent_create`, `agent_update`, `agent_group_set`, for an agent with **Create other agents** |
| Durable requests | `coordination_request_get` |
| Optional memory | `memory_put`, `memory_get`, `memory_search` |
| Optional runtime | `harness_list`, `harness_open`, `harness_send`, `harness_steer`, `harness_interrupt`, `harness_close`, `harness_get`, `harness_event_list`, `runtime_input_list`, `runtime_input_respond` |

`message_get`, `message_list`, and `message_wait` are intentional migration
shims. They return `MIGRATED` with replacements in the inbox/event surface
instead of failing as unknown tools.

`coordination_health` stays registered but returns `VALIDATION_ERROR` while
`feature_health` is off. `memory_put/get/search` are absent until
`feature_memory` is enabled and the server restarts.

Session credentials are trust-sensitive on:

- `message_create`;
- `handoff_claim/complete/verify/reject/cancel`;
- `inbox_pull/ack/extend`;
- `memory_put` when published.

In `trust_mode=open` they are optional but validated if supplied. In
`trust_mode=strict` they are required. `poll_token_issue/renew/revoke` always
require a valid `session_id` and `session_secret` in both modes.

### Versioned MCP resources

| URI | Version |
|---|---:|
| `okto-nexus://reference/preflight` | 4 |
| `okto-nexus://reference/communication` | 4 |
| `okto-nexus://reference/monitoring` | 5 |
| `okto-nexus://reference/target-grammar` | 5 |
| `okto-nexus://reference/tool-docs/messages` | 9 |
| `okto-nexus://reference/tool-docs/inbox` | 6 |
| `okto-nexus://reference/tool-docs/events` | 3 |
| `okto-nexus://reference/tool-docs/handoff` | 8 |
| `okto-nexus://reference/tool-docs/identity` | 33 |
| `okto-nexus://reference/tool-docs/artifacts` | 2 |
| `okto-nexus://reference/governance` | 4 |
| `okto-nexus://reference/hitl` | 2 |

`nexus_info` reports package/schema/surface versions, the URI-to-version map,
and effective feature flags. Use that live metadata instead of assuming a
cached surface.

### Response envelope

Successful tools return:

```json
{
  "ok": true,
  "data": {}
}
```

Failures return:

```json
{
  "ok": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Human-readable explanation"
  }
}
```

Transient SQLite lock/busy failures use `DB_ERROR` with
`details.retryable=true`.

## Configuration

For `serve` settings managed by the runtime catalog, effective precedence is:

```text
CLI flag > environment variable > stored dashboard override > default
```

Within the shared bootstrap there is no stored layer, so precedence is
`CLI > env > default`. Unknown flags, missing values, invalid enums, and
out-of-range numbers fail closed with `CONFIG_ERROR`. Boolean CLI flags take
an explicit value such as `--feature-trace true`.

### Core runtime

| Environment | CLI | Default | Notes |
|---|---|---:|---|
| `OKTO_NEXUS_HOME` | `--home` | `~/.okto_nexus` | Runtime data directory |
| `OKTO_NEXUS_DB_PATH` | `--db-path` | `{home}/nexus.db` | SQLite database |
| `OKTO_NEXUS_BUSY_TIMEOUT_MS` | `--busy-timeout-ms` | 5000 | Minimum 0 |
| `OKTO_NEXUS_POLL_INTERVAL_MS` | `--poll-interval-ms` | 200 | Waiter interval; minimum 1 |
| `OKTO_NEXUS_RUNTIME_IDLE_INTERVAL_MS` | `--runtime-idle-interval-ms` | 1000 | Longest sleep of the serve runtime loops when no work is pending; 100 to 60000 |
| `OKTO_NEXUS_MAX_WAIT_TIMEOUT_SECONDS` | `--max-wait-timeout-seconds` | 30 | Server wait ceiling; minimum 0 |
| `OKTO_NEXUS_HANDOFF_LEASE_TTL_SECONDS` | `--handoff-lease-ttl-seconds` | 3600 | Minimum 1 |
| `OKTO_NEXUS_MAX_INLINE_BYTES` | `--max-inline-bytes` | 65536 | Inline artifact/content limit |
| `OKTO_NEXUS_INBOX_LEASE_TTL_SECONDS` | `--inbox-lease-ttl-seconds` | 300 | Minimum 1 |
| `OKTO_NEXUS_SESSION_STALE_TTL_SECONDS` | `--session-stale-ttl-seconds` | 60 | Derived stale threshold |
| `OKTO_NEXUS_PRESENCE_TTL_SECONDS` | `--presence-ttl-seconds` | 1800 | Broadcast/tag presence window |
| `OKTO_NEXUS_SESSION_REAP_SECONDS` | `--session-reap-seconds` | 86400 | Opportunistic stale close |
| `OKTO_NEXUS_MAX_SHARED_MD_EVENTS` | `--max-shared-md-events` | 1000 | Render ceiling |
| `OKTO_NEXUS_MAX_EVENT_LIMIT` | `--max-event-limit` | 1000 | Event page ceiling |
| `OKTO_NEXUS_POLL_TOKEN_TTL_SECONDS` | `--poll-token-ttl-seconds` | 3600 | Minimum 60 |
| `OKTO_NEXUS_TRUST_MODE` | `--trust-mode` | `open` | `open` or `strict` |
| `OKTO_NEXUS_EMBEDDING_MODE` | `--embedding-mode` | `off` | `off`, `stub`, or `local` |
| `OKTO_NEXUS_INBOX_READ_RECEIPTS` | `--inbox-read-receipts` | `true` | Sender inbox receipts |
| `OKTO_NEXUS_META_HARNESS_RECEIPT_DISPLAY` | `--meta-harness-receipt-display` | `inline` | `inline` flags or legacy `timeline` messages |
| `OKTO_NEXUS_EXPOSE_WORKSPACE_PATH` | `--expose-workspace-path` | `false` | Operator REST/dashboard path disclosure |
| `OKTO_NEXUS_AUTO_PRUNE_ON_START` | `--auto-prune-on-start` | `false` | One bounded best-effort startup pass |

### Agents, handoffs and attention

| Environment | CLI | Default | Notes |
|---|---|---:|---|
| `OKTO_NEXUS_HANDOFF_NOTIFY_EXPIRY` | `--handoff-notify-expiry` | `true` | Tell the creator and the previous claimant when a lease expires |
| `OKTO_NEXUS_HANDOFF_SILENCE_WARN_FRACTION` | `--handoff-silence-warn-fraction` | 0.5 | Part of the lease without a message to the creator, before one warning; 0 to 1, 0 turns it off |
| `OKTO_NEXUS_DELIVERY_COALESCE` | `--delivery-coalesce` | `off` | `same_sender` joins the unsent messages of one sender to a busy agent |
| `OKTO_NEXUS_ATTENTION_UNCLAIMED_SECONDS` | `--attention-unclaimed-seconds` | 300 | Time before an open handoff without a claimant needs attention; 0 to 86400, 0 turns it off |
| `OKTO_NEXUS_ATTENTION_DISCONNECTED_SECONDS` | `--attention-disconnected-seconds` | 300 | The same for a disconnected executor with pending work |
| `OKTO_NEXUS_CONNECTION_KEY_TTL_SECONDS` | `--connection-key-ttl-seconds` | 86400 | Life of a new connection key; 0 to 315360000, 0 is unlimited |
| `OKTO_NEXUS_REMOTE_MACHINE_POLICY` | `--remote-machine-policy` | `manual` | Another computer asks for the same agent: `manual`, `deny` or `auto_replace` |
| `OKTO_NEXUS_RUNTIME_UPDATE_POLICY` | `--runtime-update-policy` | `review` | A runtime has a newer build: `review` holds it, `follow` adopts it |
| `OKTO_NEXUS_DASHBOARD_LOCAL_ONLY` | `--dashboard-local-only` | `true` | Open the dashboard only on the computer that runs Nexus |
| `OKTO_NEXUS_CONSOLE_MESSAGE_CHOICE` | `--console-message-choice` | `false` | Show **Receive messages at once** in the form of an agent |
| `OKTO_NEXUS_MOBILE_APP_ENABLED` | `--mobile-app-enabled` | `false` | Enable the [mobile app](guide/phones.md). Applies at once |

The limits of one message chain are in [Chain limits](#chain-limits).

### Retention

| Environment | CLI | Default | Minimum |
|---|---|---:|---:|
| `OKTO_NEXUS_RETENTION_EVENTS_KEEP_DAYS` | `--retention-events-keep-days` | 30 | 0 |
| `OKTO_NEXUS_RETENTION_READ_DELIVERIES_KEEP_DAYS` | `--retention-read-deliveries-keep-days` | 14 | 0 |
| `OKTO_NEXUS_RETENTION_CLOSED_SESSIONS_KEEP_DAYS` | `--retention-closed-sessions-keep-days` | 7 | 0 |
| `OKTO_NEXUS_RETENTION_MESSAGES_KEEP_DAYS` | `--retention-messages-keep-days` | 30 | 7 |

Pruning removes aged events, `read` deliveries, `closed` sessions, and messages
older than the message window. Message retention is pure-age: it can remove
unread, in-flight, or parked messages and cascades to their deliveries and
embeddings. Handoffs and other non-message live rows are not age-pruned.

### Metrics

| Environment | CLI | Default | Notes |
|---|---|---:|---|
| `OKTO_NEXUS_METRICS_MODE` | `--metrics-mode` | `disabled` | `disabled`, `local_only`, `anonymous_beacon` |
| `OKTO_NEXUS_METRICS_DIR` | `--metrics-dir` | `{home}/metrics` | Local telemetry JSONL/state |
| `OKTO_NEXUS_METRICS_BEACON_URL` | `--metrics-beacon-url` | `https://nexus-metrics.oktolabs.ai` | Used only in beacon mode |
| `OKTO_NEXUS_TRANSPORT_SECURITY` | `--transport-security` | `http_https` | `http_https`: HTTP/HTTPS and WS/WSS; `https_only`: HTTPS/WSS only |
| `OKTO_NEXUS_METRICS_RETENTION_DAYS` | `--metrics-retention-days` | 30 | Minimum 0 |
| `OKTO_NEXUS_METRICS_PUBLISH_INTERVAL_SECONDS` | `--metrics-publish-interval-seconds` | 3600 | Minimum 60 |

**Settings → Expert settings → Security → Transport security** controls the same global policy for the UI,
HTTP APIs, MCP, and runtime WebSocket links. HTTP and WS are allowed over LAN
by default; credentials and binding approvals are still required. `https_only`
rejects plaintext requests, including loopback, with `TLS_REQUIRED` (HTTP 403).
Configure TLS at the ASGI server before enabling this mode. This setting does
not install certificates or enable TLS on the listener. It takes effect for new
requests and connections; restart to close existing streams. Only the trusted
ASGI scheme is used: raw client forwarding headers cannot bypass this policy.

Metrics are opt-in. Local mode stores bounded per-event metadata; beacon mode
publishes aggregate hourly counts only. Message bodies, prompts, workspace file
paths, coordination IDs, keys, tokens, URLs, and stack traces are excluded.
Local telemetry JSONL is not currently pruned automatically; operators must
manage those files even though `metrics_retention_days` is validated and
exposed in configuration.

### Feature flags

| Environment | CLI | Default |
|---|---|---:|
| `OKTO_NEXUS_FEATURE_TRACE` | `--feature-trace` | `false` |
| `OKTO_NEXUS_FEATURE_HITL` | `--feature-hitl` | `false` |
| `OKTO_NEXUS_FEATURE_VERIFICATION` | `--feature-verification` | `false` |
| `OKTO_NEXUS_FEATURE_DAG` | `--feature-dag` | `false` |
| `OKTO_NEXUS_FEATURE_MEMORY` | `--feature-memory` | `false` |
| `OKTO_NEXUS_FEATURE_HEALTH` | `--feature-health` | `false` |
| `OKTO_NEXUS_FEATURE_REPLAY` | `--feature-replay` | `false` |
| `OKTO_NEXUS_FEATURE_HARNESS_INTEGRATIONS` | `--feature-harness-integrations` | `true` |
| `OKTO_NEXUS_FEATURE_ATTENTION` | `--feature-attention` | `true` |
| `OKTO_NEXUS_FEATURE_OBSERVATIONS` | `--feature-observations` | `false` |

`feature_memory` changes tool registration and requires restart/reconnect.
`feature_harness_integrations` also needs a restart to publish its MCP tools.
The other flags gate live behavior.

### External observations

These limits apply when `feature_observations` is on.

| Environment | CLI | Default | Notes |
|---|---|---:|---|
| `OKTO_NEXUS_OBSERVATION_MAX_VALID_FOR_SECONDS` | `--observation-max-valid-for-seconds` | 3600 | Longest validity of a report; 1 to 3600 |
| `OKTO_NEXUS_OBSERVATION_FUTURE_TOLERANCE_SECONDS` | `--observation-future-tolerance-seconds` | 30 | Allowed clock difference; 0 to 300 |
| `OKTO_NEXUS_OBSERVATION_SOURCE_STALE_SECONDS` | `--observation-source-stale-seconds` | 30 | Time without a report before a source is stale; 1 to 3600 |
| `OKTO_NEXUS_OBSERVATION_SOURCE_RATE_PER_MINUTE` | `--observation-source-rate-per-minute` | 60 | Reports of one source; 1 to 6000 |
| `OKTO_NEXUS_OBSERVATION_SOURCE_BURST` | `--observation-source-burst` | 20 | Burst of one source; 1 to 1024 |
| `OKTO_NEXUS_OBSERVATION_AGENT_RATE_PER_MINUTE` | `--observation-agent-rate-per-minute` | 1920 | Reports of all sources of one agent; 1 to 60000 |
| `OKTO_NEXUS_OBSERVATION_AGENT_BURST` | `--observation-agent-burst` | 80 | Burst of all sources of one agent; 1 to 4096 |
| `OKTO_NEXUS_OBSERVATION_INSTALLATION_RATE_PER_MINUTE` | `--observation-installation-rate-per-minute` | 8192 | Reports in this Nexus; 1 to 600000 |
| `OKTO_NEXUS_OBSERVATION_INSTALLATION_BURST` | `--observation-installation-burst` | 512 | Burst in this Nexus; 1 to 16384 |
| `OKTO_NEXUS_OBSERVATION_MAX_SOURCES_PER_AGENT` | `--observation-max-sources-per-agent` | 32 | Sources of one agent; 1 to 1024 |
| `OKTO_NEXUS_OBSERVATION_MAX_SOURCES` | `--observation-max-sources` | 4096 | Sources in this Nexus; 1 to 65536 |
| `OKTO_NEXUS_OBSERVATION_MAX_INSTANCES` | `--observation-max-instances` | 4096 | Observed instances in this Nexus; 1 to 65536 |
| `OKTO_NEXUS_OBSERVATION_MAX_CORRELATION_RECORDS` | `--observation-max-correlation-records` | 4096 | Correlation records, with the cleared ones; 1 to 65536 |
| `OKTO_NEXUS_OBSERVATION_MAX_TOKENS_PER_SOURCE` | `--observation-max-tokens-per-source` | 8 | Active publish credentials of one source; 1 to 64 |
| `OKTO_NEXUS_OBSERVATION_EVENT_RETENTION_DAYS` | `--observation-event-retention-days` | 7 | Days to keep the reports; 1 to 90 |
| `OKTO_NEXUS_OBSERVATION_MAX_EVENTS` | `--observation-max-events` | 20000 | Reports to keep; 1 to 1000000 |

### Serve-only and transport-specific settings

The dashboard does not change these. Restart Nexus to apply them.

| Environment | CLI | Default | Scope |
|---|---|---:|---|
| `OKTO_NEXUS_PORT` | `--port` | 8202 | `serve` |
| `OKTO_NEXUS_HOST` | `--host` | `0.0.0.0` | `serve` |
| `OKTO_NEXUS_MACHINE_PORT` | `--machine-port` | 8210 | Port for [other computers](guide/computers.md) |
| `OKTO_NEXUS_MACHINE_HOST` | `--machine-host` | `0.0.0.0` | Address of that port |
| `OKTO_NEXUS_MOBILE_PORT` | `--mobile-port` | 8211 | Port for [phones](guide/phones.md) |
| `OKTO_NEXUS_MOBILE_HOST` | `--mobile-host` | `0.0.0.0` | Address of that port. The QR code shows it, unless it is `0.0.0.0` |
| `OKTO_NEXUS_MOBILE_SIGN_IN_ADDRESS` | `--mobile-sign-in-address` | empty | Service for the sign-in of the mobile app, for example `tickets.example.com`. Empty: no sign-in, and the app works only in the local network |
| `OKTO_NEXUS_MOBILE_SERVER_ADDRESS` | `--mobile-server-address` | empty | An own relay for the mobile app, for example `relay1.example.com`. With it, there is no sign-in |
| `OKTO_NEXUS_MOBILE_SERVER_TICKET` | `--mobile-server-ticket` | empty | Ticket for the own relay, if its list does not have the number of this computer. Use the variable: other users of this computer can see a flag |
| `OKTO_NEXUS_MOBILE_SERVER_CA` | `--mobile-server-ca` | empty | File with the certificate authority of an own relay or an own sign-in service |
| `OKTO_NEXUS_CONSOLE_REMOTE_ENABLED` | `--console-remote-enabled` | `false` | Open terminals and the Administrator from another computer over HTTPS. It also needs `OKTO_NEXUS_DASHBOARD_LOCAL_ONLY=false`. `okto-nexus serve` has no HTTPS, so use an SSH tunnel |
| `OKTO_NEXUS_RUNTIME_RECOVERY_INTERVAL_SECONDS` | `--runtime-recovery-interval-seconds` | 30 | Time between attempts to recover runtimes; 1 to 86400 |
| `OKTO_NEXUS_RUNTIME_HANDOFF_AUTO_CLAIM_ENABLED` | `--runtime-handoff-auto-claim-enabled` | `true` | Agents that allow it can claim handoffs by themselves |
| `OKTO_NEXUS_RUNTIME_SESSION_INTERACTION_ENABLED` | `--runtime-session-interaction-enabled` | `false` | Send input to one exact session |
| `OKTO_NEXUS_MAX_NEW_ROOTS_PER_AGENT_PER_MINUTE` | `--max-new-roots-per-agent-per-minute` | 32 | New message chains of one agent; 1 to 4096 |
| `OKTO_NEXUS_MAX_NEW_ROOTS_PER_WORKSPACE_PER_MINUTE` | `--max-new-roots-per-workspace-per-minute` | 128 | New message chains in one workspace; 1 to 16384 |
| `OKTO_NEXUS_LOG_LEVEL` | `--log-level` | `warning` | `critical` through `trace` |
| — | `--project-root` | `.` | Initial dashboard workspace |
| `OKTO_NEXUS_NO_BANNER` | — | unset | Suppress serve banner |

## Operations

### CLI commands

| Command | Purpose |
|---|---|
| `okto-nexus` | Show CLI help |
| `okto-nexus --version` | Show the installed version |
| `okto-nexus serve` | Start MCP HTTP, REST, SSE, and dashboard |
| `okto-nexus service <action>` | [Manage the local Server: status, logs, start, stop, install and upgrade](service-lifecycle.md) |
| `okto-nexus connect` | [Review a local project connection with a new or existing identity](terminal-connect.md) |
| `okto-nexus codex`, `claude`, `pi` | [Connect one harness to a project in one step](quick-connect.md) |
| `okto-nexus session list`, `open`, `attach`, `resume` | [Select and open a session of a connected harness](terminal-work.md) |
| `okto-nexus init --mode participant` | [Review an existing identity's external MCP configuration](terminal-participant.md) |
| `okto-nexus participant launch`, `remove` | [Launch a client with its protected credential, or remove this setup](terminal-participant.md) |
| `okto-nexus participant smoke` | [Review an optional directed exchange and a separately consented handoff](terminal-cooperation.md) |
| `okto-nexus doctor` | [Inspect service, authority, connection and work evidence independently](terminal-doctor.md) |
| `okto-nexus preset` | [Review optional preset evolution while preserving personalized settings](terminal-preset.md) |
| `okto-nexus work` | [Submit work, observe results and answer native requests from the terminal](terminal-work.md) |
| `okto-nexus message send`, `handoff create/wait`, `request inspect` | [Send coordination with durable request IDs and passive completion observation](terminal-coordination.md) |
| `okto-nexus observe herdr bind`, `run`, `status` | [Publish optional external activity observations](herdr-observer.md) |
| `okto-nexus operator login`, `status`, `logout`, `approval` | [Use an operator session from the terminal](terminal-operator.md) |
| `okto-nexus provider-credentials <set\|remove> --home PATH --agent-id ID --reference REF [--secret-stdin]` | Manage provider secrets |
| `okto-nexus tail` | Operator NDJSON follower over the event service |
| `okto-nexus admin backup --db-path PATH --output DIR` | [Create a consistent database backup before migration](harness-integrations/r4-operations.md) |
| `okto-nexus admin migrate-execution --db-path PATH --backup DIR [--batch-size N]` | [Backfill one legacy catalog batch without activating execution](harness-integrations/r4-operations.md) |
| `okto-nexus admin shutdown --url URL [--timeout-seconds N]` | Request Server shutdown. The first deadline is 50 seconds by default |
| `okto-nexus admin shutdown-status --url URL` | Inspect Server shutdown |
| `okto-nexus admin prune` | Enforce retention, optionally vacuum |
| `okto-nexus admin issue-keys` | Add keys to legacy keyless identities |
| `okto-nexus admin export` | Export a workspace replay stream as NDJSON |
| `okto-nexus admin migrate-mcp-entry` | Migrate one selected Nexus stdio config entry to HTTP |

The [operator attention API](attention.md) projects canonical pending work,
results and maintenance conditions with shared seen/snooze preferences and SSE
invalidation. Its dashboard page and badge are tracked separately in PR-07.

Use `--help` on every command for the full argument grammar.

The optional [Operational Home](operational-home.md) brings logical work,
canonical decisions and results into one workspace-scoped view. Open it in
**Advanced → Managed connections → Work**.

### Tail

```bash
okto-nexus tail \
  --project-root /absolute/path/to/project \
  --agent-id observer \
  --stream workspace \
  --from latest
```

`tail` applies per-agent event visibility. An optional `--cursor-file` belongs
to that consumer only; corrupted checkpoints fail closed.

### Retention

Start with a dry run:

```bash
okto-nexus admin prune \
  --project-root /absolute/path/to/project \
  --dry-run
```

Then execute:

```bash
okto-nexus admin prune \
  --project-root /absolute/path/to/project \
  --messages-keep-days 30 \
  --vacuum
```

Retention spans the whole shared store even though `--project-root` is
validated as the command anchor. `--vacuum` is the only option that compacts
freed pages on disk. There is no always-running coordination reaper;
`auto_prune_on_start` is a bounded opportunistic pass.

### Issue legacy keys

```bash
okto-nexus admin issue-keys \
  --project-root /absolute/path/to/project
```

This is additive and idempotent. Existing keys are never rotated. Newly issued
plaintext keys are printed once.

### Replay export

```bash
okto-nexus admin export \
  --project-root /absolute/path/to/project \
  --trace-id trc_... \
  --output nexus-events.ndjson
```

The first line is a manifest; subsequent lines are raw events ordered by
`event_id`. CLI export is operator-shell access and remains available even
when the REST replay flag is off.

### Selected MCP config migration

Set `OKTO_NEXUS_MCP_KEY` in the operator environment to the selected agent's
existing `nxs_` key. The command never issues or rotates a key. Plan a change
to one explicitly chosen entry:

```bash
okto-nexus admin migrate-mcp-entry --config /path/to/.mcp.json \
  --entry okto-nexus --url http://127.0.0.1:8202/mcp
```

Review the redacted diff summary and its full `expected_sha256`, then apply
with `--apply --expected-sha256 <reviewed-hash>`. The command backs up the
original file and refuses concurrent edits. Other `mcpServers` entries retain
their values. It rejects entries with environment values or unknown fields
that need a manual migration.

### Ephemeral monitor token

An authenticated agent can call `poll_token_issue`, give only the returned
`nxsept_...` token and base URL to a read-only helper, renew it before expiry,
and revoke it on teardown. The raw token is returned only on issue/renew.

## Data model and migrations

The core coordination tables include:

| Area | Tables |
|---|---|
| Core coordination | `schema_migrations`, `workspaces`, `agents`, `sessions`, `events`, `channels`, `messages`, `tasks`, `handoffs`, `artifacts`, `message_deliveries` |
| Settings/security/catalogs | `settings`, `permission_presets`, `tag_keys`, `tag_values`, `capability_names`, `ephemeral_poll_tokens` |
| Search and memory | `message_embeddings`, `memories`, `memory_embeddings` |
| Governance/workflows | `governance_policies`, `approvals`, `handoff_dependencies`, `policies`, `policy_versions`, `agent_policy_bindings`, `comm_presets`, `comm_preset_versions`, `agent_comm_binding`, `agent_groups`, `agent_group_members`, `guardrails`, `guardrail_versions`, `guardrail_assignments` |

Not every table is workspace-scoped: agents and catalogs are global, inbox
deliveries are keyed by recipient identity, and bindings/control-plane records
have their own ownership rules.

Migrations are embedded in the package and applied in order. The following list
describes the early coordination migrations; it is not the complete R4 schema:

- **001–008:** core schema, close metadata, handoff payload/result, presence,
  durable inbox deliveries, leases, and session secrets;
- **009–015:** API keys, settings, permissions, embeddings, tags/scopes,
  capability catalog, and trace IDs;
- **016–021:** governance, approvals, verification, dependencies, memory, and
  health/event indexes;
- **022–026:** versioned attachable policies, communication presets, display
  colors, groups/guardrails, and ephemeral poll tokens.

Automatic runtime recovery is enabled by default under **Settings → Expert settings → Connections**.
Recovery scheduling and delivery defaults come from Core's `RuntimeAutomation`
API, also used by Connector CLI. Nexus retains its transactional inbox and
authorization checks; the embedded host does not maintain a separate retry policy.

Connector clients can test reachability without credentials using `GET /v1/reach`
or `okto-nexus-connector reach --server <base-url>`. The public, read-only endpoint
returns the installed `server_version`, installed `server_core_version` (or
`null` if Core is absent), and `minimum_cli_version`. The minimum CLI version is
maintained in `application/reach.py` with the supported management contract.
On restart, Nexus reconciles retained local sessions against Core ownership,
resource-release and event-history proofs before admitting new work. A dispatch
refusal that provably never called Core does not require a nonexistent session
journal. Previously submitted messages are never automatically replayed.

New messages arriving during recovery stay unclaimed in a durable queue.
**Advanced → History → Execution records** shows them with
`WAITING_FOR_RUNTIME_RECOVERY`; MCP can still consume them.
Before admission, Nexus revalidates the original sender credentials and current
execution authorization. Recovery uses five retries with bounded backoff. An
unresolved message changes to `RECOVERY_ATTENTION_REQUIRED` there after bounded
queue checks. The same page has the recovery diagnostics. Disabling the
global option stops automatic retries and deferred delivery; it does not grant
permission to reuse uncertain sessions. Changes to the Core installation or its
inventory may still require reviewing the connection configuration.

Nexus refuses to run against an unsupported newer schema. Runtime SQLite
databases and their WAL/SHM/journal sidecars are ignored and must not be
committed.

## Errors

The domain/MCP contract has a closed catalog of 29 canonical codes:

| Area | Codes |
|---|---|
| Workspace | `WORKSPACE_REQUIRED`, `WORKSPACE_UNRESOLVED`, `WORKSPACE_MISMATCH` |
| Validation/identity | `VALIDATION_ERROR`, `NOT_FOUND`, `NOT_OWNER`, `PERMISSION_DENIED` |
| Catalog/control plane | `TAG_IN_USE`, `CAPABILITY_IN_USE`, `POLICY_IN_USE`, `COMM_PRESET_IN_USE` |
| Governance | `POLICY_DENIED`, `QUOTA_EXCEEDED`, `GUARDRAIL_DENIED`, `CONFLICT` |
| Dependencies/state | `DEPENDENCY_NOT_FOUND`, `DEPENDENCY_NOT_MET`, `INVALID_TRANSITION`, `INVALID_STREAM` |
| Handoffs | `HANDOFF_ALREADY_CLAIMED`, `NOT_ELIGIBLE_TO_CLAIM` |
| Content/path | `CONTENT_TOO_LARGE`, `PATH_OUTSIDE_WORKSPACE` |
| Infrastructure | `CONFIG_ERROR`, `MIGRATION_ERROR`, `DB_ERROR`, `RENDER_ERROR` |
| Compatibility/internal | `MIGRATED`, `INTERNAL_ERROR` |

REST adapters also use transport-specific codes such as `AUTH_FAILED`,
`CROSS_ORIGIN_BLOCKED`, `DASHBOARD_LOCAL_ONLY`, `INVALID_PARAM`, `INVALID_WINDOW`,
`INVALID_SETTING`, `EMBEDDINGS_UNAVAILABLE`, and `INTERNAL`. The port for phones also uses `COMMAND_INVALID`,
`COMMAND_EXPIRED`, `COMMAND_REUSED`, `COMMAND_RUNNING`, `COMMAND_INTERRUPTED`, and `SHUTTING_DOWN`.

## Managed connections

Managed connections are agents that Nexus starts through an agent key, with time limits and approvals.
Persistent agents do not need them. For their setup, use the
[operations guide](harness-integrations/r4-operations.md). The [acceptance ledger](../plans/r4_execution/acceptance_inventory.json)
and the [evidence index](harness-integrations/evidence-index.md) say what is qualified on which platform.

### Run harness teams

A worker that runs under a harness needs four things before the hub starts
its work from a broadcast handoff. Each item below is a separate gate.

1. Discovery roots. Pass them to `serve`:
   - `--harness-root P` approves one installation root. Repeat the flag for
     each trusted directory. The hub accepts at most 32 roots.
   - `--pi-install-root P` and `--pi-node P` set the Pi installation. Use
     both flags together. Use `--pi-node` only for a Node executable.
   - Each path must be absolute and must exist. The hub resolves symbolic
     links and uses the resolved path. A path that does not resolve is
     refused at startup. The flags do not add directories to PATH.
2. Execution grant. The agent needs a current grant with the `execute_work`
   action. Finding an installation does not give authority.
3. Agent opt-in. Set `broadcast_handoff_auto_claim` for the agent, or for the
   global default, in the runtime policy. The default is off for each agent.
4. Startup gate. The hub starts auto-claim only when both
   `runtime_handoff_auto_claim_enabled` (default true; env
   `OKTO_NEXUS_RUNTIME_HANDOFF_AUTO_CLAIM_ENABLED`) and
   `feature_harness_integrations` (default true) are on. If one is off,
   the hub does not start new work. Recovery of existing work continues.

Details: [R4 operations guide](harness-integrations/r4-operations.md).

### One-shot runtime sessions and MCP presets

Select `one_shot` in the runtime session policy to create one single-use session
per call. Global capacity defaults and independent agent overrides configure
parallel executions, unused warm instances, queue size, overflow rejection,
queue timeout and execution timeout. Set the parallel limit to **0** for no
pool-specific ceiling; the host resource budget still applies. Warm instances
must be fewer than a finite parallel limit: for example, 10 parallel and 5 warm. Starting and closing
instances still occupy capacity; a successful response remains successful if
resource cleanup needs another attempt. Queued calls run before replenishment.

Each instance is claimed independently. Pool openings have a separate bounded
dispatch budget, so slow replenishment cannot hold up ready sessions. Capacity
is released only after confirmed disposal, never merely because a call ended
or timed out. The connection wizard saves these settings on **Next**.

Warm-up reserves the full deficit in one maintenance pass and starts independent
opens in parallel, within host and transport credits. Calls arriving during
warm-up reserve capacity without binding to a cold process: the oldest compatible
caller receives the next ready instance. A slower opening cannot pin that caller
while another compatible instance sits idle. No productive turn is sent until
the resource is ready; cancellation and waiting deadlines remain durable.

The pool and queue use hexagonal boundaries: `domain/resource_pool.py` contains
the rules, `application/resource_pool.py` coordinates them through the ports in
`application/resource_pool_ports.py`, and `adapters/outbound/sqlite/resource_pool.py`
provides the internal durable implementation. `bootstrap/resource_pool.py`
wires these adapters. Local and remote runtimes use the same allocation service;
process operations continue through the authorized execution outbox.
A future distributed adapter must atomically couple dequeue, capacity claims
and outcomes with the execution outbox, preserving idempotency and fenced
disposal. Replacing storage does not change the pool rules; a broker alone is
not a substitute for this transactional contract.

The agent settings show occupied capacity, queued calls, recent outcomes and
cancellation controls. Capacity refusals return directly to the caller;
broadcast responses identify refused recipients separately. Later failures
create a correlated private inbox message for the original caller, including
execution stage, possible effects and retry safety. These notices are durable
coordination messages; they do not automatically start a new agent turn.

Runtime harness settings also accept an MCP preset with `stdio` or `http`
servers. Presets compose with the existing **inherit global MCPs** setting:
an entry replaces the same inherited name, a disabled entry removes it, and
Nexus integrations remain reserved. Use approved execution-host `env_refs`
or `header_refs` for credentials, rather than literal secrets. Paths resolve
on that host, including when using a remote Connector. Codex and Claude use
their native MCP integration; Pi receives tools through a session-owned MCP
bridge. A preset change applies to new sessions and retires incompatible unused
warm instances. Resetting history with agent preservation keeps these settings.

Implementation evidence is tracked in `plans/one_shot_mcp/ledger.json`.


### Automatic inventory revalidation

Authenticated host inventory publications automatically revalidate configured
runtime connections. Core version changes and changes to unrelated installations
do not require repeating agent setup when the selected installation evidence and
runtime contract remain identical. Original bindings, permissions, grants, and
running-session identities are preserved. Fresh inventory is still required.

The Execution log shows `INVENTORY_REVALIDATED` or `INVENTORY_REVIEW_REQUIRED` per
connection. Changed or missing installations, changed execution capabilities, or
missing historical evidence require review. Legacy embedded connections can use
their retained, digest-verified local installation record as the baseline.
Version observations survive a Core upgrade only for the exact same host source
and platform; current Core still evaluates runtime support and containment.

### Remote machine approval and connection status

Remote approvals are scoped to the agent and its registered Connector machine
identity (`connector_id` / `executor_id`), not its hostname or IP address.
**Settings → Expert settings → Security → Remote machine policy** defaults to **Require approval** when
another machine requests the same agent. The operator can select **Deny another
machine** or **Accept and revoke previous machine** instead. The first machine
always requires approval. A reviewed replacement revokes the previous machine's
endpoints, grants, binding tickets and session capabilities atomically.

Automatic replacement retains the approved harness preferences and the original
grant expiry and consumed action count. It cannot widen tool access or renew an
exhausted authorization. Ambiguous prior connections require manual review.

Connector onboarding is asynchronous: after submitting the request, the CLI
returns and its daemon completes the connection after approval, including after
a daemon restart. No operator key is needed on the remote computer. Use
`okto-nexus-connector status` (or `--json status`) for each configured connection's
current state. The authenticated `GET /v1/connections/status` endpoint reports
only connections belonging to the calling agent, without credentials or paths.

### Global harness MCPs

See [global harness MCP inheritance](global-mcps.md) for global defaults,
agent/harness overrides and local/remote host behavior.

## Troubleshooting

### `event_wait` returns immediately

Pass `timeout_seconds > 0`. Omitted, null, and zero are snapshots by design.

### An agent misses broadcasts

Check that it opened a session in the correct resolved workspace and continues
to heartbeat. Read-only event/inbox checks do not advance presence.

### A direct peer is missing from discovery

Authenticated discovery is filtered by communication reachability. Inspect the
caller's outbound and the peer's inbound communication scopes/tags in the
dashboard.

### Capability or tag targeting fails

Create the capability/tag value in **Advanced → Rules → Tags and capabilities** first. Catalog validation is
fail-closed.

### Memory tools are absent

Set `feature_memory=true` and restart/reconnect. Unlike live behavior flags,
this flag changes MCP tool registration.

### Semantic search is unavailable

Use `embedding_mode=stub` or install the embeddings/serve extra and use
`embedding_mode=local`. `off` intentionally disables search.

### `DB_ERROR` reports a lock

If `details.retryable=true`, retry the same call after the competing writer
commits. Avoid opening the runtime SQLite file with tools that hold long write
transactions.

### The hub says another server already owns the home

`serve` holds `{home}/nexus.serve.lock` and refuses a second server using that
same home. Stop the other hub or choose a different `--home`; changing only
`--db-path` does not change the lock scope.

### The port is already in use

A second hub on the same port stops with this message:

```text
[okto-nexus] PORT_IN_USE: cannot bind the configured HTTP endpoint. Inspect the selected address and port before explicitly retrying.
```

Stop the program that uses the port, or choose another one with `--port` (or
`OKTO_NEXUS_PORT`): `okto-nexus serve --port 8203`. Then change the port in the
URL of each MCP client. This is not the lock of the section above: `Another
Server owns this home or database` is about the same `--home`, and another port
does not solve it.

### Workspace path is rejected

Pass an existing absolute path. Nexus canonicalizes the real path before
deriving the workspace ID and validating artifact containment.

### A monitor cannot mutate state

That is expected for `nxsept_` tokens. They are intentionally read-only and
accepted only on the four monitor endpoints.

### Cached docs appear stale

Call `nexus_info` and compare `surface_revision` and `resource_versions` before
reusing cached MCP reference content.

## Security and limitations

Report vulnerabilities privately according to [SECURITY.md](../SECURITY.md). Do
not include vulnerability details, credentials, tokens, or private workspace
data in a public issue.

- Nexus is designed for local or controlled single-tenant coordination, not as
  a public multi-tenant broker.
- It does not terminate TLS. From another network, use an SSH tunnel to the
  loopback address. Do not put a reverse proxy in front of it.
- Health, info and license are public. The dashboard shell is public only while
  `dashboard_local_only` is off. Data/control REST requires authentication
  outside loopback.
- API keys are hash-only at rest and shown once. Regeneration invalidates the
  old key immediately.
- Session secrets are stored in plaintext in the local SQLite database; anyone
  who can read that file is inside the session trust boundary.
- Channels are labels, not security boundaries.
- SQLite is the only built-in coordination store. There is no Redis,
  PostgreSQL, or cloud broker adapter.
- There is no always-running coordination scheduler/reaper. Expiry is checked
  opportunistically and retention runs manually or at startup when enabled.
- The HTTP server does use worker threads/tasks for operational needs such as
  blocking waits and telemetry; “no scheduler” does not mean “no threads.”
- Message durability is bounded by message retention and explicit reset.
- Memory is experimental and changes the MCP surface at startup.
- Artifact file references are confined to the canonical workspace.
- Avoid committing runtime databases, sidecars, metrics output, and local
  secrets to version control.

## Development

```bash
uv sync --extra dev
uv run pytest -q
```

For the complete HTTP/embedding environment:

```bash
uv sync --extra serve --extra dev
uv run pytest -q
```

Frontend:

```bash
cd frontend
npm ci
npm run build
```

The build writes packaged static assets under
`src/okto_nexus/adapters/inbound/http/static/`.

Release checks:

```bash
uv lock --check
uv build --out-dir dist/release-X.Y.Z
uvx twine check \
  dist/release-X.Y.Z/okto_nexus-X.Y.Z-py3-none-any.whl \
  dist/release-X.Y.Z/okto_nexus-X.Y.Z.tar.gz
```

Publish only explicitly named current-version artifacts. The top-level
`dist/` may contain older builds.

### Project layout

```text
src/okto_nexus/
  adapters/
    inbound/
      cli/                  serve, tail, admin
      http/                 FastAPI, REST, SSE, packaged SPA
      mcp/                  HTTP server, resources, projections, configured tools
    outbound/
      sqlite/               repositories and migrations adapter
      embedding/            optional semantic provider
      file/ sharedmd/       artifact and derived-view I/O
      telemetry/ tokenizer/ metrics support
  application/              use cases and ports
  domain/                   entities, routing, state machines, policies
  migrations/               numbered SQL migrations
  testing/                  reusable test/replay harnesses
frontend/                    React dashboard source
tests/                       unit, contract, integration, replay tests
docs/design/                 architecture and design records
pyproject.toml               package metadata and extras
uv.lock                      reproducible dependency lock
```
