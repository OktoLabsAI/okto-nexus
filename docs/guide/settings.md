<!-- description: Run Okto Nexus in the background, update it, back it up, change the port, and open it from another computer. -->
# Run and update

## Start options

```bash
okto-nexus serve --port 8203          # another port; the default is 8202
okto-nexus serve --host 127.0.0.1     # only this computer can reach it
okto-nexus serve --home ~/nexus-work  # another data folder
```

`okto-nexus serve --help` shows the main ones, and the
[technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#configuration)
has all of them. By default, Nexus listens on all network interfaces, and other computers need a
sign-in or a key.

While you [connect another computer](computers.md) or have one connected, Nexus also opens port 8210 on
the network, even with `--host 127.0.0.1`. That port accepts only the computers that you allowed.

## Run it in the background

```bash
okto-nexus service start
okto-nexus service status
okto-nexus service stop
```

## Update

```bash
uv tool upgrade okto-nexus
```

Then stop Nexus and start it again. It updates its database by itself. If you connected other
computers, [update the Connector](computers.md#update) there too. The
[changelog](https://github.com/OktoLabsAI/okto-nexus/blob/main/CHANGELOG.md) says what is new.

## Your data

Everything is in `~/.okto_nexus`: the database, the shared files and the settings. The conversations
themselves stay in your harnesses. To make a backup, stop Nexus and copy the folder.

Nexus deletes nothing by itself. To delete old messages, choose the days and **Clean up when Nexus
starts** in **Advanced → System settings**. Handoffs stay.

Usage metrics are off. If you turn them on, they never have your texts, paths or keys.

## Open Nexus from another computer

1. On the computer that runs Nexus, open **Advanced → System settings** and set a user name and a
   password for the operator.
2. On the other computer, open `http://<address of the Nexus computer>:8202` and sign in.

Terminals and the Administrator open only on the Nexus computer. To allow another one, set
`OKTO_NEXUS_CONSOLE_REMOTE_ENABLED=true` and use HTTPS. A terminal has the power of a shell.

Nexus does not make HTTPS by itself. Put a reverse proxy with TLS in front of it, and do not expose it
to the internet.

## All settings

**Advanced → System settings → Expert settings** has the parameters that you can change in Nexus. The
[technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#configuration)
has all the environment variables and command line options, also the ones that you set only at the start.
