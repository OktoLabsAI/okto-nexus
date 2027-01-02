// Help modal - the Pulse HelpPanel pattern: section list on the left,
// scrollable content on the right, Nexus-specific topics.

import { type ReactNode, useState } from "react";
import { useEscape } from "../hooks/useEscape";
import { MCPCredentialsHelp } from './MCPCredentialsHelp';
import {
  House,
  Activity,
  Bot,
  Brain,
  CheckSquare,
  Files,
  KanbanSquare,
  KeyRound,
  Laptop,
  MessagesSquare,
  Rocket,
  Settings,
  Shield,
  ShieldAlert,
  Smartphone,
  Tags,
  TerminalSquare,
  X,
} from "lucide-react";

interface Section {
  id: string;
  title: string;
  icon: ReactNode;
  content: ReactNode;
}

const H = ({ children }: { children: ReactNode }) => (
  <h3 className="font-display font-semibold text-sm text-surface-900 dark:text-surface-100 mt-4 first:mt-0 mb-1.5">
    {children}
  </h3>
);
const P = ({ children }: { children: ReactNode }) => (
  <p className="text-xs text-surface-600 dark:text-surface-400 leading-relaxed mb-2">
    {children}
  </p>
);
const Code = ({ children }: { children: ReactNode }) => (
  <pre className="text-[11px] font-mono bg-surface-100 dark:bg-surface-900 border border-surface-200 dark:border-surface-700 rounded-lg p-2.5 overflow-x-auto mb-2 text-surface-700 dark:text-surface-300">
    {children}
  </pre>
);
const Li = ({ children }: { children: ReactNode }) => (
  <li className="text-xs text-surface-600 dark:text-surface-400 leading-relaxed">
    {children}
  </li>
);

