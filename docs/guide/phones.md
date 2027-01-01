<!-- description: Use Okto Nexus from your phone, at home and away. Connect it with a QR code and remove it at any time. -->
# Phones

With the mobile app you see your agents, write to them, open their terminals and answer what waits for you.
The agents stay on your computer.

Without the sign-in, the app works only in your local network. To use it
[away from home](#use-it-away-from-home) too, you need an invitation.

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

A server connects the phone and your computer. This part is still in beta: only invited e-mail addresses can use it, and we
let more people in step by step. To take part, ask for access at oktolabsai@gmail.com. If **Phones** shows no **Sign in**,
this Nexus knows no sign-in service.

1. On the computer that runs Nexus, open **Phones** and select **Sign in**. Use the Google account or the e-mail address and
   password of your invitation.
2. Open the app once at home. The phone then learns the server. A new QR code has it already.

The sign-in counts for this computer and all its phones. Nobody signs in on a phone. **Phones** shows if the app works away
from home, or why not.

Nexus saves no password and no token of your account. Before you select **Sign in**, it contacts neither the sign-in service
nor the server. The server passes on encrypted data and cannot read it. It sees when your phone and your computer are
connected, their network addresses and how much they send. Your computer opens no port to the internet.

**Sign out** on the same page ends the use away from home at once, for all phones of this computer. At home, they stay connected.

Is Nexus on a computer without a screen? [Open it through an SSH tunnel](settings.md#use-everything-also-from-another-network),
and sign in there. To use a server of your own, see `OKTO_NEXUS_MOBILE_SERVER_ADDRESS` in the
[technical reference](https://github.com/OktoLabsAI/okto-nexus/blob/main/docs/reference.md#serve-only-and-transport-specific-settings).

## What a phone may do

A phone that you allowed is like you at the computer: it can use terminals and the Administrator, and also delete
agents. It also shows the files that agents uploaded, such as drawings and documents. So allow only your own phones, with a screen
lock. A phone cannot switch the mobile app on or off, and it cannot sign in or out.

## A lost phone

Open **Phones** and remove it. Its access ends at once. The app deletes its data when the phone reaches this Nexus
again within seven days, at home or over the server.

If you switch the mobile app off, all phones lose the connection. They stay in the list and work again when you switch it on.

## When it does not connect

- At home, phone and computer must be in the same network. A guest network often separates them.
- A firewall on the computer must allow port 8211. If another program uses that port, **Phones** says so. Close that program,
  or start Nexus with `--mobile-port` and another number, and connect the phone again.
- Away from home, the app needs the [sign-in](#use-it-away-from-home). Look at **Phones**: it says if the server answers.
  **Try again** starts at once.
- **Phones** says that another computer has a copy of this Nexus: you copied its data folder. Select **Use this computer too**
  and sign in, and then open the app once at home. If you do not know that computer, sign out and sign in again.
- You can connect and remove phones, sign in and sign out only on the computer that runs Nexus.
- If the app says that this is another computer, the certificate of Nexus is new, for example after you deleted its folder.
  Connect the phone again.
