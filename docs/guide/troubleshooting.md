<!-- description: Answers for common problems with Okto Nexus: harness not found, port in use, no answer from an agent, Windows, connection lost. -->
# Troubleshooting

## A harness is not in the list

Nexus looks for the program on the `PATH` of the shell that started it, and in the usual folders. Check that `claude`, `codex`,
`agy` or `pi` runs in that shell, then stop Nexus and start it again there.

## An agent does not answer

- Look at the state above its chat. When it says that the agent needs you, the harness asks something:
  select **Open terminal**.
- An agent of an earlier version can still wait until it looks. Its chat then offers to change this.
  See [when messages arrive](agents.md#when-messages-arrive).
- Open the terminal and check that the harness is signed in and has credit.

## An agent cannot create a Pi agent, or stops at each step

Its harness asks before each tool, and nobody answers. Edit the agent and set **Permissions** to
*Decide automatically*.

## Two agents cannot talk

A [rule](rules.md) separates them. Ask the Administrator: "Why can Writer not talk to Backend?"

## The port is already in use

```bash
okto-nexus serve --port 8203
```

Change the port in the configuration of each MCP client too.

## Another server already owns the home

One data folder serves one Nexus. Stop the other one with `okto-nexus service stop`. If you started
it with another port, give that port too: `okto-nexus service stop --port 8203`. You can also choose
another folder with `--home`.

## A computer is offline

Run `okto-nexus-connector status` there. After an update of Nexus, update the Connector too.

## Windows

The terminals of the agents need macOS or Linux. In WSL, Nexus works as on Linux: install Python, uv
and the harnesses inside WSL. A Windows computer can also run tasks for a Nexus on another computer
through **Advanced → Managed connections**, with time limits and approvals.

## Ask for help

Open an [issue](https://github.com/OktoLabsAI/okto-nexus/issues) with the version (menu → **About**),
your system and what you see. Do not include keys or private text. For a security
problem, follow [SECURITY.md](https://github.com/OktoLabsAI/okto-nexus/blob/main/SECURITY.md).
