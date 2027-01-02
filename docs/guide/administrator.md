<!-- description: Set up AI agents, permissions and rules by saying what you want. The Administrator shows each change and asks before it matters. -->
# Administrator

You can set up everything in Nexus by hand. You can also say it.

Open **Administrator**, choose a harness (Claude Code, Codex or Pi) and a model, and write what you
want:

> Create an agent that reviews code in my shop project.

> No agent may write to all the others at once.

> Show me what each agent may do.

> Put Atlas and Nova in the group Backend.

It can create and change agents, their groups, permissions, tags, policies, guardrails, communication styles,
settings and computers. When you give an agent another harness and do not say what happens with its
[history](agents.md#give-an-agent-another-harness), it asks you.

![The Administrator asks for permission for eight changes](../assets/administrator.jpg)

## You stay in control

- **Each change appears in the chat.**
- **It asks first** when a change deletes something, gives more freedom or changes the settings.
  Select **Allow** or **Refuse**. With several changes, **Allow all** answers them together.
- **Nexus writes the question, not the model**, and then does exactly what the question says.
- **Only you can talk to it.** It is not an agent. No agent can see it, write to it or use its tools.
- **It has no terminal and no files.** It can list the names of folders to find a project, but it
  cannot open a file.

It cannot read conversations, see or create keys, answer approvals, connect a new computer or erase
the database. You do this yourself.

## Good to know

- It uses your account of the harness. Each request is one run.
- Antigravity cannot start without its own tools, so it is not in the list.
- Everything that it did stays in the chat and in the audit of the operator.
- The chat opens only on the computer that runs Nexus.
