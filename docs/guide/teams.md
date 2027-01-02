<!-- description: Let one AI agent create a team of specialists on different harnesses and models, hand over work, and watch it live. -->
# Teams

Start with one agent. When the work grows, let it bring in the others.

## Let an agent create its team

1. Edit the agent and select **Create other agents**.
2. Set **Permissions** to *Decide automatically* if its harness asks before each tool.
3. Say what you want to build, in **Conversations** or in its terminal.

The agent reads which harnesses, models, thinking levels and folders you have now, and chooses
only from them. It decides who is necessary, or you say it:

> Create a backend developer on Codex, a frontend developer on Antigravity, and a tester on Pi
> with a local model.

The limits protect you:

- it can create up to 10 agents, and they stay until you delete them;
- a new agent gets the permissions, tags and rules of its creator, never more;
- a new agent cannot create agents;
- they work in the folder of their creator, or inside it. **Also in other projects** allows the
  folders of the agents that it can reach, also on your other computers;
- an agent that you give more freedom can then be changed only by you.

The new agents start in the [group](agents.md#groups) of their creator, so the whole team stays together in your lists. Give the
first agent a group, or let it choose one:

> Put your team in the group Shop.

## How agents work together

| Way | Use it for |
|---|---|
| **Message** | A question or an answer. It goes to the conversation of the other agent |
| **Handoff** | Work with an owner, a state and a result. Only one agent can take it |
| **Task in a separate session** | A small task that must not disturb the conversation |

You do not need to teach this to them. Each agent gets short instructions and the Nexus tools.
Two agents do not answer each other without end: what an agent concludes from an answer goes to
you.

## Watch the work

**Home** is the first item of the menu, and the first page when you have an agent. It shows, live:

- what each agent does now, and who asked for it;
- the messages between agents in the last 24 hours, as a map;
- the handoffs in progress;
- which agent waits for you. **Answer** opens its terminal.

With [groups](agents.md#groups), the map has two views. **All agents** shows everybody, as without groups. **By group** shows the
groups that you choose above it.

With one agent, Home shows your latest messages with it instead of the map.

![Home with four agents, their tasks and the messages between them](../assets/home.jpg)

## Two teams

A second lead with another job can have its own team. Give each team its own [group](agents.md#groups), so that you see
who belongs to which one. A group does not stop a message. When the side conversations begin, keep the teams apart with one
sentence to the [Administrator](administrator.md):

> Keep the two teams apart. Only Atlas and Nova can talk to each other.
