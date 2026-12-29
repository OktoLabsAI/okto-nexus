"""Wait for one message from Nexus and give it to the harness that started this.

The harness runs this file by itself, so it uses only the standard library. Exit
code 2 means that there is a message: Claude Code then wakes with that text, and
the Pi extension adds it to the conversation.
"""

import fcntl
import os
import sys


def main() -> int:
    inbox = os.environ["OKTO_CONSOLE_INBOX"]
    lock = open(inbox + ".lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0  # Another one waits already.
    with open(inbox, "rb") as pipe:  # Blocks until Nexus writes a message.
        text = pipe.read()
    if text:
        sys.stderr.buffer.write(text)
        sys.stderr.flush()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
