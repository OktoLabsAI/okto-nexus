<!-- description: Use Okto Nexus from your phone, at home and away. Connect it with a QR code and remove it at any time. -->
# Phones

With the mobile app you see your agents, write to them, open their terminals and answer what waits for you.
The agents stay on your computer.

Without a server address, the app works only in your local network. To use it
[away from home](#use-it-away-from-home), you need the address of a server.

## Switch it on

1. On the computer that runs Nexus, open **Advanced → System settings**.
2. Select **Enable the mobile app**, then **Save changes**. The page **Phones** appears in the menu.

It is off at first. While it is off, Nexus opens no port and no connection for phones.

## Connect a phone

1. The phone must be in the same network as the computer, for example in the same Wi-Fi.
2. In Nexus, open **Phones** and select **Connect a phone**. It shows a QR code that works once, for 10 minutes.
3. In the Okto Nexus app, select **Scan the code** and point the camera at the QR code.
4. Both screens show six characters. If they are the same, select **Allow** in Nexus. If not, select **Refuse**.

You can connect up to 20 phones. **Phones** shows when each one was connected, and renames or removes it.

## Use it away from home

A server connects the phone and your computer:

1. In **System settings**, enter the **Server address** that you received, for example `relay1.example.com`.
2. **Phones** shows if Nexus is connected. If the server does not know this computer yet, select **Copy number** there and send
   the number to the person who runs the server. When the server knows it, select **Try again**.
3. Open the app once at home. The phone then learns the server. A new QR code has it already.

The server passes on encrypted data and cannot read it. It sees when your phone and your computer are connected, their
network addresses and how much they send. Your computer opens no port to the internet.

## What a phone may do

A phone that you allowed is like you at the computer: it can use terminals and the Administrator, and also delete
agents. So allow only your own phones, with a screen lock. A phone cannot change the two settings of the mobile app.

## A lost phone

Open **Phones** and remove it. Its access ends at once. The app deletes its data when the phone reaches this Nexus
again within seven days, at home or over the server.

If you switch the mobile app off, all phones lose the connection. They stay in the list and work again when you switch it on.

## When it does not connect

- At home, phone and computer must be in the same network. A guest network often separates them.
- A firewall on the computer must allow port 8211. If another program uses that port, **Phones** says so. Close that program,
  or start Nexus with `--mobile-port` and another number, and connect the phone again.
- Away from home, look at **Phones**. It says if the server answers. **Try again** starts at once.
- You can connect and remove phones only on the computer that runs Nexus.
- If the app says that this is another computer, the certificate of Nexus is new, for example after you deleted its folder.
  Connect the phone again.
