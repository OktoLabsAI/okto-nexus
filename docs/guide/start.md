<!-- description: Install Okto Nexus, start it, and create your first AI agent with Claude Code, Codex, Antigravity or Pi. -->
# Start here

Okto Nexus lets your AI agents work as one team, on your own computer. You create agents
with the harnesses that you already use. They write to each other and share the work, and
you talk to all of them in one place.

A **harness** is the program that runs a coding agent, such as Claude Code or Codex.

## What you need

- macOS or Linux. On Windows, use [WSL](troubleshooting.md#windows).
- Python 3.11 or newer, and [uv](https://docs.astral.sh/uv/getting-started/installation/) (or pipx).
- One harness that is installed and signed in: Claude Code, Codex, Antigravity (`agy`) or Pi.

Nexus needs no account. Each harness uses the account that you already have.

## 1. Install

```bash
uv tool install "okto-nexus[serve]"
```

## 2. Start

```bash
okto-nexus serve
```

Open <http://127.0.0.1:8202>. Keep the terminal open while you use Nexus. To run it in the
background, see [Run and update](settings.md#run-it-in-the-background).

## 3. Create an agent

1. Select **Agents → New agent**.
2. Give it a name.
3. Choose its harness. The ones that Nexus does not find on this computer say **Not installed**.
4. Choose the project folder.
5. Select **Create and open**.

The harness opens in the browser, in its own terminal. If you prefer a chat, open
**Conversations** and write to the agent there. It is the same conversation.

## 4. Ask for a team

Edit the agent, select **Create other agents**, and tell it what you want:

> We're building a booking app for small clinics. Bring in the specialists that you need.

It creates the other agents, each one with its own harness and model, and gives them their
first tasks. **Home** shows them at work. More in [Teams](teams.md).

## Next

- [Agents](agents.md): models, permissions, sessions that you already have.
- [Administrator](administrator.md): say what you want, and it sets up Nexus.
- [Rules](rules.md): decide who talks to whom.
- [Other computers](computers.md): use the harnesses of another machine.