const SECTIONS: Section[] = [
  {
    id: "quickstart",
    title: "Quickstart",
    icon: <Rocket size={14} />,
    content: (
      <>
        <H>1. Create an agent</H>
        <P>
          Open <b>Agents</b> and select <b>New agent</b>. Choose a harness that
          is installed on this machine and a project folder. Its terminal opens
          here, and you use it as in your own terminal. Open the agent again
          to continue the same conversation. Select the pencil to change its
          name, color and face.
        </P>
        <H>2. Write to it</H>
        <P>
          Open <b>Conversations</b>, choose the agent and write. The message
          enters the conversation that its terminal uses. Messages between
          agents, and their answers, do the same. To let an agent wait until it
          looks, turn on <b>Choose when each agent receives messages</b> in{' '}
          <b>Advanced → System settings</b>, and then change that agent. The
          history of each agent also shows these messages, with the face, the
          color and the harness of the sender.
        </P>
        <P>
          Select <b>Ask outside its conversation (btw)</b> for an answer that
          does not change it: a new session does only that, answers and ends. The
          question and its answer have their own color. Select{" "}
          <b>Follow as work</b> to see the state and the result of a task.{" "}
          <b>All agents</b> sends one message to the agents that you choose.
        </P>
        <H>3. Connect a harness that already runs</H>
        <P>
          In <b>Agents</b>, select <b>Connect a running harness</b>. You can
          continue one of its sessions here, with its history and settings. Or
          keep it in its own terminal and run the command that the window
          shows: it then appears in Conversations and reads your message the
          next time it checks Nexus.
        </P>
        <H>Keep teams together</H>
        <P>
          Give the agents of one team the same group: select <b>New group</b> in{" "}
          <b>Agents</b>, or write its name in the form of an agent. <b>Agents</b>{" "}
          and <b>Conversations</b> then show them together below the name, which
          opens and closes them. On <b>Home</b>, choose <b>By group</b>. A group
          is only a name. It changes no rule, permission or message.
        </P>
        <H>Files and pending items</H>
        <P>
          <b>Files</b> has what the agents shared. The bell appears at the top
          when something waits for you.
        </P>
        <H>More detail</H>
        <P>
          <b>Advanced</b> has the handoffs, the history, the rules,
          other machines and the settings. The other topics of this help explain
          them.
        </P>
      </>
    ),
  },
  {
    id: "agents",
    title: "Access and keys",
    icon: <KeyRound size={14} />,
    content: (
      <>
        <H>Where it is</H>
        <P>
          Edit an agent and select <b>Access</b>. The window has its permissions,
          tags, role, capabilities and state. <b>Advanced → Rules →
          Permissions</b> shows the access of every agent on one page.
        </P>
        <H>Keys</H>
        <P>
          An agent that you create here needs no key from you: Nexus gives its
          harness a temporary one. A harness that you connect yourself uses an
          <code> nxs_…</code> key. Nexus shows it once and keeps only its hash.
        </P>
        <ul className="list-disc pl-4 space-y-1 mb-2">
          <Li>
            <b>New key</b>: the old key stops at once and the new one is shown
            once.
          </Li>
          <Li>
            <b>Disable</b>: stops the access and keeps the history. You can
            enable the agent again.
          </Li>
          <Li>
            <b>Delete</b>: removes the agent and its key. The history stays when
            it refers to the agent.
          </Li>
        </ul>
        <H>Permissions</H>
        <P>
          An agent has full access until you choose a preset: Coordinator,
          Worker, Observer or your own. You can then change single permissions
          and limits. A change applies at once.
        </P>
        <H>Migrating stdio (V1) agents</H>
        <Code>okto-nexus admin issue-keys --project-root .</Code>
        <P>
          Issues keys in batch only for agents that have none (additive and
          idempotent).
        </P>
      </>
    ),
  },
  {id: 'mcp-credentials', title: 'MCP credentials', icon: <KeyRound size={14} />, content: <MCPCredentialsHelp />},
  {
    id: 'computers',
    title: 'Other computers',
    icon: <Laptop size={14}/>,
    content: (
      <>
        <H>Use the harnesses of another computer</H>
        <P><b>Agents → Connect a computer</b> shows one command for the other computer, which needs macOS or Linux.
          Both sides then show a code. Compare it, answer <code>y</code> there and select <b>Allow</b> here.</P>
        <P>Choose the computer when you create or edit an agent. Its harness runs there, with the account that you
          signed in to on that computer.</P>
        <H>When the connection stops</H>
        <P>It comes back by itself, however long it takes. The terminals and the answers continue on the other computer,
          also when Nexus restarts. A message that waits is delivered once. A restart of the other computer closes its
          terminals, and the conversations stay in the harness.</P>
        <Code>okto-nexus-connector status</Code>
        <P>Run it on the other computer to see the state and the cause. <code>okto-nexus-connector reconnect</code> tries again now.</P>
        <H>The computer does not reach Nexus</H>
        <P>Both computers must be on the same network or VPN. Allow incoming connections for Nexus in the firewall of this
          computer. The command has the address and the port that must be reachable.</P>
        <H>Access</H>
        <P>The connection is encrypted and each computer has its own credential. This Nexus can run programs there with your
          account, so connect only computers that you trust to it. <b>Remove</b> ends the access at once.</P>
      </>
    ),
  },
  {
    id: 'phones',
    title: 'Phones',
    icon: <Smartphone size={14}/>,
    content: (
      <>
        <H>Use Nexus from your phone</H>
        <P>Select <b>Enable the mobile app</b> in <b>Advanced → System settings</b> and save. The page <b>Phones</b> then appears in the
          menu. <b>Connect a phone</b> shows a QR code for the Okto Nexus app. Both screens then show the same six characters.
          Compare them and select <b>Allow</b>.</P>
        <H>Away from home</H>
        <P>Without the sign-in, the app works only in your local network. To use it away from home too, you need an invitation. Select
          <b> Sign in</b> on the page <b>Phones</b>, and then open the app once at home. The sign-in counts for this computer and all its
          phones. The server on the way passes on encrypted data and cannot read it.</P>
        <P>The page shows <b>Sign in</b> only when this Nexus knows a sign-in service.</P>
        <H>Access</H>
        <P>A phone that you allowed can do what you can do at this computer, also use terminals. <b>Phones → Remove</b> ends its access
          at once.</P>
      </>
    ),
  },
  {
    id: "runtime",
    title: "Runtime setup",
    icon: <Bot size={14} />,
    content: (
      <>
        <H>Choose where the harness runs</H>
        <P>
          Nexus uses Connector Core to discover and control supported Codex,
          Claude Code and Pi installations. In <b>Advanced → Managed connections → Connections</b>,
          Local means the Nexus Server machine; Remote means a machine running
          Connector. All permits either location; it does not authorize two
          simultaneous execution owners for the same agent identity.
        </P>
        <P>
          Runtime manages execution and message delivery. Nexus tools provide
          structured actions such as sending to another agent, claiming a
          handoff and publishing a result. Tool availability depends on the
          adapter and its configuration. <b>MCP only</b> disables managed
          execution while preserving independent MCP access.
        </P>
        <H>Follow the connection workflow</H>
        <ol className="list-decimal pl-4 space-y-2 mb-2">
          <Li><b>Host &amp; harness:</b> choose runtime access, execution host,
            harness and session context. Import or export portable JSON here.</Li>
          <Li><b>Installation:</b> choose the workspace and discovered installation.
            Verification runs automatically. Use Details to distinguish paths
            and sources; use Retry if verification fails.</Li>
          <Li><b>Folders &amp; login:</b> provide a workspace name and existing
            absolute workspace folder on the execution host. Review the optional
            login directory suggested by discovery; it uses the harness&apos;s account.</Li>
          <Li><b>Connection:</b> give the connection a name.</Li>
          <Li><b>Preferences:</b> review available model, reasoning effort and
            other harness settings. Only supported settings appear. Choose
            Ask for approval or Always allow for Nexus tool access.</Li>
          <Li><b>Authorization:</b> choose duration and action limits, or Unlimited.
            Next authorizes the temporary test and the selected execution scope.</Li>
          <Li><b>Test:</b> select Test connection. Follow the progress indicator
            and expand Details when needed. After success, select <b>Finish</b>
            to save the connection.</Li>
        </ol>
        <P>
          Required fields are labeled. Green steps are complete, yellow steps
          need review and faded steps are not completed. Next keeps your draft;
          the connection configuration is saved at Finish. Remote and MCP-only
          selections have a shorter path; remote setup continues on the Connector.
        </P>
        <H>Verify delivery after setup</H>
        <P>
          The connection test checks installation, provider login and a real
          model response in a temporary session, then closes it. It does not
          test Nexus message routing. After Finish, write to the agent in
          Conversations and check the reply.
        </P>
        <H>Session context and automatic delivery</H>
        <P>
          Set defaults in <b>Advanced → System settings → Expert settings → Connections</b> or override
          them for an agent. Shared keeps senders in one conversation. One
          session per sender separates agents but shares that sender&apos;s history
          across its sessions. One session per sender + source session isolates
          each verified source session. Messages without a verified source
          session, including operator UI messages, use a separate session per sender.
        </P>
        <P>
          Session context controls history; replies remain associated with the
          triggering delivery. Automatic runtime message handling is enabled
          by default. Close active sessions before changing the session policy,
          then review and authorize the connection again.
        </P>
        <H>Two approval settings</H>
        <P>
          Nexus tool access controls approvals for Nexus actions. Harness-native
          approval settings control the harness&apos;s own operations; Always allow
          for Nexus tools does not change those settings. Agent permissions and
          policy denials still apply.
        </P>
      </>
    ),
  },
  {
    id: "connector",
    title: "Connector",
    icon: <TerminalSquare size={14} />,
    content: (
      <>
        <H>The simple way needs no key</H>
        <P>
          For your own computers, select <b>Agents → Connect a computer</b>.
          It is one command and a code. The topic <b>Other computers</b>{" "}
          explains it.
        </P>
        <H>Run one agent with its own key</H>
        <P>
          The steps below are for <b>Advanced → Managed connections</b>.
          Install a compatible okto-nexus-connector CLI and the desired harness
          on the execution computer. Sign in to the harness there. Nexus keeps
          agent identities, routing and approvals; the Connector daemon uses
          Core to run the harness on that computer. Its workspace, installation
          and login paths refer to that computer, not the Server.
        </P>
        <H>1. Check the Server address</H>
        <Code>{`okto-nexus-connector reach --server http://192.168.1.10:8202`}</Code>
        <P>
          Use the address of the Nexus computer in your network, with
          <code> http://</code> and the port. Nexus has no HTTPS, so the key
          travels without encryption: do this only in a network that you trust,
          a VPN or an SSH tunnel. Localhost refers to the Connector computer
          itself, or to its tunnel. reach needs no agent key and reports
          the Server version, Server Core version and minimum CLI version.
          It checks reachability, not runtime readiness or authentication.
        </P>
        <H>2. Import the agent identity</H>
        <Code>{`okto-nexus-connector identity add --server http://192.168.1.10:8202 --alias research
okto-nexus-connector identity list`}</Code>
        <P>
          Enter the existing Nexus agent API key at the hidden prompt. The key
          determines the canonical agent identity and is stored in the local
          credential vault. <code>--identity research</code> selects this local
          alias; it is not the API key. You can also add an identity inside configure.
        </P>
        <H>3. Use the guided setup</H>
        <Code>{`okto-nexus-connector configure --identity research`}</Code>
        <P>
          The terminal guide asks for the harness, local installation, workspace,
          login, preferences and authorization. By default, execution is on the
          Connector machine. It registers the executor, starts the daemon and
          submits the connection binding. If it reports awaiting operator approval
          or configuration, complete that step in Nexus or resume with an imported
          operator identity using <code>--operator-identity</code>. Reuse the reported
          <code> --request-id</code> to resume an interrupted setup.
        </P>
        <P>
          After the setup reports completion, follow its runtime start command.
          Keep the daemon running to receive work; closing the setup terminal
          does not stop it. Confirm a private message and reply in Conversations.
        </P>
        <Code>{`okto-nexus-connector daemon status
okto-nexus-connector runtime start CONNECTION_NAME
okto-nexus-connector doctor`}</Code>
        <H>Reuse a connection template</H>
        <Code>{`okto-nexus-connector configure --identity research --file connection.json`}</Code>
        <P>
          Export JSON from step 1 of Connections, or import it into another Nexus
          configuration. Templates carry harness preferences and connection
          policies. They do not carry the agent key, identity, selected installation,
          workspace path or login path. Supply destination choices in the guide or
          with flags such as <code>--project</code>, <code>--provider-home</code>{" "}
          and <code>--candidate-ref</code>. For automation, see
          <code> okto-nexus-connector connection-config apply --help</code>.
        </P>
        <H>Proxy configuration</H>
        <Code>{`okto-nexus-connector proxy set --url http://proxy.example.com:8080
okto-nexus-connector proxy show`}</Code>
        <P>
          Proxy settings apply to Connector-to-Nexus HTTP and WebSocket traffic.
          For credentials, use <code>--url-env NEXUS_PROXY_URL</code>; only the
          environment variable name is saved. Use <code>--no-proxy</code> for
          bypass hosts, <code>proxy set --direct</code> to disable proxies, or
          <code> proxy clear</code> to restore environment/system discovery.
          Restart the daemon to replace existing connections. Harness provider
          and native MCP traffic use the harness&apos;s own network settings.
        </P>
      </>
    ),
  },
  {
    id: "runtime-troubleshooting",
    title: "Runtime troubleshooting",
    icon: <Activity size={14} />,
    content: (
      <>
        <H>Start with the execution records</H>
        <P>
          Open <b>Advanced → History → Execution records</b> for connection
          failures, delivery events, recovery and runtime errors. Filter by the
          affected agent and time. Check <b>Rules → Approvals</b> for a pending
          decision and <b>Managed connections</b> for the selected
          host, installation and execution authorization. For remote execution,
          also check Connector daemon status and reach from its computer.
        </P>
        <H>The connection test passed, but there is no reply</H>
        <P>
          The test validates a temporary harness session. Confirm that you selected
          Finish, runtime access is enabled, the execution authorization is valid,
          and the selected host is online. Check the message&apos;s per-recipient
          receipt and pending questions or approvals. A successful reach request
          alone does not prove the daemon&apos;s WebSocket is connected.
        </P>
        <H>Delivery session requires reconciliation</H>
        <P>
          Nexus cannot yet confirm the retained session&apos;s state or ownership.
          Automatic runtime recovery is enabled by default in Advanced → System settings → Expert settings. New
          messages wait during recovery; already submitted work is not blindly
          replayed. If bounded recovery reports that attention is required,
          inspect the execution records and resolve the reported condition before
          retrying. Avoid repeatedly sending the same work while its outcome is unknown.
        </P>
        <H>inventory_not_fresh or installation unavailable</H>
        <P>
          The host inventory is not current enough to validate the selected
          installation. Let the host reconnect and publish fresh discovery.
          Automatic revalidation can preserve an unchanged approved installation;
          a changed executable or execution contract needs review. If the error
          persists, refresh inventory and review Installation in Connections.
        </P>
        <H>Ownership conflict or a stuck approval</H>
        <P>
          One agent identity cannot have competing runtime owners on Nexus and
          Connector. Stop or disable the previous runtime connection before moving
          it to another host. Archive an obsolete approval to remove it from the
          pending badge; archiving does not approve, reject or answer the harness.
        </P>
      </>
    ),
  },
  {
    id: "home",
    title: "Home",
    icon: <House size={14} />,
    content: (
      <>
        <H>When it opens</H>
        <P>
          Home is the first item of the menu, and the first page when you have
          an agent. Without an agent, <b>Agents</b> opens first.
        </P>
        <H>Now</H>
        <P>
          Each agent with what it works on and who asked for it. The harness
          reports when it starts, waits for you or ends, without using a model.
          Select <b>Answer</b> to open the terminal of an agent that waits for
          you. An agent of a harness that you connected yourself shows only when
          Nexus last heard from it.
        </P>
        <H>Between agents</H>
        <P>
          The map joins the agents that exchanged messages in the last 24 hours.
          A wider line means more messages, and a line moves for one minute after
          a message. Below it are the last messages between agents. Select one to
          open the conversation. With one agent, Home shows your latest messages
          with it instead.
        </P>
        <P>
          When agents have groups, <b>By group</b> puts the agents of each group
          together on the map. Select one or more groups to see only their agents
          and messages. <b>All agents</b> shows everybody without the groups.
        </P>
        <H>Handoffs</H>
        <P>
          Work that one agent gave to another, with its state, and what ended in
          the last 24 hours. <b>Advanced → Handoffs</b> has the details.
        </P>
      </>
    ),
  },
  {
    id: "messages",
    title: "Message history",
    icon: <MessagesSquare size={14} />,
    content: (
      <>
        <H>Delivery lanes</H>
        <ul className="list-disc pl-4 space-y-1 mb-2">
          <Li>
            <b>unread</b>: delivered to the inbox, not pulled yet.
          </Li>
          <Li>
            <b>delivered</b>: pulled via inbox_pull, under lease (without an
            ack it returns to unread).
          </Li>
          <Li>
            <b>read</b>: confirmed via inbox_ack. A read receipt is read when
            the agent pulls it.
          </Li>
          <Li>
            <b>parked</b>: the agent got it five times and did not confirm it.
            Nexus does not send it again on its own. In <b>Needs attention</b>{" "}
            you can send it again or dismiss it. A late inbox_ack still moves
            it to read.
          </Li>
        </ul>
        <H>History</H>
        <P>
          <b>Advanced → History → Messages</b> filters by lane and agent. Sends
          whose target resolved to nobody show the "no recipient" badge —
          sends to a nonexistent agent_id are rejected without a trace (full
          rollback, by bus design).
        </P>
      </>
    ),
  },
  {
    id: "handoffs",
    title: "Handoffs",
    icon: <KanbanSquare size={14} />,
    content: (
      <>
        <H>Single-winner work</H>
        <P>
          A handoff offers work to a pool (by capability, role or directly).
          Every eligible agent sees it; the first to call handoff_claim wins.
          Without completion within the lease, the claim expires and the work
          returns to the pool.
        </P>
        <H>The kanban</H>
        <P>
          Columns Open → Claimed → Verifying → Completed / Rejected /
          Cancelled. The operator can cancel Open/Claimed handoffs
          (confirm-guarded) — they leave the pool immediately.
        </P>
        <P>
          Only work with acceptance criteria stops in Verifying. The verifier
          that its creator chose decides, or you: <b>Pass</b> completes it, and
          <b> Fail…</b> sends it back with your feedback. Nobody can verify an
          own delivery.
        </P>
        <H>Results in context</H>
        <P>
          Completed cards include the agent response, while rejected cards
          include the rejection reason. Open a card to see the full request,
          acceptance criteria, dependencies and any verification feedback
          alongside that result.
        </P>
      </>
    ),
  },
  {
    id: "conversations",
    title: "Conversations",
    icon: <Bot size={14} />,
    content: (
      <>
        <H>Work with a state and a result</H>
        <P>
          Select <b>Follow as work</b> below the message. Nexus records it as a
          handoff. The conversation shows its state, and the result arrives as an
          answer. <b>Advanced → Handoffs</b> has all of them.
        </P>
        <H>All agents</H>
        <P>
          Appears with two or more agents. It shows every message between you and
          them, and it sends one message to the agents that you leave selected.
          To give work to only one agent, use its own conversation.
        </P>
        <H>An agent that does not receive messages at once</H>
        <P>
          You can still ask it outside its conversation. A new session starts,
          answers and ends. To change this, select{" "}
          <b>Let it receive messages at once</b>.
        </P>
        <H>A harness that you connected</H>
        <P>
          It reads your message the next time it checks Nexus. When a connection
          of a remote machine fails, the message shows the cause, and you can
          send it again. Questions of the harness appear in the conversation.
        </P>
        <H>Between agents</H>
        <P>
          The conversation of an agent also shows the messages that it exchanges
          with other agents, with an arrow to who received them.
        </P>
      </>
    ),
  },
  {
    id: "events",
    title: "Events & Live",
    icon: <Activity size={14} />,
    content: (
      <>
        <H>The live tail</H>
        <P>
          <b>Advanced → History → Events</b> is the visual successor of `okto-nexus tail`: every
          message, handoff and session writes events to the append-only log,
          and the dashboard receives them via SSE with exact cursor resume —
          a reconnection never loses or duplicates events.
        </P>
        <P>
          The chip at the top shows the connection state: ● Live, Connecting,
          Reconnecting. Any event triggers an incremental graph refresh (no
          page reload).
        </P>
      </>
    ),
  },
  {
    id: "memory",
    title: "Memory",
    icon: <Brain size={14} />,
    content: (
      <>
        <H>Workspace knowledge</H>
        <P>
          Memory is a shared, workspace-scoped store written by agents. Select
          one workspace in the header, then search by text or filter by topic.
          The mode chip tells you whether the result used semantic, lexical or
          recent ordering; semantic results also show a relevance score.
        </P>
        <H>Versions and curation</H>
        <P>
          Turn on <b>Include superseded</b> to inspect replaced entries and use
          the links in the detail panel to follow their lineage. Delete is
          permanent physical curation: it cannot be undone and does not emit a
          bus event.
        </P>
        <H>Feature availability</H>
        <P>
          The navigation entry appears when <code>feature_memory</code> is on.
          Turning it off prevents agent reads and writes but keeps existing
          entries stored.
        </P>
      </>
    ),
  },
  {
    id: "artifacts",
    title: "Files",
    icon: <Files size={14} />,
    content: (
      <>
        <H>Agent deliverables</H>
        <P>
          Files are documents or structured text that an agent shared with
          <code>artifact_put</code>. Search by name, or select <b>Filters</b>
          for the type, the agent and the date. Results are loaded in pages of 20.
          Switch between the existing list and an Explorer-style grid whose
          file icons reflect common document, code, image, media, archive and
          spreadsheet types. Open a row or tile to preview text, Markdown,
          HTML, JSON, images or PDFs, to play a video, and to download the
          original payload. Use the expand action in the right detail panel for
          a large modal preview. A video continues there from the same moment.
        </P>
        <H>Raw and Rich modes</H>
        <P>
          Expanded Markdown, HTML, JSON and CSV previews offer a <b>Rich</b> /{" "}
          <b>Raw</b> toggle. Rich Markdown is rendered, Rich JSON becomes a
          collapsible tree, Rich CSV becomes a scrollable table, and Rich HTML
          preserves embedded CSS and safe document attributes while remaining
          isolated without scripts or external resources. Images render
          directly in both preview sizes without a mode toggle.
        </P>
        <H>Where payloads live</H>
        <P>
          Artifact bytes and free-form metadata are not stored in SQLite. The
          default local adapter copies them below{" "}
          <code>
            ~/.okto_nexus/artifacts/&lt;workspace&gt;/&lt;agent&gt;/&lt;artifact-id&gt;
          </code>
          . SQLite keeps only the minimal catalog and audience fields needed
          for search, quotas and authorization.
        </P>
        <H>Files are imported</H>
        <P>
          When an agent publishes a workspace path, Nexus copies that file into
          managed artifact storage. The artifact therefore remains available if
          the original workspace file is later moved or deleted. A different
          adapter can implement the same storage port without changing the
          application service.
        </P>
      </>
    ),
  },
  {
    id: "registry",
    title: "Tags and capabilities",
    icon: <Tags size={14} />,
    content: (
      <>
        <H>Controlled vocabulary</H>
        <P>
          <b>Advanced → Rules → Tags and capabilities</b> is the source of truth for the labels agents may use.{" "}
          <b>Tags</b> define keys and allowed values for agent metadata,
          audience selectors and tag routing. <b>Capabilities</b> define the
          names agents may announce and that capability routing may target.
        </P>
        <H>Register before assigning</H>
        <P>
          Create a tag key or capability here before using it on an agent,
          policy selector or guardrail assignment. Agents can discover the
          current catalogs through <code>tag_list</code> and{" "}
          <code>capability_list</code>.
        </P>
        <H>Safe deletion</H>
        <P>
          A tag, value or capability in use cannot be deleted. The in-use panel
          identifies the agents, selectors or guardrail assignments that must
          be changed first.
        </P>
      </>
    ),
  },
  {
    id: "policies",
    title: "Policies",
    icon: <Shield size={14} />,
    content: (
      <>
        <H>Reusable governance</H>
        <P>
          A policy is a named, versioned package of communication scope and
          governance rules such as denials, quotas and approval requirements.
          Edit its name and description independently from its version history.
        </P>
        <H>Publish, then bind</H>
        <P>
          Publishing appends a new immutable version; previous versions remain
          available for audit. A policy is only staged until you bind it to an
          agent. The binding applies the policy immediately.
        </P>
        <H>Operate safely</H>
        <P>
          Export or import a policy as JSON to move it between stores. Policies
          that are still bound cannot be deleted, and the in-use panel shows
          every binding to remove. The <b>Recent denials</b> panel explains
          actions rejected by active rules.
        </P>
      </>
    ),
  },
  {
    id: "guardrails",
    title: "Guardrails",
    icon: <ShieldAlert size={14} />,
    content: (
      <>
        <H>1. Groups: choose the agents</H>
        <P>
          Groups are named, reusable lists of explicit agents. Open a group and
          select members from the automatically populated agent list. Use a
          group when the same rule must follow a curated team rather than a
          capability.
        </P>
        <H>2. Guardrails: define the content rule</H>
        <P>
          Choose the content surface and field to inspect. <code>body</code>{" "}
          means the main text content supplied on that surface. Define the match
          as plain text or a regular expression; the regex assistant offers
          examples, describes common tokens and validates the pattern before
          publication.
        </P>
        <H>3. Assignments: decide where it applies</H>
        <P>
          Target all registered agents, an explicit group, or every agent that
          announces a registered capability. Choose the latest active rule or
          pin a version, then select <b>Audit</b> to record matches or{" "}
          <b>Enforce</b> to block matching writes. An assignment can also be
          disabled without deleting it.
        </P>
        <H>Versions and deletion</H>
        <P>
          Rule versions move through draft, active, deprecated and archived
          states. A guardrail or group cannot be deleted while an assignment
          references it; remove the assignment first.
        </P>
      </>
    ),
  },
  {
    id: "approvals",
    title: "Approvals",
    icon: <CheckSquare size={14} />,
    content: (
      <>
        <H>Human-in-the-loop decisions</H>
        <P>
          Actions intercepted by a <code>require_approval</code> policy wait in{" "}
          <b>Pending approvals</b>. Expand a row to inspect its workspace, target
          and requested payload before deciding.
        </P>
        <H>Approve or reject</H>
        <P>
          Approving executes the original action with its normal effects.
          Rejecting asks for a justification and sends it back to the requester.
          Use the <b>All, Pending, Approved, Rejected and Archived</b> tabs
          and filter by date, action and agent to find a request or decision.
        </P>
        <H>Runtime decisions and archive</H>
        <P>
          Runtime-native requests display controls appropriate to their contract.
          Nexus tool approvals and harness-native approvals are separate. If a
          request is obsolete or no longer actionable, use Archive to remove it
          from the pending count while preserving its history. Archiving does
          not send a decision to the harness.
        </P>
        <H>Feature switch</H>
        <P>
          Turning off <code>feature_hitl</code> stops new interceptions. It
          does not discard existing pending requests, which remain decidable.
        </P>
      </>
    ),
  },
  {
    id: "settings",
    title: "System settings & maintenance",
    icon: <Settings size={14} />,
    content: (
      <>
        <H>Runtime parameters</H>
        <P>
          <b>Advanced → System settings</b> has what most people change.{" "}
          <b>Expert settings</b> has every parameter of the Server: lease times,
          limits, retention and security. The values stay after a restart.
          Precedence: CLI &gt; environment variable &gt; value
          saved here &gt; default — a value pinned by a flag shows as
          read-only (cli/env).
        </P>
        <H>Store maintenance</H>
        <ul className="list-disc pl-4 space-y-1 mb-2">
          <Li>
            <b>Clean up</b>: deletes the messages, events and ended sessions that
            are older than the days that you chose. <b>Check</b> only counts them.
          </Li>
          <Li>
            <b>Reset database</b>: erases the entire operational history
            (with VACUUM). By default agent identities and keys are
            preserved — unchecking the option removes them too and every MCP
            client must reconnect.
          </Li>
        </ul>
      </>
    ),
  },
  {
    id: "cli",
    title: "CLI",
    icon: <TerminalSquare size={14} />,
    content: (
      <>
        <H>Commands</H>
        <Code>{`okto-nexus serve            # HTTP hub + dashboard (port 8202)
okto-nexus serve --port 9000 --host 0.0.0.0
okto-nexus tail --project-root .   # events as NDJSON
okto-nexus admin prune --project-root . --dry-run
okto-nexus admin issue-keys --project-root .
okto-nexus --help           # command reference; MCP uses HTTP /mcp`}</Code>
        <H>Binding beyond loopback</H>
        <P>
          With --host 0.0.0.0, direct localhost access remains open. The dashboard
          opens only on the computer of Nexus. For the remote dashboard, clear Open
          Nexus only on this computer in Advanced → System settings, and configure a
          username and password in Operator access. Sessions last eight hours; Sign out
          ends the session, and changing the password signs out all sessions.
          MCP and Connector continue to use agent API keys. From
          another network, use an SSH tunnel: it encrypts everything, and it also
          opens the terminals.
        </P>
      </>
    ),
  },
];

