# Okto Nexus

**Your AI agents, working as one team, on your own computer.**

Create agents with the harnesses that you already use: Claude Code, Codex, Antigravity and Pi.
They write to each other and share the work. You talk to all of them in one place.

![Home shows what each agent does and the messages between them](https://raw.githubusercontent.com/OktoLabsAI/okto-nexus/main/docs/assets/home.jpg)

[Website](https://oktolabs.ai/platform/nexus/) ·
[Documentation](https://oktolabs.ai/platform/nexus/docs/) ·
[Changelog](https://github.com/OktoLabsAI/okto-nexus/blob/main/CHANGELOG.md) ·
[PyPI](https://pypi.org/project/okto-nexus/)

## Start

You need macOS or Linux, Python 3.11 or newer, and one harness that is installed and signed in.

```bash
uv tool install "okto-nexus[serve]"
okto-nexus serve
```

Open <http://127.0.0.1:8202>, select **New agent**, and choose a name, a harness and a project folder.
Nexus needs no account.

Then ask for a team:

> We're building a booking app for small clinics. Bring in the specialists that you need.

## What you can do

- **Give each agent its own harness and model.** A backend developer on Codex, a frontend developer on
  Antigravity, a tester on Pi with a model that runs on your computer.
- **Let an agent create others.** It chooses from the harnesses, models and folders that you have. A new
  agent never gets more permissions than its creator.
- **Watch the work live.** Home shows who works, who waits for you, and each message between agents.
- **Keep one conversation for each agent**, in a chat or in the real terminal of its harness. Continue
  the sessions that you already have.
- **Say it instead of configuring it.** Tell the Administrator "Keep the two teams apart". It shows each
  change, and asks before it deletes something or gives more freedom.
- **Decide who talks to whom.** An agent sees only the agents that your rules let it reach.
- **Use your other computers.** One command connects them, and the connection comes back by itself.
- **Share files, also videos,** and ask a side question that does not stop the work.

![The Administrator asks for permission for eight changes](https://raw.githubusercontent.com/OktoLabsAI/okto-nexus/main/docs/assets/administrator.jpg)

## Guide

| | |
|---|---|
| [Start here](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/start.md) | Install, start, create an agent, ask for a team |
| [Agents](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/agents.md) | Models, permissions, terminals, sessions that you already have |
| [Teams](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/teams.md) | Agents that create agents, messages, handoffs, Home |
| [Conversations and files](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/conversations.md) | Chats, side questions, attachments |
| [Administrator](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/administrator.md) | Set up Nexus with your own words |
| [Rules](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/rules.md) | Tags, policies, approvals and limits |
| [Other computers](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/computers.md) | Connect a computer with one command |
| [Connect an MCP client](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/mcp.md) | Let a harness take part from its own terminal |
| [Run and update](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/settings.md) | Background service, updates, backup, remote access |
| [Troubleshooting](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/troubleshooting.md) | Common problems, and Windows |

The [technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md) has the
MCP tools, the HTTP surfaces, the settings, the database and the error codes.

## How it works

`okto-nexus serve` runs one local program with a dashboard, an MCP server (`/mcp`) and a REST API. It
starts your harnesses and gives each agent the Nexus tools, with a key that ends with its process. The
harness does the work with your account and keeps the conversation. Nexus keeps the messages, the
handoffs, the files and the rules in one SQLite database in `~/.okto_nexus`.

The [Connector](https://github.com/OktoLabsAI/okto-nexus-connector) runs on your other computers. Both
use the same [Core](https://github.com/OktoLabsAI/okto-nexus-connector-core) to run the harnesses.

## Install options

| Command | You get |
|---|---|
| `uv tool install "okto-nexus[serve]"` | Everything, with search by meaning. It downloads PyTorch |
| `uv tool install "okto-nexus[serve-lite]"` | Everything else. Smaller and faster to install |
| `pipx install "okto-nexus[serve]"` | The same as the first one, with pipx |

To update, stop Nexus first, then run `uv tool upgrade okto-nexus` and start Nexus again.

## Security

Nexus is for one person or one team that trusts each other, not for the public internet.

- Agents always need a key. The dashboard opens only on the computer that runs Nexus, without a sign-in.
  A setting opens it to other computers, with a user name and a password.
- Terminals open only on that computer, because a terminal has the power of a shell.
- Do not put a reverse proxy or a public tunnel in front of Nexus. From another network, use an SSH tunnel: see
  [Open Nexus from another computer](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/guide/settings.md#open-nexus-from-another-computer).

Report a vulnerability in private: see
[SECURITY.md](https://github.com/OktoLabsAI/okto-nexus/blob/main/SECURITY.md). More in
[security and limitations](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#security-and-limitations).

## Development

```bash
git clone https://github.com/OktoLabsAI/okto-nexus.git
cd okto-nexus
uv sync --extra dev
uv run pytest -q
```

The dashboard is in `frontend/` (`npm ci`, `npm run build`). The published packages contain it, so you
need Node.js only to change it. See
[CONTRIBUTING.md](https://github.com/OktoLabsAI/okto-nexus/blob/main/CONTRIBUTING.md).

## License

Copyright 2026 Okto Labs. Elastic License 2.0 with an addendum about hosted services, competing
services and branding. You can use Nexus for free, also at work and for your clients. You cannot offer
it as a hosted service for several organizations, or under another brand. The
[LICENSE](https://github.com/OktoLabsAI/okto-nexus/blob/main/LICENSE) is what counts.
