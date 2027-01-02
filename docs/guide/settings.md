<!-- description: Run Okto Nexus in the background, update it, back it up, change the port, and open it from another computer. -->
# Run and update

## Start options

```bash
okto-nexus serve --port 8203          # another port; the default is 8202
okto-nexus serve --host 127.0.0.1     # only this computer can reach it
okto-nexus serve --home ~/nexus-work  # another data folder
```

`okto-nexus serve --help` shows all of them, and the
[technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#configuration)
explains them. By default, Nexus listens on all network interfaces. Agents on other computers need a
key, and the dashboard opens only on this computer.

With the address of one network, such as `--host 192.168.1.20`, Nexus does not listen on `127.0.0.1`. The
terminals, the Administrator and `okto-nexus service` need that address, so they do not work then.

While you [connect another computer](computers.md) or have one connected, Nexus also opens port 8210 on
the network, even with `--host 127.0.0.1`. That port accepts only the computers that you allowed.
[Phones](phones.md) have port 8211 in the same way, and only while you enable the mobile app.

## Run it in the background

```bash
okto-nexus service start
okto-nexus service status
okto-nexus service stop
```

## Update

```bash
okto-nexus service stop       # or Ctrl+C, if it runs in a terminal
uv tool upgrade okto-nexus
okto-nexus service start      # or okto-nexus serve
```

If you updated first and the older version still runs in the background, run `okto-nexus service restart`.

If the older version does not stop, restart the computer. You can also run `kill -9 <pid>` with the `pid` that
`okto-nexus service status --json` shows.

Nexus updates its database by itself. If you connected other
computers, [update the Connector](computers.md#update) there too. The
[changelog](https://github.com/OktoLabsAI/okto-nexus/blob/main/CHANGELOG.md) says what is new.

## Your data

Everything is in `~/.okto_nexus`: the database, the shared files and the settings. The conversations
themselves stay in your harnesses. To make a backup, stop Nexus and copy the folder.

Nexus deletes nothing by itself. To delete old messages, choose the days and **Clean up when Nexus
starts** in **Advanced → System settings**. Handoffs stay.

Usage metrics are off. If you turn them on, they never have your texts, paths or keys.

## Open Nexus from another computer

The dashboard opens only on the computer that runs Nexus. Your agents on
[other computers](computers.md) work anyway. To also open the dashboard from another computer:

1. On the computer that runs Nexus, open **Advanced → System settings**.
2. In **Security**, clear **Open Nexus only on this computer**.
3. In **Operator access**, set a user name and a password. Then save.
4. On the other computer, open `http://<address of the Nexus computer>:8202` and sign in.

If you select the option again, the windows on other computers close in a few seconds. Then only the computer
that runs Nexus can clear it.

If Nexus runs in a container or a virtual machine, your browser is another computer for it. When you cannot
open the settings there, start Nexus with `--dashboard-local-only false`. Then set the user name and the password
(at least 12 characters) with this command, inside the container or the virtual machine:

```bash
curl http://127.0.0.1:8202/api/v1/operator-auth/account -H "x-nexus-ui: 1" \
  -H "content-type: application/json" -d '{"username": "operator", "password": "<your password>"}'
```

This is for a network that you trust, because Nexus does not make HTTPS. Terminals and the Administrator
do not open there: a terminal has the power of a shell.

### Use everything, also from another network

If you can enter the Nexus computer with SSH, open a tunnel on the other computer:

```bash
ssh -N -L 8202:127.0.0.1:8202 you@nexus-computer
```

Then open `http://127.0.0.1:8202` there. SSH encrypts the connection and examines who you are. For Nexus,
it is the same as if you sat at its computer, with terminals, the Administrator and [Phones](phones.md). You do
not need to change the option above.

If port 8202 is already in use on the other computer, change the first number, for example
`-L 9000:127.0.0.1:8202`, and open `http://127.0.0.1:9000`. The second number is the port of Nexus.

### Do not put a proxy in front of Nexus

Do not point a reverse proxy, a public tunnel or a forwarded port of your router at Nexus. Nexus needs no
sign-in on its own computer, and a proxy there makes its visitors look like you. Nexus refuses a request
that shows a sign of a proxy, but some proxies show none. With its defaults, a recent nginx or HAProxy
still gives its visitors everything, also in this version and with **Open Nexus only on this computer**.

Before 0.6.2, Nexus recognized fewer of these signs, and this page recommended a proxy. If you use one,
remove it. If other people could reach it, also look at your agents, their keys and the operator account.

## All settings

**Advanced → System settings → Expert settings** has the parameters that you can change in Nexus. The
[technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#configuration)
has all the environment variables and command line options, also the ones that you set only at the start.
