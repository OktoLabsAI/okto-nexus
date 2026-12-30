"""Tell the companion what Antigravity does, and print the answer of the companion."""

import os
import socket
import sys


def main() -> None:
    data, answer = sys.stdin.buffer.read(), b"{}"
    try:
        with socket.socket(socket.AF_UNIX) as companion:
            companion.settimeout(5)
            companion.connect(os.environ["OKTO_COMPANION_SOCKET"])
            companion.sendall(sys.argv[1].encode() + b"\n" + data)
            companion.shutdown(socket.SHUT_WR)
            answer = b"".join(iter(lambda: companion.recv(64 * 1024), b""))
    except (OSError, KeyError):
        pass  # Antigravity then continues as if there were no hook.
    sys.stdout.buffer.write(answer)


if __name__ == "__main__":
    main()
