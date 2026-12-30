#!/usr/bin/env python3
"""replay.py - send the datagrams of a capture again, on the interface "lo".

Usage: replay.py FILE.pcap [TIMES]      (default: one time)
The server keeps the port 1700, and the gateway gets the port 40000. The
datagrams go out in the same order, without a pause. live.sh uses it.
"""

import socket
import sys

import reader


def main() -> None:
    with open(sys.argv[1], "rb") as file:
        data = file.read()
    server, gateway = (socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2))
    server.bind(("127.0.0.1", 1700))
    gateway.bind(("127.0.0.1", 40000))
    times = int(sys.argv[2]) if len(sys.argv) > 2 else 1
    for link, _, frame, length in [*reader.frames(data)] * times:
        packet = reader.ip_packet(link, frame)
        if reader.filter_accepts(packet):
            addresses, content = reader.datagram(packet, len(frame) < length)
            if addresses.split(" > ")[0].endswith(":1700"):
                server.sendto(content, ("127.0.0.1", 40000))
            else:
                gateway.sendto(content, ("127.0.0.1", 1700))


if __name__ == "__main__":
    main()
