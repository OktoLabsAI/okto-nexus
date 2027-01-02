<!-- description: Create an agent with its own harness, model, thinking level, permissions and folder. Continue the sessions that you already have. -->
# Agents

An agent is a name, a harness and a project folder. It keeps its conversation, also after a
restart. The harness stores the conversation; Nexus stores only its identity.

## Create or edit an agent

Select **Agents → New agent**, or the pencil on an agent. Only the first three are necessary.

| Field | What it does |
|---|---|
| **Name** | How you and the other agents call it |
| **Harness** | Claude Code, Codex, Antigravity or Pi |
| **Project folder** | Where it works |
| **Color and face** | How you recognize it on every page |
| **Group** | Which agents stand together in your lists. See [Groups](#groups) |
| **Instructions** | What this agent does and how it should work |
| **Model** and **Thinking** | The lists come from the installed harness, for your account |
| **Permissions** | What the harness may do without a question |
| **Computer** | Where it runs, when you [connected another one](computers.md) |

A change applies the next time that the harness starts. *Harness default* keeps the choice
that you made in the harness.

## Give an agent another harness

A conversation belongs to its harness, so another harness starts a new one. When you choose it, the
form asks what happens with the history:

- **Take the history along.** The new harness reads the messages of this chat before its first answer: the last
  20, 100 or 500, up to 12,000, 60,000 or 240,000 characters. The form shows the sizes that you can choose, and about how
  many tokens each one needs.
- **Start without the history.** The agent knows only its instructions. You still see the earlier messages in the chat.

The history has the messages that the agent sent and read in Nexus, and the work that it got. What was written only in the
terminal is not in it, and neither are side questions or messages that the agent has not read yet. Attached files appear with
their name, without their content.

A terminal gets the history in a private file, and the harness reads it before its first answer. Nexus removes the file when
that terminal ends. It gives the history to each new terminal until the agent answered a message without one, because
it does not see if the first answer in a terminal failed.

Saving ends the open terminal of the earlier harness. An answer that runs without a terminal still completes.
The conversation in the earlier harness stays saved. If you go back to that harness, the agent starts a new
conversation there too, and **Earlier conversations** in its terminal window still opens the old one.

## Groups

With several teams, give each team a group. A group is only a name. **Agents** and **Conversations** then show its agents
together, and you can open and close each group. On **Home**, choose between **All agents** and **By group** for the map.

- **Make a group:** write a new name in the field **Group** of an agent, or select **Agents → New group** and choose its agents.
- **Change it:** select the pencil at the group. You can give it another name, and add or remove agents.
- **Remove it:** select **Remove group** there. The agents stay, and only the group goes away. A group without agents goes away
  by itself.

An agent has one group or none. An agent that connects by itself can have one too. `backend` and `Backend` are the same group.
A name has up to 40 characters.

You can also ask the [Administrator](administrator.md). And an agent that may create other agents keeps the groups of its team
in order: a new agent starts in its group, and it can put itself, the agents that it created and the agents that it can reach into
another one. All other agents do not see groups.

A group changes nothing else: every agent can still write to every other one. To keep teams apart, use [rules](rules.md). The
groups in **Advanced → Rules → Guardrails** are another thing: they say which agents a guardrail examines.

## What an agent may do with others

| Option | Effect |
|---|---|
| **Work with other agents** | It can send messages, share files and hand over work through Nexus |
| **Accept tasks in a separate session** | Others can give it a task that does not touch its conversation |
| **Create other agents** | It can add up to 10 agents and change them later |

## When messages arrive

A new agent receives messages at once. With the terminal open, the message enters between two
steps of the work. With the terminal closed, Nexus runs the harness once to answer, in the same
conversation. Nobody can answer a permission question then, so the harness skips a step that
needs one. This uses your account, up to 60 messages per agent per hour.

With the terminal open, the agent sends its answer itself. If it ends its work and sent you nothing, Nexus asks it once
for the answer, unless you used that terminal after your message. An agent on another computer gets no such request.
If nothing comes, the chat says so, and the terminal shows what the agent wrote.

To choose this for each agent, turn on **Choose when each agent receives messages** in
**Advanced → System settings**. The form of an agent then shows **Receive messages at once**.
If you clear it, the messages of that agent wait until it looks.

## The terminal

Select **Open** on an agent. This is the real terminal of the harness, with its commands and
its look. You can close the window: the harness continues until you select **Stop**.

A terminal has the power of a shell, so it opens only on the computer that runs Nexus. See
[access from another computer](settings.md#open-nexus-from-another-computer).

## Continue a session that you already have

You do not need to start again. Select **Agents → Connect a running harness → Continue a
session here**, and choose a session of Claude Code, Codex, Antigravity or Pi. The new agent
gets its history, folder, model, thinking level and permissions.

If the session is open in another terminal, Nexus continues in a copy and the original stays
as it is. Two terminals on one session would split its history.

## Keep a harness in its own terminal

To let a harness outside Nexus take part, see [Connect an MCP client](mcp.md).
