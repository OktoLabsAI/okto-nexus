# Changelog

All notable changes to Okto Nexus are documented in this file.

## 0.7.2 - Unreleased

Database migrations 203 and 204. Core is 0.0.21 and Connector is 0.0.21.

### Another harness

- Choose what happens with the history when you give an agent another harness. Before, the agent forgot everything, and no
  page said so: the chat still showed all messages. Now it can take the last 20, 100 or 500 messages along, and the new
  harness reads them before its first answer. Or it starts without them. What was written only in the terminal does not go along.
  See [Agents](docs/guide/agents.md#give-an-agent-another-harness).
- End the open terminal of the earlier harness after such a change. The next message still went there. An answer that runs
  without a terminal completes.
- End a harness that reacts only to the last signal of the system when its agent is deleted or moves to another computer. Nexus
  stopped after 5 seconds, and the terminal stayed open.
- Answer a message that waited while the agent got another harness and another computer on the new one. It could start the new
  harness on the computer of before.
- Show why an agent could not be saved beside the **Save** button. It was at the end of the form, out of view.
- The Administrator asks what happens with the history when you did not say it. An agent that changes another one
  with `agent_update` can send `history`; without it, the new harness starts without the history, in a new conversation.
- `PUT /api/v1/consoles/{agent_id}/profile` takes `history`: `none`, `short`, `medium` or `long`. Without it, nothing
  is different from before. `GET /api/v1/consoles/{agent_id}/history` gives the sizes that the agent has now.

### Groups of agents

- Give agents a group, for example one for each team. A group is only a name that puts them together in the lists. It changes
  no rule, permission or message. See [Groups](docs/guide/agents.md#groups).
- Open and close each group on **Agents** and in **Conversations**. On **Home**, choose between **All agents**, which is the map as
  before, and **By group**.
- Let agents that may create other agents keep the groups in order. A new agent starts in the group of its creator, and the
  creator can make, rename and dissolve groups with the new tool `agent_group_set`. It sees only the agents that it can reach or
  that it created. All other agents do not see groups.
- Ask the Administrator for groups: "Put Atlas and Nova in the group Backend". It does this without a question.
- Read and change groups over HTTP: the field `group` of an agent, and `PUT /api/v1/agents/group` for several agents at once.
  The mobile app may use it too.

## 0.7.1 - 2027-01-02

No database migration. Core is 0.0.21 and Connector is 0.0.21.

- Find the login of Claude Code when Nexus runs as the background service on a Mac (`okto-nexus service start`).
  Agents that use Claude Code, and the Administrator, said that they were not logged in, while `okto-nexus serve`
  worked. The service did not pass on the name of the user, and Claude Code needs it to find its login. The
  service now also passes on the shell, the folder for temporary files and the SSH agent of your login session.
  After the update, a restart of the service is enough: `okto-nexus service restart`. You do not have to log in again.

## 0.7.0 - 2027-01-01

Database migration 202. Core is 0.0.21 and Connector is 0.0.21. Update the Connector on your other computers too.

**Update:** stop Nexus (`okto-nexus service stop`), run `uv tool upgrade okto-nexus` and start it again.

### Your phone

- Use Nexus from your phone with the mobile app. It is off until you enable it in **Advanced → System settings**, and until then
  Nexus opens no port and no connection for it. A phone connects with a QR code, and you allow it on the computer. Away
  from home it uses a server, after you sign in on the page **Phones**. That needs an invitation and a sign-in service, and this
  version has no address of one. The server passes on encrypted bytes and cannot read them. See [Phones](docs/guide/phones.md).
- See the files that agents uploaded on your phone too. They go out in pieces, so a large file does not fill
  the memory of Nexus.
- Each file of a message also has the field `filename`, because the name that an agent gives can be without an ending.
- Find the files of an agent by the name that you gave the agent, and not only by its id. Your own files are under `you`.
- A file keeps its ending when its name has only letters that Nexus does not keep, or is very long. Before, `отчёт.pdf` became
  a file without a type.
- Give Markdown, CSV, WebP and Office files their type on every system. On Windows with Python 3.11, a Markdown
  file had none.
- No other page can show the dashboard in a frame.
- Show the exit code of a program that ended in a terminal, as the field `exit`.

### Home and messages

- Show Home always, as the first item of the menu, and open it first when you have an agent. It appeared only
  with three or more agents. With one agent, it shows your latest messages with it instead of the map.
- Stop the warnings about read receipts. Nexus writes a receipt when an agent reads a message. An agent that did
  not confirm the receipt got it five times, and Nexus then said that a message was not delivered. A receipt now
  comes once and needs no confirmation. The warnings of earlier versions end at the first start.
- Say what happened when an agent got a message five times and did not confirm it: "An agent did not confirm a
  message". Nexus said that the message was not delivered. The agent can still confirm it, and the warning ends.
- Send such a message again or dismiss the warning, on the page **Needs attention** and in the mobile app. **Send again**
  gives the same message to the agent as a new one, without a copy in the conversation. The agent can do the work
  again. **Dismiss** ends the warning, and the sender gets no receipt.
- Bring the answer of an agent with an open terminal to the conversation. Such an agent sends its answer itself,
  and some wrote it only in the terminal. Each message now says that the sender does not see the terminal. When
  the agent ends its work without an answer to a message of the person, Nexus asks it once to send it. If nothing
  comes, the chat says so.
- Show all messages of a conversation with more than 200. **Show earlier messages** stopped there. The text now also stays
  at its place when earlier messages come.
- Tell an agent that reads its messages itself to confirm them. Its instructions named only `inbox_pull`.
- Leave read receipts out of the numbers of waiting messages.
- Show Home also when an answer of Nexus takes more than three seconds, and keep an error on the page until it is
  solved. Home could stay at "Loading…".
- Correct Help about Home and about the states of a message. The MCP surface revision is 71.

### Connector 0.0.21

- Read the events of a session without writing to the disk. With several sessions, a busy disk could end a connection.
- Wait for the other program on Windows when both use the file with the keys of the Connector.

## 0.6.2 - 2026-12-31

No database migration. Core is 0.0.21 and Connector is 0.0.20. Update the Connector on your other computers too.

**Security:** if a reverse proxy or a tunnel runs on the computer of Nexus, update now and remove it.

**Update:** stop Nexus (`okto-nexus service stop`), run `uv tool upgrade okto-nexus` and start it again. If the
older version still runs in the background after the upgrade, run `okto-nexus service restart`. If it does not
stop, restart the computer, or run `kill -9 <pid>` with the `pid` that `okto-nexus service status --json` shows.

### Who can open Nexus

- Never take the visitor of a proxy for the person at the computer. Nexus opens without a sign-in on its own
  computer, and a proxy there connects from the same address. Nexus recognized only some proxies: with the
  others, a visitor could use the dashboard without a sign-in and, with some of them, the terminals and the
  Administrator. One rule now decides this in every place, and it refuses each sign of a proxy that
  [the reference](docs/reference.md#http-surfaces-and-authentication) lists. Some proxies show no sign.
- Open the dashboard only on the computer of Nexus. **Open Nexus only on this computer** in **Advanced →
  System settings** is on, also after an update. If you open the dashboard from another computer, clear it
  first, or start Nexus with `--dashboard-local-only false`. Agents, connected computers and SSH tunnels
  keep working.
- On the computer of Nexus, browsers, the command line, scripts and harnesses work as before with
  `127.0.0.1`, `localhost` or the name that `hostname` shows. Another name, for example from the `hosts` file
  or for a container, and a program that uses HTTP/1.0 are now refused, because a proxy looks the same. A
  program can use a key instead.
- Correct the guide. It recommended a proxy with HTTPS for access from another network. It now shows an SSH
  tunnel, which also opens the terminals and the Administrator.
- Close an open terminal on another computer about one second after its access ends, for example when you sign
  out. It took up to 15 seconds.

### Agents and their work

- Run agents on a Mac with the priority of a normal program. On a busy Mac, they were slow to start and to stop.
- Release an agent when its process has ended. It could stay blocked after a restart of the computer, after the
  end of its permission, with a full disk, when it could not start, or on a Mac when it ran for more than three
  days. Nexus could then also wait without end when you stopped it.
- End a Claude agent that hangs when you close it, and keep Nexus working while an agent ends slowly.
- Keep open agents from blocking each other on a small computer. Nexus could stop reacting, and the agents
  could not be closed.
- Deliver a message when its computer has just reconnected or Nexus has just started. It was refused with
  `inventory_not_fresh` or rejected. Messages that waited now arrive in the order in which they were written.
- Keep the other agents of a computer working when one of its harnesses cannot be found yet.
- Accept work while Nexus renews its list of installed harnesses. For a moment, it could refuse a message with
  `inventory_not_fresh`, or close a session during its answer.
- Start a new conversation when a new agent gets the name of a deleted one. On the computer of Nexus, it
  continued the conversation of the earlier agent.
- Decide on finished work in **Advanced → Handoffs**, also when the handoff is private or another agent should
  check it. **Pass** and **Fail…** ended with an error, and the work could stay in Verifying for ever. An agent
  that must check private work can now read it.

### Other computers

- Keep the work that Nexus sends over a slow network while the computer reports its harnesses. It was lost.
- Keep the connection of a computer after 64 sessions were opened and closed. The next one cut it off, with all
  sessions that ran there. A short network failure while you add an agent no longer interrupts the others.
- Continue a long session. It could stop in the middle because its event store was full, although everything in
  it had been read.

### Stop, reset and the command line

- Stop a busy or starting service with `okto-nexus service stop`. The command gave up at once and the service
  went on. On Python 3.11, Nexus could also wait for ever at the end.
- Stop an older version that still runs in the background with `okto-nexus service stop`, or replace it with
  `okto-nexus service restart`. `okto-nexus service start` from a second installation with another version no
  longer changes the saved service. It now names the installation that the service belongs to.
- Stop Nexus also during a database reset, and when its services did not start again after one. It went on
  running and ignored Ctrl+C.
- Start again after **Reset the database** without **Keep the agents**. Nexus deleted its own record too, and
  the next start stopped with "The embedded executor is unavailable". An installation in that state starts
  again with this version. If it still runs, it does not stop by itself: see **Update** above.
- End the open terminals and the running answers on this computer when you reset the database. They went on
  without a window, and a new question could then stay without an answer.
- Connect a harness with `okto-nexus connect claude shop` also after you created an agent in the dashboard. It
  stopped with "The project directory contains invalid metadata".
- Try again when the computer has no free network port for a moment. `okto-nexus connect` and
  `okto-nexus service` said that the Server was unreachable, although it ran.
- Show the version with `okto-nexus --version`, and every option with `okto-nexus serve --help`.
- Use the tools of the terminals and of the Administrator with `okto-nexus serve --host ::`, and the tools of
  managed runs with `--host <address>`. They got the address 127.0.0.1, where Nexus did not listen.
- Keep `okto-nexus connect` open when it has more than 1,024 open files. The viewer closed without a reason.

### Dashboard

- Read small texts more easily. Help texts, times, labels and placeholders were too weak.
- See new events at once in **Advanced → History → Events**. **Live tail** always stayed empty. An end time in
  Events, Handoffs and the Execution log now includes its last minute.
- See the folder name of a project without its own name. You saw "Workspace 1" or a long identifier, and the
  review of its coordination preset ended with an error.
- See the real numbers in **Managed connections → Work**. A new Nexus said that all information was incomplete.
- Keep **Needs attention** working after you set the user name and password, and see the result after you decide
  on a request or a handoff.
- See at once on the Agents page that an agent waits for you after you closed its terminal.
- Close Help, About, Metrics, confirmations and the details of a handoff with Escape.
- Say in System settings that a change is not saved, also when you saved another one before. After a new user
  name for the operator, **Save changes** stayed disabled until you opened the page again.
- Correct Help. It asked for an HTTPS address for the Connector, which Nexus does not have. It now shows the
  connection with a code first, and a new agent receives messages at once.
- Complete the options in `docs/reference.md`, and correct names of pages that changed.

## 0.6.1 - 2026-12-31

No database migration. Core is 0.0.20 and Connector is 0.0.19. Update the Connector on your other computers too.

- A new agent receives messages at once, so that it takes part in the team from its first minute. The form
  no longer asks for it. **Choose when each agent receives messages** in System settings shows the option
  again. Your existing agents keep their choice.
- Show the installed harnesses at once after a start. For up to 10 seconds, the form of a new agent said
  that none was installed.
- Simplify the queries of Home and of the waiting work. With the audience of the policies,
  0.6.0 came close to the limit of an older SQLite, such as 3.45 in Ubuntu 24.04.
- Open the session of a one-shot agent as soon as a handoff or a held message reaches it. It could
  wait up to 10 seconds.
- Keep the last conversation first when an agent of Antigravity starts another one in its terminal.
  On a slow computer, the next message could continue the earlier conversation.
- Show an answer as delivered when it had to wait for its recipient to recover. Its relay state stayed
  at `NO_ENDPOINT`, although the recipient got it.
- Keep working with many sessions at once. A macOS terminal gives a program only 256 open files, and
  Nexus stopped answering there. Nexus and the Connector now ask for up to 8192.
- Start a session on macOS also when Nexus has more than 1024 open files. The new session ended at once.
- Open a session on macOS also when its harness changes its program at the start, as Codex and Pi from
  npm do. Now and then it failed with "No such process", although the harness ran. On a slow Mac, a
  short command such as `claude --version`, which runs before a session, could fail in the same way.
- Give a Pi session the MCP servers that run with the Python of a virtual environment. They could not
  find their packages on macOS and Linux.
- Add a user guide in `docs/guide`, and move the technical part of the README to `docs/reference.md`.

## 0.6.0 - 2026-12-30

Migration 199 adds the Administrator, migration 200 examines waiting work again after a policy
changes, and migration 201 adds the places where an agent creates agents. Core is 0.0.19 and Connector is 0.0.18.

- Say what you want in **Administrator**, and it sets up Nexus: agents, permissions, tags,
  capabilities, policies, guardrails, communication styles, settings and computers. You
  choose only its harness (Claude Code, Codex or Pi) and its model.
- It shows each change. It asks you before it deletes something, gives more freedom or
  changes the settings, and Nexus then does exactly what it showed.
- Its tools have their own address, which accepts only the key of its present request. No
  agent can see or call them. It has no terminal and no files, and it does not exchange
  messages with agents.
- Let an agent create other agents with **Create other agents** in its form. The option is
  off. It can create up to 10 agents with its own access and change them later. They work in
  its folder or inside it. With **Also in other projects**, they can also work in the folders
  of the agents that it reaches, on all your computers.
- The Administrator and these agents read what an agent can have now, in one answer: the
  computers, their installed harnesses with models and thinking levels, and the project
  folders. A model or a harness that is not there is refused at once, with the list of the
  ones that are.
- A question with **Ask outside its conversation (btw)** has its own color and shows when the new
  session works on it. Its answer has the same color and repeats the question.
- Copy the text of an answer with the icon beside its time, in **Conversations** and in **Administrator**.
- Play a video in **Files**, also in the large view, when your browser knows its format. The
  page loads only the part that it shows, so a long video starts at once.
- Fix: the audience of a policy now holds for messages, group messages, replies, read
  receipts, claims, events and the list of agents. Before, only new direct handoffs and files
  followed it, so agents that a policy separated still wrote to each other. Check the policies
  that you already have: their audiences take effect now.
- The list of agents that an agent reads now depends on who asks. It shows only the agents
  that the rules let it reach and, for each one, what it can do there: send a message, hand
  over work or start a separate session, which of these you must approve, and whether the
  other one can answer.
- An audience never stands between you and an agent. You always reach every agent, and every
  agent can answer you.

## 0.5.0

Migration 198 adds the computers that you connect. Core is 0.0.18 and Connector is 0.0.17.

Other computers

- Run a persistent agent on another computer with macOS or Linux. **Agents → Connect a
  computer** shows one command. Both sides show a code, and you allow the computer once.
- Choose the computer when you create or edit an agent. Its harnesses, models, folders,
  sessions and terminal appear as on the Nexus computer. Messages, tasks in a separate
  session, handoffs, attached files and the Nexus tools work there too.
- Give each computer a unique name, or let Nexus choose one. Rename or remove it in
  **Agents**.
- Keep the terminals and the answers of the other computer when the connection or Nexus
  stops. The connection comes back by itself and never stops trying, and each message
  runs once.
- Use a separate encrypted port, 8210, that is open only while a computer is connected or
  expected.

Dashboard

- The terminal window never stops trying to connect again. It stopped after 15 seconds.
- Rename **Advanced → Remote machines and Codex** to **Managed connections**. The page
  stays for Windows computers and for work with time limits and approvals.

## 0.4.0

Migrations 192 to 197 add persistent agents, their look, their calls and their copied sessions. Core stays at 0.0.17 and Connector
at 0.0.16.

Persistent agents

- Create an agent with a name, a harness and a project folder, and use its real
  terminal in the browser. Claude Code, Codex, Antigravity and Pi are supported
  on macOS and Linux.
- Keep each conversation in the harness and continue it after a restart. Nexus
  follows a conversation that you start or choose inside the harness.
- Choose the project folder from a list of the folders on the Nexus machine.
- Continue a session of an installed harness that you started in your own terminal:
  choose it from a list, and the new agent has its history, folder, model, thinking
  level and permission mode. A session that is open in another terminal continues in
  a copy, and the original does not change.
- Choose the model and the thinking level from the lists that the installed
  harness gives for your account.
- Let an agent receive messages at once. A message enters the conversation in the
  open terminal, even while the agent works. With the terminal closed, the
  harness runs to answer in the same conversation. The agent that asked receives
  the answer in the same way.
- Let an agent give another one a task in a separate session. `stateless` in
  `message_create` or `handoff_create` starts a new session that does one task,
  answers and ends. The answer of a handoff becomes its result. These sessions run
  at the same time, and the sender knows at once when the agent does not accept
  them. Normal messages between agents do not need this option, and an answer
  always goes to the conversation that asked.
- Show persistent agents as available to other agents, not as offline.
- Let agents hand work to each other. A handoff for one agent and its result
  also arrive at once.
- Connect each agent to the Nexus tools with a key that ends with its process.
- Give persistent agents a short list of 20 Nexus tools and short instructions.
  They read about half of the text at each start. Permissions do not change.
- Use the present instructions of an agent also in a conversation that continues,
  and in a copied session. Claude Code kept the text of the first message.
- Know when an agent works, waits for its person or is idle, and what it works on.
  The harness reports it without a model. Another machine sees the state only.
- Deliver a message to all agents of a project also to its persistent agents.
- Attach files to a message or to work. The harness gets the path of each file and
  can read it without a question, with the terminal open or closed. An upload that is
  not valid text or JSON for its type is kept as a plain file and not refused.
- Accept every installed harness version, with a note until an untested version
  connects once.
- Open terminals only from the Nexus machine. `OKTO_NEXUS_CONSOLE_REMOTE_ENABLED`
  allows a signed-in operator over HTTPS.

Dashboard

- Add **Home** as the first page when you have three or more agents: what each one
  does now and for whom, a map of who exchanged messages in the last 24 hours, and
  the handoffs in progress. It replaces the graph and the workspace statistics.
  Their API stays.
- Show in Home what just happened: messages, handoffs and results move between the
  agents on the map, new connections draw themselves, and changed rows have the color
  of the agent for some seconds.
- Show in Agents and Conversations when an agent works or waits for you.
- Use names and the words of the work in notifications, and show handoffs written
  as plain text in **Advanced → Handoffs**.
- Reduce the menu to Agents, Conversations, Files and Advanced. Conversations is
  one chat with each agent, and it also shows the messages between agents.
- Send one message to several agents with **All agents**, and record a request as
  work with **Follow as work**. A handoff in a conversation shows the work and
  its state. A failed delivery to a remote agent shows its cause there.
- Reduce Advanced. **History** has messages, events and execution records.
  **Rules** has permissions, policies, guardrails, approvals, tags and
  capabilities. **Remote machines and Codex** has the connections that Nexus
  manages. Earlier page names open the new page.
- Replace Agent administration with **Access** in the edit window of each agent.
- Show on one page the settings that a person changes, and move the parameters of the
  Server to **Expert settings**.
- Remove the message console, the communication style editor and the participant
  guide. The API of communication styles stays, and an agent that has a style
  keeps it until you remove it in **Access**.
- Attach files in Conversations with a button, by dropping them or by pasting a
  picture. Messages show the names of their files and small pictures, and a click
  opens the file in Files.
- Ring the bell only for something that waits for a person. A result that nobody
  opened stays in the list.
- Give each agent a color and a face from the Nexus mark, or a symbol for its
  job, and let the operator change them and the name. Conversations, terminals
  and the message history show the face and the icon of the harness.
  A message from another agent has the color of its sender.
- Add **Connect a running harness**: one command for the harness and a status
  that shows when it connected.
- Remove the automatic welcome window and the automatic metrics question.

Sessions that Nexus manages

- Let a very long session continue. Its journal kept every event that Nexus already
  had, and after about 40,000 events each new turn was refused with `JOURNAL_FULL`.
  Nexus now removes them from the journal and keeps the complete history itself. A
  session on a remote Connector still has this limit.
- Connect a project whose name has `/`, `\` or `:`.
- Offer the forced shutdown exactly when its deadline ends. On Windows the answer could
  come one clock step early and refuse it.
- Show the terminal and the input of a reused session. The page waited for steps that
  belong only to a new one.

## 0.3.10

No database migration. Core stays at 0.0.17 and Connector at 0.0.16.

Failed deliveries and blocked agents

- Show a failed delivery in the Meta-harness thread with its cause and repair,
  send one operator notice for each cause a day, and mark a blocked agent in the
  Agents view (#105).
- Add **Send again** and **Dismiss** for a failed message, and the `dismiss`
  maintenance action. Hide sessions that failed before they opened (#100).
- Let an unedited **Finish** repair a blocked connection, and say in the
  Connections wizard when a repair is needed (#106).
- Keep an approved folder valid after a macOS reboot changes the device number
  of its volume (#104).

Sessions and handoffs

- Keep live sessions when only the role, tags, color or metadata of an agent
  change. `PATCH /agents/{id}` reports `sessions_contained` (#101).
- Reopen the handoffs of a contained local session at once, and show the turn
  state of a claimant (#97, #98, #102).
- Reopen the handoffs of every other managed session that ended, local or
  Connector, without waiting for the lease, and tell the creator. A Connector
  host that is offline gives no proof, so its claims still wait (#102).
- Deliver a message that waited in a session that stopped: a new session takes
  it. Before, Nexus refused it for good or left it in the queue (#87).
- Record and show why a session ended before it was ready. Release messages name
  the session, the agent and the reason (#87).
- Keep runtime admission off when a writer waited for the disable (#88).

Messages

- Store server notices and declined replies as read, so they do not fill an
  inbox or start a turn. An agent ends a turn with `NO_REPLY` alone on the last
  line when no answer is needed (#95, #96, #99).
- Ignore server notices when Nexus looks for an explicit reply (#107).

Chain limits

- Show and edit `max_generated_messages_per_root` in Settings with the other
  three chain limits, and document all four (#65).
- Name the limit, its value and the chain in the cap error, and send one notice
  for each stopped chain to the operator and to the agent that started it (#65).

Long sessions, Connector and Home

- Free acknowledged events before Core refuses new work. Before, a long session
  stopped accepting turns when it reached 80 percent of the event quota.
- Accept the containment fields of a session in Connector, so `runtime inspect`
  and `runtime status` work again.
- Do not show the work of a disconnected Connector as running in Home.

Command line, documentation and tests

- Print a dashboard address that opens when `serve` binds a wildcard (#103).
- List every CLI command in the README, and explain a port in use (#126, #129).
- Add a pull request template and a fast lint workflow (#127, #128).
- Add tests for the dashboard time and label helpers (#122, #123).

## 0.3.7 development

- Evolve the opt-in operational Home with separate current connection,
  productive work and human-blocking evidence. Keep independent work in Active
  while its request appears in Needs You; fully blocked harnesses move there.
- Distinguish turn output, task completion and delivery verification in Results,
  using the exact canonical delivery/claim proof. Missing native application
  confirmation remains explicit after an operator decision.
- Keep contextual reads available while the board is paused. Identical polls
  do not announce updates, exact sessions open directly when unambiguous, and
  fresh partial coverage is distinct from an unsuccessful refresh.
- Preserve version-1 consumers, classic Home, the global bell and terminal/CLI
  workflows. This change does not migrate the database, change Core/Connector
  pins, stop services or enable the presentation by default. Qualification and
  remaining gates are tracked in `NEXUS_HOME_ESTADOS_R1`.

## 0.2.2

- Add global MCP inheritance defaults, nullable agent overrides and explicit
  harness overrides, with the effective choice bound to each opening operation.
- Preserve approved host configuration and OAuth state for inherited Codex/Claude
  MCPs while continuing to inject session-scoped Nexus tools. Forward only global
  MCP-declared credential variables, never Nexus operator/session credentials.
- Correct Codex's recursive configuration merge so opting out disables existing
  global MCP entries. Global policy changes preserve already-running sessions.
- Require Connector Core 0.0.3; remote hosts should use Connector 0.0.2.

## 0.2.1

- Isolate local runtime recovery and event publication by agent, with durable
  admission fences, independent retries, scoped diagnostics and operator recovery.
- Resume after confirmed local owner process exit without waiting for stale locks;
  reconcile interrupted pre-open operations across repeated restarts.
- Keep unclaimed messages eligible for automatic recovery and stop polling closed
  streams only after their resource release and complete event drain are proven.
- Listen on all IPv4 interfaces by default, with explicit loopback overrides
  and unchanged remote operator and agent authentication.
- Deliver broadcast and handoff fanout through eligible runtime connections.
- Deduplicate broadcast timeline entries, prefer handoff titles, and constrain message widths.
- Archive agents with runtime history while revoking access and preserving records.
- Refresh workspace choices and reuse normalized workspace paths in agent setup.
- Keep local installation checks available while runtime reconciliation is pending.
- Recover fenced Windows runtime containers automatically, continue reconciliation
  after the initial retry budget, and provide audited last-resort recovery in Agents.
- Require Connector Core 0.0.2.
- Drain retained local events for inactive and archived agents during recovery,
  without restoring access or creating actionable native approval requests.

## 0.2.0 development

- Complete the PR #34 remediation implementation and approved local Codex/Claude
  qualification, with additive schema064 and verified local0.2.0 installation.
  The final report is `plans/pr34-remediation/P12_FINAL_AUDIT.md`; Pi native and
  dedicated Claude attach remain explicitly unqualified (`NOT_RUN`). No merge
  or package publication is implied by the local installation.

- Surface58/schema064 integrates approved external Nexus sessions with attach
  handoff claim, authenticated ACK and canonical complete/reject. Native attach
  remains unconfirmed injection: no fabricated native ACK, result or managed-work
  capability. Old writers are fenced; referenced session audit history is retained.
- Schema063 adds optional nonexecuting context observation for explicitly capable
  adapters while keeping one executor per inbox delivery. The four native adapters
  do not advertise this additional capability; a fifth fixture adapter proves it.
- Schema062 stops new executable admission when the owner cannot preserve captured
  results, including independent stdio writers, while retaining recovery state.
- Surface57 normalizes canonical conversational payloads and preserves legacy
  text/content at the boundary with explicit conflict rejection.

- Redact resolved backend credentials before native diagnostics, journal, result
  and approval projection, including split streaming values; preserve native
  correlation and typed pre-write retry proofs.

- Surface56/schema061 selects approved equivalent endpoints only after proven
  non-delivery, preserving logical identity, admission context and work authority.
- Surface55/schema060 retries transient local lane refusals only before native
  write, with durable deadlines, bounded backoff/jitter and unchanged delivery identity.
- Surface54/schema059 preserves immutable delivery attempt observations across
  owner changes, with bounded operator detail inspection and honest upgrade snapshots.
- Allow audited operator release of a proven pre-write conversation rejection
  to its original pull inbox, preserving attempt evidence and handoff authority.
- Surface53/schema058 bounds unresolved inbox transport backlog transactionally
  and prevents one agent's endpoints from occupying all normal dispatch workers.
  Native result observation no longer stands in for a blocked call returning.
- Surface52 exposes and enforces per-session capabilities qualified by trusted
  protocol probes and restricted by approved profiles, including connection reuse.
  Unknown contracts cannot inherit execution from advertised adapter capabilities.
- Surface51 enforces registered adapter conversation/control restrictions at
  admission and revalidation; unsupported transport leaves logical inbox delivery intact.
- Add a tested repository procedure for combined offline SQLite/journal/artifact
  backup and restore; strict snapshot validation never repairs incomplete tails.
- Surface50/schema057 fences incompatible writers and mismatched message producers
  at SQLite admission, including connections opened before runtime activation.
- Surface49 connects compatible Codex sessions through one live production
  connection while preserving per-session events, ownership and isolated profiles.
- Native event capture no longer waits on SQLite projection; bounded journal
  batches preserve durable output during streaming bursts and commit atomically.
- Surface 48 requires server-owned control compatibility at admission and dispatch;
  missing/unknown evidence cannot enable steering or interruption by declaration.
  Pi now observes its executable version through a bounded owned probe.
- Surface 47 requires exact integer cc-socks peerProtocol=1 at attach open and
  before send, and persists its redacted observation without inventing an ACK.
- Surface 46 observes Claude stream's approved executable version in a bounded,
  owned probe before readiness. Exact qualified request contracts satisfy explicit
  profile requirements; unknown versions never inherit compatibility by prefix.
- Surface 45 enforces required native request contracts before readiness and maps
  explicit rejection to Codex cancel-only choices without granting policy amendments.
- Surface 44 and migration056 persist redacted native compatibility observations
  separately from caller metadata; an observed version does not verify capabilities.
- Surface 43 and additive migration055 provide explicit operator recovery of managed
  handoffs, preserving attempt facts and fencing stale claim completion without replay.
- Surface 42 and additive migration054 add audited operator operation recovery.
  Cancel only before send-intent, explicitly release uncertain conversation
  delivery to its original inbox, or abandon uncertain command tracking. Current
  attempts are fenced; risk acknowledgement and idempotency are required. Native
  uncertainty/ACK and late captured results remain honest, without automatic replay.

- The operator Approvals dashboard accepts explicit native question/form answers
  for supported Codex and Claude requests. Opening a request submits no defaults.
  Permission decisions remain distinct from input and native delivery; expired
  requests expose their state without an answer control.

- Surface 41 adds scoped discovery through `harness_list(view="bindings")`
  and REST `/harness/bindings`. Endpoints and bounded session history group under
  the canonical agent; current grants and policy restrict visibility. Private
  configuration is omitted; declared capabilities and stored readiness do not
  claim native version verification or process liveness.

- Surface 40 adds revision-fenced profile and endpoint editing/deactivation.
  Changes atomically revoke affected grants and boot approvals; old runtimes
  retain history but cannot borrow the new profile's authority. Migration 053
  extends the existing access audit with redacted configuration change metadata.

- Runtime administration surface 39: `harness_list` endpoint/profile views
  reuse REST services, strict request validation and revision fences. Profile
  discovery on REST/MCP redacts launch paths, environment and secret references.
  Existing endpoint creation, notification updates, boot and reconciliation are
  available without adding per-adapter tools. Full release gates remain pending.

- Start the PR #34 remediation on `feature/v0.2.0`. Package metadata is
  0.2.0; implementation and acceptance gates are tracked in
  `plans/pr34-remediation/IMPLEMENTATION_STATUS.md`. This is not a release
  readiness claim.

### Added

- Added native, bidirectional, non-polling harness sessions (ADR 0004):
  Nexus can now spawn and hold live sessions with `pi`, `codex`, and
  `claude_code` (`stream` substrate), plus send-only injection into an
  already-running interactive Claude Code session via `cc-socks`
  (`claude_code`/`attach`). New MCP tools `harness_list`, `harness_open`,
  `harness_send`, `harness_steer`, `harness_interrupt`, `harness_close`,
  `harness_get`, `harness_event_list`, mirrored at full parity on
  `GET /api/v1/harness/kinds` and `/api/v1/harness/sessions/...`. A live
  session's `turn_completed`/`error` events are also delivered as ordinary
  messages through the existing per-recipient inbox (`notify_target`), and
  the existing routing grammar (`direct`/`capability`/`role`/`tag`) can now
  address a live session's turn input directly through `message_create`, as
  a best-effort hand-off (see the operator guide for its real limits).
  `harness_open`'s `backend` parameter lets a caller select the session's
  model provider/model explicitly instead of silently inheriting the
  operator's own ambient CLI config. New operator documentation:
  [`docs/harness-integrations/operator-guide.md`](docs/harness-integrations/operator-guide.md).

## 0.1.10 - 2026-09-16

### Fixed

- Standardized the message artifact cap at 20 across transports: the dashboard
  Meta-harness REST route no longer applies its own 10-attachment pydantic
  fence, so over-limit lists are rejected by the domain `MAX_ARTIFACTS` with
  the same `{count, max}` diagnostics on REST and MCP.
- Capped tag selector value lists at 20 values per key (`MAX_TAG_VALUES`,
  counted before de-duplication) and made the de-duplication set-based,
  removing the O(n²) scan reachable from `message_create`/`handoff_create`
  tag targets and agent tag registration.
- Added a 256-character ceiling (`MAX_TARGET_FIELD_LENGTH`) to the routing
  target grammar's identifier fields (`agent_id`, `role`, `capability`
  names), so a target can no longer persist an arbitrarily large string.
- Added a 128-character per-item ceiling (`MAX_DEPENDENCY_ID_LENGTH`) to
  `handoff_create`'s `depends_on` ids, mirroring `acceptance_criteria`'s
  per-item bound.
- Rejected exact-duplicate artifact references on `message_create` (a
  duplicate is a caller mistake, never silently deduped - mirroring the
  handoff bounded-list contracts); the error names the offending index and
  the duplicated reference.
- Capped message artifact references at 20 (`MAX_ARTIFACTS`); over-limit lists
  now fail validation with `{count, max}` details before anything is written.
  Note: a HITL approval created before the upgrade with more than 20 artifact
  references becomes un-executable (each approve attempt re-validates and
  reverts to pending); reject such pending approvals and resend within the cap.
- Resynced the dashboard ColorPicker draft text when the `value` prop changes
  while the component stays mounted, so opening another agent's edit form no
  longer shows the previous agent's color.

### Changed

- Bumped the package and distribution metadata from 0.1.9 to 0.1.10.
- Consolidated the duplicated bounded-list count check (acceptance criteria,
  dependencies, message artifacts, tag values) into the shared domain helper
  `check_list_size`.
- REST error envelopes now carry `VALIDATION_ERROR` details (e.g. the
  bounded-list `{count, max}` diagnostics) instead of the lean envelope.
- Documented the 20-artifact cap in the `message_create` MCP parameter
  description and in the `tool-docs/messages` reference resource (version
  bumped to 4 so clients invalidate their cached doc).

## 0.1.9 - 2026-09-03

### Added

- Added list/grid switching to the Artifacts catalog. The Explorer-style grid
  uses type-aware icons and places each artifact's name and size below it.
- Added aggregate acknowledgement flags to outgoing Meta-harness messages,
  with a per-recipient modal showing queued, received, and read timestamps.
- Added the `meta_harness_receipt_display` setting. Inline flags are the
  default; `timeline` preserves the previous separate receipt messages.

### Changed

- Bumped the package and distribution metadata from 0.1.8 to 0.1.9.
- Grey acknowledgement flags now identify messages still waiting on one or
  more targets; they turn green only after every target acknowledges.
- Meta-harness acknowledgement indicators now blend into the message footer
  instead of appearing as badges, and their detail modal opens only on click.
- Completed acknowledgement indicators use a stronger green treatment, image
  artifacts render directly in both preview sizes without Raw/Rich controls,
  and CSV artifacts gain a table renderer in the modal's Rich mode.

## 0.1.7 - 2026-09-02

### Added

- Added the Meta-harness dashboard chat, combining private and broadcast
  messages, direct and broadcast handoffs, agent replies, and terminal handoff
  outcomes in one chronological, agent-filterable timeline.
- Added the operator-only `POST /api/v1/meta-harness/send` surface. It delegates
  to the normal message and handoff use cases, so permissions, communication
  scope, policies, guardrails, and HITL remain enforced.
- Added guardrail assignment by agent capability while preserving explicit
  agent groups and direct agent assignments.

### Changed

- Reworked the Guardrails screen to separate agent-group composition from rule
  configuration, auto-populate agent choices, explain inspected content fields,
  and assist regular-expression authoring with examples and validation.
- Added agent completion results and rejection reasons to Handoff cards and
  details, clearly separated from the original request payload.
- Render structured Meta-harness content as readable fields and lists instead
  of raw JSON.
- Refined the Meta-harness composer to start at one line, grow up to eight,
  blend into the conversation background, and open its recipient menu upward.
- Added on-demand Meta-harness history in batches of 20 with scroll-position
  preservation when older messages are prepended.

### Fixed

- Corrected guardrail assignment and rule validation failures found during the
  usability review.
- Removed competing page-level scroll containers from the dashboard shell.
- Kept newly observed Meta-harness turns at the end of the live conversation,
  even when an existing producer reports a skewed timestamp.
- Prevented deletion of the reserved `operator` identity in both the dashboard
  and the HTTP management API.

### Validation

- Passed the complete suite with 1,594 tests passing and 2 skipped.
- Built the production dashboard and exercised private messages, broadcast
  handoffs, agent replies, result formatting, and agent filtering against an
  isolated live server.

## 0.1.6 - 2026-09-01

### Fixed

- Rebuilt the MCP v1 FastMCP settings model after import so
  `pydantic-settings` 2.15+ no longer reports an unresolved `lifespan`
  forward reference during stdio or HTTP server startup.

### Changed

- Constrained the MCP Python SDK dependency to the compatible v1 line
  (`mcp>=1.0,<2`), keeping the eventual v2 migration explicit.

### Validation

- Verified the installed `okto-nexus serve` executable with the local MiniLM
  embedding provider and a live `/healthz` request.
- Passed the complete test suite with 1,589 tests passing and 2 skipped.

## 0.1.5 - 2026-08-31

### Added

- Rendered `kind`-based message notifications as distinct semantic cards in
  the Graph conversation drawer, including read receipts and handoff outcomes.

### Fixed

- Restored the live MCP smoke test on clean stores by no longer announcing
  capabilities that have not been registered in the fail-closed catalog.

### Documentation

- Documented the live stdio MCP smoke-test workflow, its isolated temporary
  state, cross-platform commands, and successful completion signal.

### Validation

- Verified the real two-agent stdio flow and the complete test suite.

## 0.1.4 - 2026-08-23

### Added

- Detailed and compact activity-based graph representations for agents, with
  profile colours, live status badges, relationship context, and conversations.
- Event timeline visualization with time buckets and expanded filters for
  workspaces, streams, event types, agents, recipients, traces, and time ranges.
- Message-detail hydration and richer filtering for handoff and event APIs.
- Workspace display names and catalog import/export workflows in the dashboard.
- Repository ownership metadata for the main branch.
- Complete PyPI project URLs, keywords, and supported-Python classifiers.
- Contributor and security policies plus structured bug, feature, and
  integration issue forms.
- A dedicated documentation-assets directory for product screenshots.

### Changed

- Improved the Agents, Approvals, Communication, Events, Graph, Guardrails,
  Handoffs, Messages, Policies, and Workspaces dashboard views.
- Advanced the MCP guidance surface to revision 32 while retaining database
  migration 026 and the existing 43-tool default / 46-tool memory-enabled
  surface.
- Clarified that the role and communication profile returned by
  `agent_whoami` form the agent's default operating contract unless explicitly
  overridden for the current task.
- Defined handoffs as the traceable mechanism for executable work, broadcasts
  as shared informational alignment, and direct messages as conversational
  coordination.

### Validation

- Expanded coverage for conversations, HTTP observability APIs, resources,
  surface metrics, feature flags, memory, handoff dependencies, health, replay,
  and verification behavior.
- Added a focused package-metadata regression test.