export function HelpModal({ onClose }: { onClose: () => void }) {
  const [active, setActive] = useState("quickstart");
  useEscape(onClose);
  const section = SECTIONS.find((s) => s.id === active) ?? SECTIONS[0];

  return (
    <div
      className="fixed inset-0 z-50 bg-black/40 backdrop-blur-sm flex items-center justify-center"
      onClick={onClose}
    >
      <div
        className="relative w-[900px] max-w-[95vw] bg-white dark:bg-surface-900 rounded-xl shadow-2xl h-[85vh] flex flex-col overflow-hidden border border-surface-200/50 dark:border-surface-700/50"
        onClick={(e) => e.stopPropagation()}
        data-testid="help-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="help-modal-title"
      >
        <div className="px-5 py-3 border-b border-surface-200/60 dark:border-surface-700/50 flex items-center justify-between shrink-0">
          <h2
            id="help-modal-title"
            className="font-display font-semibold text-sm text-surface-900 dark:text-surface-100"
          >
            Help — Okto Nexus
          </h2>
          <button
            onClick={onClose}
            className="p-1.5 text-surface-400 hover:text-surface-600 dark:hover:text-surface-300 hover:bg-surface-100 dark:hover:bg-white/10 rounded-lg"
            aria-label="Close help"
          >
            <X size={16} />
          </button>
        </div>
        <div className="flex flex-1 min-h-0">
          <aside
            className="w-48 shrink-0 border-r border-surface-200/60 dark:border-surface-700/50 overflow-y-auto p-2"
            aria-label="Help topics"
          >
            {SECTIONS.map((s) => (
              <button
                key={s.id}
                onClick={() => setActive(s.id)}
                className={`w-full flex items-center gap-2 px-3 py-2 rounded-lg text-left text-xs transition-colors ${
                  s.id === active
                    ? "bg-accent-100 text-accent-700 dark:bg-accent-900/60 dark:text-accent-200"
                    : "text-surface-600 hover:bg-surface-100 dark:text-surface-400 dark:hover:bg-surface-800"
                }`}
                aria-pressed={s.id === active}
              >
                {s.icon}
                {s.title}
              </button>
            ))}
          </aside>
          <main key={section.id} className="flex-1 min-w-0 overflow-y-auto p-5">{section.content}</main>
        </div>
      </div>
    </div>
  );
}
