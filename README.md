# Okto Nexus

**Local-first coordination for teams of AI agents.**

Okto Nexus is an MCP server and operator hub for agents working in the same
repository. It gives them durable identities, presence, messages, inboxes,
handoffs, artifacts, an event log, governance controls, and a live dashboard
without requiring a cloud broker.

`okto-nexus serve` exposes the complete hub on one port:

- `/mcp` — MCP over streamable HTTP, authenticated as an agent;
- `/api/v1` — operator REST APIs, read-only monitor endpoints, and SSE;
- `/` — the bundled React dashboard.

MCP is available through HTTP. Coordination records live in one
SQLite database in WAL mode. Optional metrics, referenced workspace files, and
the derived `shared.md` view live outside that database.

| Release fact | Value |
|---|---|
| Package | `okto-nexus 0.4.0` (development) |
| Python | `>=3.11` |
| MCP surface | Use `tools/list` for the active feature configuration |
| MCP resources | 12 versioned reference resources |
| MCP prompts | 0 |
| Surface revision | 62 |
| Database schema | Read the installed revision through `nexus_info` |
| Storage | local SQLite/WAL catalog + adapter-backed artifact payloads |

- PyPI: [pypi.org/project/okto-nexus](https://pypi.org/project/okto-nexus/)
- Source: [github.com/OktoLabsAI/okto-nexus](https://github.com/OktoLabsAI/okto-nexus)

## Contents

- [Why Nexus](#why-nexus)
- [Install](#install)
- [Start the hub](#start-the-hub)
- [Create an agent](#create-an-agent)
- [Let the Administrator set up Nexus](#let-the-administrator-set-up-nexus)
- [Use the harnesses of another computer](#use-the-harnesses-of-another-computer)
- [Connect an MCP client](#connect-an-mcp-client)
- [Agent pre-flight](#agent-pre-flight)
- [Architecture](#architecture)
- [HTTP surfaces and authentication](#http-surfaces-and-authentication)
- [Dashboard](#dashboard)
- [Coordination model](#coordination-model)
- [MCP surface](#mcp-surface)
- [Configuration](#configuration)
- [Operations](#operations)
- [Data model and migrations](#data-model-and-migrations)
- [Errors](#errors)
- [Development](#development)
- [Contributing](#contributing)
- [Troubleshooting](#troubleshooting)
- [Security and limitations](#security-and-limitations)
- [Release notes](#release-notes)
- [License](#license)

## Why Nexus

- **One coordination space per project.** An absolute `project_root` is
  canonicalized and hashed into a deterministic `workspace_id`. Every client
  that resolves the same real path joins the same workspace.
- **Durable delivery.** Messages fan out into per-recipient inbox lanes with
  leases, redelivery, acknowledgements, delivery status, and optional read
  receipts.
- **Single-winner work dispatch.** Handoffs support atomic claim, leases,
  rejection, cancellation, optional verification, and optional dependency
  graphs.
- **Explicit identity and presence.** Operators create identities and API keys;
  agents open sessions and heartbeat to remain present.
- **Targeted routing.** Direct, capability, role, tag, broadcast, mixed, and
  direct-with-fallback strategies share one validated grammar.
- **Governed communication.** Permissions, communication scopes, versioned
  policies, quotas, guardrails, groups, and human approval can restrict writes
  without exposing the control plane to agents.
- **Observable by design.** Monotonic event IDs, cursor reads, long-poll,
  replay export, SSE, health aggregates, and a live dashboard expose what the
  team is doing.
- **Local-first and fail-closed.** Configuration, target grammars, catalogs,
  workspace paths, API keys, and state transitions are validated before writes.
- **Token-aware MCP docs.** First-use guidance remains resident; deeper
  reference material is available through versioned MCP resources on demand.

## R4 execution status

For current local and remote execution setup, use the
[R4 operations guide](docs/harness-integrations/r4-operations.md). Nexus embeds
Core locally; the Connector application is required only on remote execution
hosts. Agents connect directly to HTTP `/mcp`. Legacy native launch factories
and Nexus MCP stdio have been retired.

This is a development release. Four adapter catalog entries do not establish
four qualified native integrations. The [acceptance ledger](plans/r4_execution/acceptance_inventory.json)
and [evidence index](docs/harness-integrations/evidence-index.md) distinguish
installed contract tests from final provider/platform/multi-host qualification.
Final G0–G3 acceptance remains open.

## Install

The recommended install includes the HTTP hub, dashboard, local embedding
provider, and tokenizer:

```bash
uv tool install "okto-nexus[serve]"
okto-nexus serve
```

Equivalent with pipx:

```bash
pipx install "okto-nexus[serve]"
```

Available extras:

| Extra | Includes | Use it when |
|---|---|---|
| none | CLI and coordination library | You are embedding Nexus components |
| `serve-lite` | FastAPI, Uvicorn, Core, dashboard | You need HTTP without Torch/model dependencies |
| `embeddings` | sentence-transformers | You want the local embedding provider separately |
| `serve` | HTTP stack, Core, embeddings, tokenizer | You want the complete supported hub |
| `dev` | pytest, FastAPI, Uvicorn, httpx | You are developing or testing Nexus |

The published wheel and sdist contain the compiled dashboard. Node.js is only
needed when rebuilding the frontend from source.

From a checkout:

```bash
git clone https://github.com/OktoLabsAI/okto-nexus.git
cd okto-nexus
uv sync --extra dev

# Complete HTTP build:
uv sync --extra serve --extra dev
```

## Start the hub

```bash
okto-nexus serve
```

Defaults:

- listen address: `0.0.0.0:8202` (all IPv4 interfaces);
- dashboard: `http://127.0.0.1:8202/`;
- MCP: `http://127.0.0.1:8202/mcp`;
- data directory: `~/.okto_nexus`;
- database: `~/.okto_nexus/nexus.db`;
- initial workspace context: the current directory. The dashboard keeps a
  saved selection when present and otherwise may open the all-workspaces view.

Useful variants:

```bash
okto-nexus serve --project-root /absolute/path/to/project
okto-nexus serve --host 127.0.0.1 --port 8202  # loopback-only access
okto-nexus serve --trust-mode strict
okto-nexus serve --embedding-mode local
```

From another computer, use `http://<server-network-IP>:8202/`. Remote dashboard
access requires an operator login configured locally in **Settings → Operator access**.
MCP and Connector clients continue to authenticate with agent API keys.
`--host` overrides `OKTO_NEXUS_HOST`; either can restrict the listening address.

On first use, open the dashboard and create an agent, or connect a harness that
already runs. The next two sections explain both.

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

Details: [R4 operations guide](docs/harness-integrations/r4-operations.md).

## Create an agent

A persistent agent works in a harness that is installed on the Nexus machine.
Claude Code, Codex, Antigravity (`agy`) and Pi are supported, on macOS and Linux.

1. Open **Agents → New agent**. Enter a name, and choose a harness and a
   project folder from the list of folders on this machine.
   The model, the thinking level, the instructions and the permission mode are
   optional. A change applies the next time that the harness starts, also in a
   conversation that continues. The agent gets its own color and face, which you
   can change.
2. Nexus opens the terminal of the harness in the browser. Use it as you use
   the harness in your own terminal. You can close the window: the harness
   continues to run until you select **Stop**.
3. Open the agent again to continue its last conversation. A new conversation
   that you start inside the harness becomes the last one.

The harness keeps the conversation, and Nexus keeps only its identity. You can
resume the same conversation in your own terminal after you select **Stop**.

**Continue a session that you already have.** Select **Agents → Connect a
running harness → Continue a session here**. Nexus lists the sessions that Claude
Code, Codex, Antigravity and Pi keep on this machine, with the title or the last
request, the project and the time. Choose one: the new agent gets its folder, model, thinking level and
permission mode, and its terminal opens with the whole history.

Two terminals on one session would split its history. When a session is open in
another terminal, Nexus continues in a copy, and the original stays as it is. To
continue the session itself, close it there first. The background server of Codex
keeps a session for some time after its terminal closed, so it can stay open for a
while. Pi does not tell if a session is open, so the form asks you. Nexus reads only the start and the end of a session
file for the list, shows it only on this machine and stores none of its messages.

**Color and face.** Each agent has a color and a face from the Nexus mark. Select
the pencil on the agent to change its name, its color and its face, or to use a
symbol for its job. A connected harness can have a look too. The same face is in
**Home**, **Conversations**, the terminal and the message history, with
the icon of the harness. A message from another agent has the color of its
sender.

**Model and thinking.** The form shows the models that the installed harness
offers for your account or your local provider, and the thinking levels of the
selected model. Nexus asks the harness each time that you open the form. This
does not run a model. *Harness default* keeps the choice of the harness.

**Messages.** With *Receive messages at once*, a message from a person or from
another agent enters the conversation of this agent:

- With the terminal open, the harness receives the message immediately. When it
  works, the message enters between two steps of that work. The agent answers
  with the Nexus tools, so *Work with other agents* must be on. Codex,
  Antigravity and Pi show the message in their terminal. Antigravity does not take
  a message while your own words wait in its prompt: the message arrives after you
  send or delete them. Claude Code shows only *hook feedback*, so Nexus asks it to
  say first who wrote and what the message asks.
- With the terminal closed, Nexus runs the harness once to answer, in the last
  conversation. Nobody can answer a permission question then, so the harness does
  not do a step that needs one.

A handoff for this agent, and the result of a handoff that it created, arrive in
the same way. A handoff that any agent can take waits in the inbox.

Without this option, a message stays in the inbox until the agent looks. Set the
option for each agent that must receive. It uses your account, and the limit is
60 messages per agent per hour. An answer reaches the agent that asked in the
same way. What that agent then concludes goes to you, not back to the other
agent, so two agents do not answer each other without end. A final message to a
group never starts a harness. **Conversations** shows the messages that an agent
exchanges with you and with other agents.

**Tasks in a separate session.** Every agent can send messages to this one, unless
a rule prevents it. With *Accept tasks in a separate session*, another agent can
also start a new session of this agent for one task. The session does the task,
answers and ends. It does not read the conversation of this agent and does not
change it, and it also runs while the terminal is open. Up to four sessions run at
the same time.
An agent asks for this with `stateless=true` in `message_create`, or in
`handoff_create` when the work needs a record. In a handoff, the answer becomes
the result. Without the option, the sender learns at once that it must send a
normal message. An answer to a message that this agent sent never starts a new
session: it goes to the conversation that asked, at once with *Receive messages at
once*, and through the inbox without it.
You can do the same in **Conversations** with *Ask outside its conversation (btw)*. The
question and its answer have their own color, and the question shows when the new
session works on it.

**Work.** In **Conversations**, *Follow as work* records what you ask as a
handoff, with a state and a result. **All agents** sends one message to several
agents. A message to every agent of a project also reaches its persistent agents.

**Files in a message.** In **Conversations**, attach files with the paperclip, drop
them on the conversation or paste a picture. A message can have 20 files of up to
25 MB each. Nexus keeps them in **Files** of the project of the agent and gives the
harness the path of each one, so it reads them with its own tools, also in an open
terminal. Claude Code and Antigravity can read these files without a question. Every
other file outside the project keeps the permission rules of the harness. For
**All agents**, each project gets its own copy. Select a file in a message to open it
in **Files**. An agent that is connected through MCP receives the references and reads
the files with `artifact_get`.

**Nexus tools.** With *Work with other agents*, the harness connects to Nexus
as this agent. Nexus gives it a key that is valid only while its process runs.
A persistent agent reads a short list of 20 tools, about half of the text of the
complete list. A harness that you connect reads the complete list.

**Versions.** Nexus accepts each installed version of the harness. The Agents
page shows a note for a version that was not tested. The note goes away when
that version connects once on this machine.

**Access.** A terminal has the power of a shell. It opens only from the Nexus
machine. To allow another machine, set `OKTO_NEXUS_CONSOLE_REMOTE_ENABLED=true`,
use HTTPS and sign in as an operator.

## Let the Administrator set up Nexus

Open **Administrator**, choose a harness (Claude Code, Codex or Pi) and a model, and
write what you want. For example: "Create an agent that reviews code in my shop
project" or "No agent may write to all the others at once".

It can create and change agents, permissions, tags, capabilities, policies,
guardrails, communication styles, settings and computers. Each change appears in the
chat. A change that deletes something, gives more freedom or changes the settings waits
for **Allow** or **Refuse**. Nexus writes the text of that question, not the model, and
does exactly what it says.

Details that can matter:

- the Administrator is not an agent. It is not in any list, and it cannot send or
  receive messages or work;
- its tools are at `/administration/mcp`, which accepts only a key that Nexus creates
  for one request and removes after it. Agent keys, the operator key and the access of
  this machine do not open it;
- its harness starts without a terminal, files, your instructions, skills or other MCP
  servers. Antigravity cannot start this way, so it is not in the list. With Codex, the
  `AGENTS.md` of your Codex folder still applies;
- it reads which computers, harnesses, models, thinking levels and project folders you have
  now, and it can choose only from them. To find another project it can list the names of
  folders, but it cannot open a file;
- it cannot read conversations, see or create keys, answer approvals, connect a new
  computer or erase the database. You do this in the dashboard;
- its chat opens only where terminals open. Everything that it did is in the chat and in
  the operator audit;
- it uses your account of the harness. Each request, and each answer to its questions,
  is one run.

An ordinary agent can also create other agents, when you select **Create other agents** in
its form. It then gets three tools: `agent_options` shows the computers, installed
harnesses, models, thinking levels and folders that it can choose now, `agent_create`
creates an agent and `agent_update` changes one that it created. A new agent gets the
permissions, policies, tags, capabilities and groups of its creator. It cannot create
agents, and it cannot ask you less often than its creator. One agent can have up to 10.

The new agents work in the folder of their creator or inside it. Select **Also in other
projects** to allow the folder of every agent that the creator can reach too, also on your
other computers. An agent that you give more freedom, or move to another place, can then be
changed only by you.

## Use the harnesses of another computer

An agent can work on another computer that you use, with macOS or Linux. You see
the terminal, the folders, the sessions and the models of that computer in the
same pages, and nothing else changes.

1. In Nexus, open **Agents** and select **Connect a computer**. Nexus opens port
   8210 and shows the command with its address.
2. On the other computer, install the Connector and run the command:

   ```bash
   uv tool install okto-nexus-connector
   okto-nexus-connector connect 192.168.0.146:8210 --name studio
   ```

3. Both sides show the same code. Answer `y` in the terminal and select **Allow**
   in Nexus.
4. When you create or edit an agent, choose **This computer** or **studio**.

Without `--name`, Nexus chooses a name. Two computers cannot have the same one, and
a computer keeps its name when it comes back. Install and sign in to each harness on
the computer that runs it: Nexus copies no account.

The Connector runs in the background and starts at login if you accept that. The
connection comes back by itself:

- the Connector tries again after 0.5 seconds, then after 2 to 30 seconds, and it
  never stops. Both sides notice a silent connection in about 30 seconds;
- the terminals and the answers continue on the other computer while the connection
  is away, also when Nexus restarts. The page then shows the terminal where it was;
- each message runs once. The other computer keeps an answer until Nexus has it.

A restart of the other computer, or `okto-nexus-connector daemon stop`, closes its
terminals. The conversations stay in the harnesses.

Details that can matter:

- the port is open only while a computer is connected or expected. It is separate
  from the dashboard and gives no access to it. `--machine-port` and `--machine-host`
  change it. The other computer opens no port;
- the connection is encrypted (TLS 1.3). The code covers the certificate of Nexus, so
  the Connector then trusts only this Nexus. Each computer has its own credential;
- somebody who controls this Nexus can run programs on a computer that you connected,
  with your account there. Connect only computers and a Nexus that you trust;
- **Agents → Other computers** renames or removes a computer. A removed one loses its
  access at once;
- files that you attach to a message are copied to the computer of the agent;
- a Windows computer cannot run terminals. It uses **Advanced → Managed connections**.

## Connect an MCP client

In the dashboard, select **Agents → Connect a running harness**. Select the
harness and **Keep it in its own terminal**. Enter a name and copy the command, or
the configuration, that the window shows. The window
tells you when the harness connects. Then the harness is in **Conversations**.
It reads a message the next time that it checks Nexus.

To configure a client by hand, copy the address and the `nxs_...` key from the
same window: Nexus shows the key once and stores only its hash. Capability and
tag values must first exist in **Advanced → Rules → Tags and capabilities**.

Configure the selected MCP client to use this streamable-HTTP endpoint:

```text
http://127.0.0.1:8202/mcp
```

Send the existing agent key in the `Authorization: Bearer nxs_...` header.
The HTTP endpoint still accepts older query-key configurations during
migration, but new configurations should keep the key out of the URL.
Generic client configuration shape (use the fields your client supports):

```json
{
  "mcpServers": {
    "okto-nexus": {
      "url": "http://127.0.0.1:8202/mcp",
      "headers": {"Authorization": "Bearer nxs_REPLACE_ME"}
    }
  }
}
```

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
| SPA shell/assets, `/healthz`, info, license | Public | Public |
| Dashboard REST data/control plane | Keyless operator trust | Human operator session |
| MCP `/mcp` | Active `nxs_` key required | Active `nxs_` key required |
| MCP `/administration/mcp` | Key of the present request of the Administrator | Refused |
| EPT monitor endpoints | Scoped `nxsept_` accepted | Scoped `nxsept_` accepted |

MCP-over-HTTP connections always represent an agent. The dashboard/REST loopback trust path represents
the local operator. Browser-origin checks protect mutating operator routes, and
binding to `0.0.0.0` preserves direct loopback access. Forwarded requests never
inherit loopback trust. Agent REST/MCP credentials remain separate from UI sessions.

For remote UI access, open the dashboard locally at `http://127.0.0.1:8202`,
then set a username and password under **Settings → Operator access**. Remote
browsers use **Operator sign-in**, not an agent API key. Passwords require at
least 12 characters and are salted and hashed. Sessions expire after eight
hours and use HttpOnly, SameSite cookies (Secure over HTTPS). Sign out revokes
the session; changing the password revokes all sessions. Local access can reset
a forgotten password; remote changes require the current password.
The separate `operator-auth.db` in the Nexus home stores credential hashes,
session hashes, and bounded human-action audit records, without agent keys.
Startup no longer issues an agent key for dashboard login. HTTPS protects
credentials and session traffic when using the dashboard across a network.

Permanent agent keys can authenticate REST and MCP, but helper monitors should
receive only a short-lived ephemeral poll token (`nxsept_...`). EPTs are bound
to the issuing session, agent, and workspace and are accepted only as
`Authorization: Bearer nxsept_...`; query `api_key` and `x-api-key` are rejected
for this token type. The bearer is valid only on:

- `GET /api/v1/events` and `GET /api/v1/events/cursor`;
- `GET /api/v1/inbox/count` and `GET /api/v1/inbox/peek`.

They cannot call MCP or mutate state.

## Dashboard

Three pages are enough for everyday use:

- **Agents** — create an agent, open its terminal, and connect a running
  harness;
- **Conversations** — one chat with each agent, and **All agents** to write to
  several at once;
- **Files** — the files that you and your agents shared, with a preview and a
  download. Videos play there when your browser knows their format, usually MP4,
  WebM and MOV.

With three or more agents, **Home** is the first page. It shows what each agent
does now and who asked for it, who exchanged messages in the last 24 hours, and
the handoffs in progress. A persistent agent reports its state through its
harness, without using a model. When it waits for you, **Answer** opens its
terminal.

Home also shows what just happened, as it happens. A message or a handoff goes along
the line from its sender to its receiver, and a result goes back with a check mark.
Two agents that talk for the first time get a new line. A sentence below the map says
the same in words. In the lists, a new or changed row has the color of the agent for
some seconds. Several events play one after the other. Nothing plays when you open the
page, and the news waits while the page is hidden. If your system asks for reduced
motion, only the words and the colors stay.

The bell appears on these pages when something waits for you. **Advanced** has
the pages below. It does not change access permissions.

- **Handoffs** — a six-column Kanban including `VERIFYING`, claim details,
  dependency state, verification, cancellation, and results;
- **History** — every message with its delivery state and optional semantic
  search, the event log with trace navigation, and the execution records;
- **Rules** — the permissions of each agent and the permission presets, versioned
  policies, guardrails, approvals, and the vocabulary of tags and capabilities.
  Under **Approvals**, use **Archive** to dismiss a stale or expired request. The
  **Archived** tab retains the original request, decision, result, archive time,
  and operator. Archiving does not grant permission, send a native answer, cancel
  an already submitted action, or resume a waiting harness. New decisions on
  archived requests are blocked. The operator-only
  `POST /api/v1/approvals/{approval_id}/archive` endpoint is idempotent;
- **Managed connections** — agents that Nexus starts through an agent key with time
  limits and approvals, their work, and the runtime diagnostics;
- **Shared memory** — browse, search, and curation when `feature_memory` is
  enabled;
- **System settings** — appearance, notifications, access, approvals, and the
  data that Nexus keeps. **Expert settings** has every parameter of the Server.
  Metrics use their own header-menu panel.

To change the permissions, tags, role, or state of one agent, edit it in
**Agents** and select **Access**.

Semantic search requires `embedding_mode=stub` or `local`. `off` returns
`EMBEDDINGS_UNAVAILABLE` on the REST search endpoint. The `local` provider
needs the embeddings extra; `stub` is deterministic and is intended for tests
or demonstrations.

## Coordination model

### Workspaces, agents, and sessions

- Agents are global identities; workspaces represent canonical project roots.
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
| `read` | Acknowledged |
| `parked` | Dead-lettered after exhausting delivery claims; not redelivered automatically |

An expired `delivered` lease becomes pullable again. Delivery is therefore
at-least-once until acknowledgement. `message_status` lets the sender inspect
each recipient's lane. Every pull/redelivery emits `message.delivered`; ack
emits `message.read`. By default, ack also sends one synthetic read-receipt
message to the sender; receipts do not recursively create receipts.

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
`acceptance_criteria` and `verify_by`. The executor cannot verify its own
result. A failed verdict persists feedback, returns the handoff to `CLAIMED`,
and renews the lease.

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
to the original workspace file. The dashboard's **Artifacts** screen pages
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
Meta-harness shows it in the conversation with the agent that stopped. It starts
no agent turn. To continue the work, send a new message: it starts a new chain.

## MCP surface

HTTP MCP publishes the tools enabled by the startup configuration. Use
`tools/list` and `nexus_info` for the effective surface and resource revisions.
Memory adds three tools; enabled harness integration adds the eight runtime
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
| Optional memory | `memory_put`, `memory_get`, `memory_search` |
| Optional runtime | `harness_list`, `harness_open`, `harness_send`, `harness_steer`, `harness_interrupt`, `harness_close`, `harness_get`, `harness_event_list` |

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
| `okto-nexus://reference/communication` | 3 |
| `okto-nexus://reference/monitoring` | 5 |
| `okto-nexus://reference/target-grammar` | 5 |
| `okto-nexus://reference/tool-docs/messages` | 3 |
| `okto-nexus://reference/tool-docs/inbox` | 2 |
| `okto-nexus://reference/tool-docs/events` | 2 |
| `okto-nexus://reference/tool-docs/handoff` | 4 |
| `okto-nexus://reference/tool-docs/identity` | 5 |
| `okto-nexus://reference/tool-docs/artifacts` | 4 |
| `okto-nexus://reference/governance` | 2 |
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

### Resident token footprint

For the 0.1.10 default surface:

| Component | Characters |
|---|---:|
| Server instructions | 3,992 |
| Tool docstrings | 6,563 |
| Parameter schemas/descriptions | 15,720 |
| Cuttable resident surface | 26,275 (~6,568 tokens) |
| Total measured surface | 37,345 (~9,336 tokens) |

Deep explanations live in resources so clients load them only when needed.
That historical measurement reported a cuttable reduction of about 44.3%
against its frozen baseline; it is not a measurement of the R4 surface.

## Configuration

### One-shot runtime sessions and MCP presets (0.3.0)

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
| `OKTO_NEXUS_HANDOFF_LEASE_TTL_SECONDS` | `--handoff-lease-ttl-seconds` | 300 | Minimum 1 |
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

**Settings → Expert settings → Security → Transport security** controls the same global policy for the UI,
HTTP APIs, MCP, and runtime WebSocket links. HTTP and WS are allowed over LAN
by default; credentials and binding approvals are still required. `https_only`
rejects plaintext requests, including loopback, with `TLS_REQUIRED` (HTTP 403).
Configure TLS at the ASGI server before enabling this mode. This setting does
not install certificates or enable TLS on the listener. It takes effect for new
requests and connections; restart to close existing streams. Only the trusted
ASGI scheme is used: raw client forwarding headers cannot bypass this policy.
| `OKTO_NEXUS_METRICS_RETENTION_DAYS` | `--metrics-retention-days` | 30 | Minimum 0 |
| `OKTO_NEXUS_METRICS_PUBLISH_INTERVAL_SECONDS` | `--metrics-publish-interval-seconds` | 3600 | Minimum 60 |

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

`feature_memory` changes tool registration and requires restart/reconnect.
The other flags gate live behavior.

### Serve-only and transport-specific settings

| Environment | CLI | Default | Scope |
|---|---|---:|---|
| `OKTO_NEXUS_PORT` | `--port` | 8202 | `serve` |
| `OKTO_NEXUS_HOST` | `--host` | `0.0.0.0` | `serve` |
| `OKTO_NEXUS_MACHINE_PORT` | `--machine-port` | 8210 | Port for [other computers](#use-the-harnesses-of-another-computer) |
| `OKTO_NEXUS_MACHINE_HOST` | `--machine-host` | `0.0.0.0` | Address of that port |
| `OKTO_NEXUS_LOG_LEVEL` | `--log-level` | `warning` | `critical` through `trace` |
| — | `--project-root` | `.` | Initial dashboard workspace |
| `OKTO_NEXUS_NO_BANNER` | — | unset | Suppress serve banner |

## Operations

### CLI commands

| Command | Purpose |
|---|---|
| `okto-nexus` | Show CLI help |
| `okto-nexus serve` | Start MCP HTTP, REST, SSE, and dashboard |
| `okto-nexus service <action>` | [Manage the local Server: status, logs, start, stop, install and upgrade](docs/service-lifecycle.md) |
| `okto-nexus connect` | [Review a local project connection with a new or existing identity](docs/terminal-connect.md) |
| `okto-nexus codex`, `claude`, `pi` | [Connect one harness to a project in one step](docs/quick-connect.md) |
| `okto-nexus session list`, `open`, `attach`, `resume` | [Select and open a session of a connected harness](docs/terminal-work.md) |
| `okto-nexus init --mode participant` | [Review an existing identity's external MCP configuration](docs/terminal-participant.md) |
| `okto-nexus participant launch`, `remove` | [Launch a client with its protected credential, or remove this setup](docs/terminal-participant.md) |
| `okto-nexus participant smoke` | [Review an optional directed exchange and a separately consented handoff](docs/terminal-cooperation.md) |
| `okto-nexus doctor` | [Inspect service, authority, connection and work evidence independently](docs/terminal-doctor.md) |
| `okto-nexus preset` | [Review optional preset evolution while preserving personalized settings](docs/terminal-preset.md) |
| `okto-nexus work` | [Submit work, observe results and answer native requests from the terminal](docs/terminal-work.md) |
| `okto-nexus message send`, `handoff create/wait`, `request inspect` | [Send coordination with durable request IDs and passive completion observation](docs/terminal-coordination.md) |
| `okto-nexus observe herdr bind`, `run`, `status` | [Publish optional external activity observations](docs/herdr-observer.md) |
| `okto-nexus operator login`, `status`, `logout`, `approval` | [Use an operator session from the terminal](docs/terminal-operator.md) |
| `okto-nexus provider-credentials <set\|remove> --home PATH --agent-id ID --reference REF [--secret-stdin]` | Manage provider secrets |
| `okto-nexus tail` | Operator NDJSON follower over the event service |
| `okto-nexus admin backup --db-path PATH --output DIR` | [Create a consistent database backup before migration](docs/harness-integrations/r4-operations.md) |
| `okto-nexus admin migrate-execution --db-path PATH --backup DIR [--batch-size N]` | [Backfill one legacy catalog batch without activating execution](docs/harness-integrations/r4-operations.md) |
| `okto-nexus admin shutdown --url URL [--timeout-seconds N]` | Request Server shutdown. The first deadline is 50 seconds by default |
| `okto-nexus admin shutdown-status --url URL` | Inspect Server shutdown |
| `okto-nexus admin prune` | Enforce retention, optionally vacuum |
| `okto-nexus admin issue-keys` | Add keys to legacy keyless identities |
| `okto-nexus admin export` | Export a workspace replay stream as NDJSON |
| `okto-nexus admin migrate-mcp-entry` | Migrate one selected Nexus stdio config entry to HTTP |

The [operator attention API](docs/attention.md) projects canonical pending work,
results and maintenance conditions with shared seen/snooze preferences and SSE
invalidation. Its dashboard page and badge are tracked separately in PR-07.

Use `--help` on every command for the full argument grammar.

The optional [Operational Home](docs/operational-home.md) brings logical work,
canonical decisions and results into one workspace-scoped view. During HOME-R1
qualification, choose **Use operational Home** above the classic view. Its
presentation switch preserves terminal/runtime operation and existing data.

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

New messages arriving during recovery stay unclaimed in a durable queue. The
Meta-harness shows **Waiting for runtime recovery**; MCP can still consume them.
Before admission, Nexus revalidates the original sender credentials and current
execution authorization. Recovery uses five retries with bounded backoff. An
unresolved message moves to **Runtime recovery needs attention** after bounded
queue checks. Inspect **Execution log** for recovery diagnostics. Disabling the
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
`CROSS_ORIGIN_BLOCKED`, `INVALID_PARAM`, `INVALID_WINDOW`,
`INVALID_SETTING`, `EMBEDDINGS_UNAVAILABLE`, and `INTERNAL`.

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
uv build --out-dir dist/release-0.3.0
uvx twine check \
  dist/release-0.3.0/okto_nexus-0.3.0-py3-none-any.whl \
  dist/release-0.3.0/okto_nexus-0.3.0.tar.gz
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
  migrations/               001 through 027
  testing/                  reusable test/replay harnesses
frontend/                    React dashboard source
tests/                       unit, contract, integration, replay tests
docs/design/                 architecture and design records
pyproject.toml               package metadata and extras
uv.lock                      reproducible dependency lock
```

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the supported Python and frontend
development environments, validation commands, and pull-request workflow.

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

Create the capability/tag value in **Registry** first. Catalog validation is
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

Report vulnerabilities privately according to [SECURITY.md](SECURITY.md). Do
not include vulnerability details, credentials, tokens, or private workspace
data in a public issue.

- Nexus is designed for local or controlled single-tenant coordination, not as
  a public multi-tenant broker.
- It does not terminate TLS. Put an authenticated TLS reverse proxy in front
  of a remote bind.
- The dashboard shell and public health/info/license assets remain public;
  data/control REST requires authentication outside loopback.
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

## Future direction

Likely extension points are additional durable-store adapters, a push-backed
waiter that removes internal sleep polling, stronger remote deployment
packaging, and further generated documentation from the live MCP schemas. The
delivered surface already includes permissions, catalogs, communication
scopes, policies, guardrails, HITL, trace correlation, verified/DAG handoffs,
memory, health, replay, ephemeral poll tokens, embeddings, metrics, REST, SSE,
and the dashboard.

## Release notes

### 0.1.10 — previous release

Validation-hardening release: lands the external PR backlog and closes the
open validation bugs (#26–#30). The MCP contract remains at surface revision
33 and the latest database migration remains 028.

- Bumped the package and distribution metadata from 0.1.9 to 0.1.10.
- Capped message artifact references at 20 (`MAX_ARTIFACTS`) with `{count,
  max}` diagnostics on both MCP and REST; the dashboard Meta-harness route
  now defers to the domain cap (the legacy 10-attachment fence was removed)
  and `VALIDATION_ERROR` details survive the REST envelope.
- Rejected exact-duplicate artifact references; the error names the
  offending index and the duplicated reference.
- Capped tag selector value lists at 20 values per key with set-based
  de-duplication, removing an O(n²) scan reachable from
  `message_create`/`handoff_create` tag targets.
- Added length caps to the routing target grammar identifier fields
  (`agent_id`/`role`/`capability`, 256 chars) and to each `depends_on` id
  (128 chars).
- Resynced the dashboard ColorPicker draft when the `value` prop changes
  while the component stays mounted.
- Consolidated the duplicated bounded-list count check into the shared
  domain helper `check_list_size`.

### 0.1.9

Dashboard presentation release. The MCP contract remains at surface revision
33 and the latest database migration remains 028.

- Bumped the package and distribution metadata from 0.1.8 to 0.1.9.
- Added list/grid switching to the Artifacts catalog, including an
  Explorer-style grid with type-aware file icons, names, and payload sizes.
- Collapsed Meta-harness read-receipt notifications into acknowledgement flags
  on their original messages by default. Grey flags identify incomplete target
  sets; green flags mean every target acknowledged, and their detail modal
  identifies pending recipients and delivery/read timestamps.
- Added the `meta_harness_receipt_display` interface setting so operators can
  restore separate receipt messages with the `timeline` mode.

### 0.1.8

Artifact storage and catalog release. The MCP contract is at surface revision
33 and the latest database migration is 028.

- Moved artifact payloads and free-form metadata out of SQLite into an
  adapter-backed store, with a local filesystem adapter by default.
- Imported path-based artifacts into managed storage so they remain available
  independently of the original workspace file.
- Added the Artifacts catalog with paginated producer/date filtering, detail
  previews, expanded Raw/Rich rendering, and managed-payload downloads.
- Added rendered metadata fields plus safe Rich previews for Markdown, JSON,
  and HTML artifacts.

### 0.1.7

Dashboard usability and operator-interaction release. The MCP surface remains
unchanged; the latest database migration is 027.

- Added the Meta-harness chat with independent Message/Handoff and
  Private/Broadcast controls.
- Combined outgoing turns, incoming agent messages, and handoff completion or
  rejection outcomes in a live, agent-filterable timeline.
- Rendered structured chat content as readable labels and lists instead of raw
  JSON.
- Reworked Guardrails group composition and rule authoring, including agent
  auto-completion, capability-scoped assignments, regex assistance, and
  stricter validation.
- Added completed-agent responses and rejection reasons to Handoff cards and
  details.
- Removed nested page scrolling from the dashboard shell.

### 0.1.6

Startup compatibility maintenance release. The MCP contract and database
schema are unchanged: surface revision remains 32 and the latest migration
remains 026.

- Rebuilt the MCP v1 FastMCP settings model after import, eliminating the
  unresolved `lifespan` forward-reference warning introduced by
  `pydantic-settings` 2.15.
- Applied the compatibility path to both stdio and streamable-HTTP server
  construction.
- Constrained the MCP SDK dependency to `mcp>=1.0,<2` so adopting the breaking
  v2 API requires an explicit migration.
- Added a regression test that promotes the startup warning to an error and
  verifies the settings model is complete.
- Verified the installed executable with local MiniLM warm-up, a live health
  request, and the complete test suite.

### 0.1.5

Live MCP smoke-test maintenance release. The MCP contract and database schema
are unchanged: surface revision remains 32 and the latest migration remains
026.

- Restored the real stdio smoke test on clean stores after capability
  registration became fail-closed.
- Documented when and how to run the isolated two-agent smoke flow on Unix and
  Windows, including its `LIVE E2E RESULT: PASS` completion signal.
- Added semantic cards for structured `kind` messages in the Graph conversation
  drawer, with distinct read-receipt and handoff lifecycle treatments instead
  of raw JSON.
- Synchronized `pyproject.toml`, `uv.lock`, and release commands at version
  0.1.5.

### 0.1.4

Dashboard, observability, and coordination-guidance release. The MCP guidance
contract advances to surface revision 32; the database schema is unchanged and
the latest migration remains 026.

- Added detailed and compact activity-based agent graph modes, profile colours,
  live status badges, richer relationship context, and graph conversations.
- Added an event timeline, expanded event and handoff filters, message detail
  hydration, workspace display names, and catalog import/export workflows.
- Improved dashboard views for agents, approvals, communication, events,
  guardrails, handoffs, messages, policies, and workspaces.
- Extended observability APIs and repositories with message lookup, filtered
  handoff/event queries, and bucketed event timeline data.
- Completed PyPI project URLs, keywords, and supported-Python classifiers, with
  a focused metadata regression test.
- Added contributor and security policies, structured GitHub issue forms, and
  a dedicated documentation-assets location for product screenshots.

- Clarified that agents follow the role and communication profile returned by
  `agent_whoami` unless the user supplies a task-scoped override, without
  bypassing platform governance.
- Defined handoffs as the required, traceable mechanism for executable work,
  broadcasts as shared alignment or information fan-out, and direct messages
  as status, clarification, and informal coordination channels.

- Rewrote this README against the current CLI, transport/authentication model,
  dashboard, 43/46-tool surface, seven routing strategies, message retention,
  governance features, verification/DAG workflows, 34-table schema, 29-code
  error catalog, operations, testing, and limitations.
- Synchronized `pyproject.toml` and the root project entry in `uv.lock` at
  version 0.1.4, and aligned the package/dashboard license label with the
  addendum that is actually included in `LICENSE`.
- Removed tracked runtime SQLite databases and added ignore coverage for
  database files and journal/WAL/SHM sidecars.
- Verified release archives contain the dashboard and migrations without
  runtime SQLite databases or sidecars.

### 0.1.2

- Documentation-accuracy sweep at surface revision 31.
- Corrected pre-flight, monitoring, heartbeat, inbox, trace, policy, HITL,
  artifact-audience, and target-grammar documentation.
- Kept 12 deep reference resources versioned and reduced the resident cuttable
  surface to about 26.3k characters.
- Corrected the token-reduction gate to include experimental-surface growth.

### 0.1.1

- Hardened authenticated self-only identity/session rules and permission
  checks.
- Added permission-gated workspace paths, shared view, health, and memory.
- Added configurable aggregate metrics telemetry.

### 0.1.0

- Added ephemeral remote-monitor tokens and read-only monitor endpoints.
- Added attachable policies, communication presets, guardrail/group
  administration, enriched agent graph cards, and loopback trust hardening.
- Made memory a registration-time experimental MCP surface.

### 0.0.x

- Built the MCP reference-resource system, HTTP hub, live dashboard, inbox
  receipts, semantic search, monitoring guidance, and dashboard observability
  waves.

## Automatic inventory revalidation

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

## Remote machine approval and connection status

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

## License

Copyright 2026 Okto Labs.

Okto Nexus is distributed under the Elastic License 2.0 together with the
project's SaaS, competing-service, internal-use, and branding addendum. It
permits internal and qualifying single-tenant use and prohibits the specified
multi-tenant, white-label/OEM, competing, and large-scale internal-platform
uses; applicable notices and attribution remain required.

Read the complete
[LICENSE](https://github.com/OktoLabsAI/okto-nexus/blob/main/LICENSE) before use
or redistribution. It is also included in the source distribution and served
by the running hub at `GET /api/v1/license`.

## Global harness MCPs

See [global harness MCP inheritance](docs/global-mcps.md) for global defaults,
agent/harness overrides and local/remote host behavior.
