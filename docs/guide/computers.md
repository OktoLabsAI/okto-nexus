<!-- description: Run AI agents on another computer with one command. The connection is encrypted and comes back by itself. -->
# Other computers

An agent can work on another computer that you use, for example a workstation with a local model. You
see its terminal, folders, sessions and models in the same pages.

The other computer needs macOS or Linux, and its harnesses must be installed and signed in there.
Nexus copies no account.

## Connect a computer

1. In Nexus, select **Agents → Connect a computer**. It shows a command with its address.
2. On the other computer, install the Connector and run that command:

   ```bash
   uv tool install okto-nexus-connector
   okto-nexus-connector connect 192.168.0.146:8210 --name studio
   ```

3. Both screens show the same code. Answer `y` in the terminal and select **Allow** in Nexus.
4. When you create or edit an agent, choose the computer.

Without `--name`, Nexus chooses a name.

## The connection comes back by itself

The Connector runs in the background, and at login if you accept that. After a network failure it
tries again at once, then every 2 to 30 seconds, and it never stops. The terminals and the answers
continue there while the connection is away, also when Nexus restarts. Each message runs once.

A restart of the other computer closes its terminals. The conversations stay in the harnesses.

An agent that [takes its history to another harness](agents.md#give-an-agent-another-harness) can need a copy of the chat there.
Nexus empties it when the terminal ends. If the computer is away then, the copy goes at the next start of the
agent there, or when the Connector starts after 30 days.

## Security

- The connection is encrypted (TLS 1.3). The code covers the certificate of Nexus, so the Connector
  trusts only this Nexus. Each computer has its own credential.
- The port 8210 is open only while a computer is connected or expected. It gives no access to the
  dashboard. The other computer opens no port.
- Somebody who controls this Nexus can run programs on a connected computer, with your account there.
  Connect only computers and a Nexus that you trust.
- **Agents → Other computers** renames or removes a computer. A removed one loses its access at once.

## Update

Update Nexus and the Connector together, on every computer. Stop the Connector first, because a new
version cannot stop the process of an old one:

```bash
okto-nexus-connector daemon stop
uv tool upgrade okto-nexus-connector
okto-nexus-connector daemon start
```

On a Mac where the Connector starts at login, run `okto-nexus-connector service uninstall` before these
commands, and `okto-nexus-connector service install` in place of `daemon start`.

The stop closes the terminals on that computer.

## When it does not connect

On the other computer, `okto-nexus-connector status` shows the state and the cause.
`okto-nexus-connector reconnect` tries now. More in the
[Connector guide](https://github.com/OktoLabsAI/okto-nexus-connector/blob/main/docs/cli.md).
