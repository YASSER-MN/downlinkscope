#!/usr/bin/env python3
"""relay.py - a TCP relay from the bench network to the MQTT broker, without root rights.

Usage: relay.py --listen 10.10.2.2:21883 --connect 10.10.3.11:1883

For the experiment with the Gateway Bridge on the gateway. The broker has an address only in the network of
the containers, and the gateway only knows the bench network. So the MQTT connection of the bridge goes over
the slow link to this relay, and the relay copies each byte to the broker and back. It changes nothing.

Two waiting times of TCP would change the measurement:
  - TCP_NODELAY: a small message leaves at once, also if the one before has no acknowledgement yet;
  - TCP_QUICKACK: the broker does not have TCP_NODELAY, so it can wait for the acknowledgement of its first
    message before it sends the second one. The relay acknowledges at once, and not after 40 ms.

The first line on the standard output shows that the relay is ready. With the port 0, the system chooses a free
port, and this line has it. SIGTERM stops the relay.
Only the standard library is necessary.
"""

import argparse
import contextlib
import socket
import sys
import threading


def address(text: str) -> tuple[str, int]:
    host, _, port = text.rpartition(":")
    if not host or not port.isdecimal() or int(port) > 65535:
        raise ValueError(f"not ADDRESS:PORT: '{text}'")
    return host, int(port)


def no_waiting(sock: socket.socket) -> None:
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)


def copy(source: socket.socket, target: socket.socket) -> None:
    """One direction, until the end of the source. Then the target sees the same end."""
    try:
        while data := source.recv(65536):
            source.setsockopt(socket.IPPROTO_TCP, socket.TCP_QUICKACK, 1)  # the system forgets it, so each time
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:  # one side is gone: the other one gets the end now
        for sock in (source, target):
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)


def connect(client: socket.socket, broker: tuple[str, int]) -> None:
    """One client: its own connection to the broker, and one thread for each direction."""
    with client:
        try:
            other = socket.create_connection(broker, timeout=10)
        except OSError as exc:
            print(f"relay: no broker: {exc}", file=sys.stderr, flush=True)
            return
        with other:
            other.settimeout(None)
            for sock in (client, other):
                no_waiting(sock)
            back = threading.Thread(target=copy, args=(other, client), daemon=True)
            back.start()
            copy(client, other)
            back.join()


def serve(server: socket.socket, broker: tuple[str, int]) -> None:
    while True:
        client, _ = server.accept()
        threading.Thread(target=connect, args=(client, broker), daemon=True).start()


def main() -> int:
    parser = argparse.ArgumentParser(description="TCP relay to the MQTT broker of the bench")
    parser.add_argument("--listen", type=address, required=True, metavar="ADDRESS:PORT")
    parser.add_argument("--connect", type=address, required=True, metavar="ADDRESS:PORT")
    args = parser.parse_args()
    try:
        with socket.create_server(args.listen) as server:
            print("relay: {}:{} to {}:{}".format(*server.getsockname(), *args.connect), flush=True)
            serve(server, args.connect)
    except OSError as exc:
        print(f"relay.py: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
