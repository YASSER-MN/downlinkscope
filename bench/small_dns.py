#!/usr/bin/env python3
"""small_dns.py - a DNS server that knows a few names, for 'run.sh diagnose' and the tests of diagnose.py.

Usage: small_dns.py ADDRESS:PORT NAME=ADDRESS...
  small_dns.py 10.10.1.2:5353 chirpstack.bench=10.10.2.2

It answers only questions for the type A. All the other names do not exist. The first line on the standard output shows that
it is ready. With the port 0, the system chooses a free port, and this line has it. Ctrl-C stops it.
Only the standard library is necessary.
"""

import socket
import struct
import sys

TYPE_A, TYPE_CNAME, CLASS_IN = 1, 5, 1
POINTER_TO_QUESTION = b"\xc0\x0c"  # the name of the question starts after the 12 bytes of the header


def encoded(name: str) -> bytes:
    return b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\0"


def record(kind: int, content: bytes, owner: bytes = POINTER_TO_QUESTION) -> bytes:
    return owner + struct.pack(">HHIH", kind, CLASS_IN, 60, len(content)) + content


def answer(query: bytes, records: list[bytes], rcode: int = 0) -> bytes:
    """The question again, then the records. 0x8180: an answer, with recursion."""
    return query[:2] + struct.pack(">HHHHH", 0x8180 | rcode, 1, len(records), 0, 0) + query[12:] + b"".join(records)


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    host, _, port = sys.argv[1].rpartition(":")
    names = {encoded(name): socket.inet_aton(address) for name, _, address in (text.partition("=") for text in sys.argv[2:])}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((host, int(port)))
        print("small_dns: {}:{}, {} names".format(*sock.getsockname(), len(names)), flush=True)
        while True:
            query, client = sock.recvfrom(512)
            found = names.get(query[12:-4])
            sock.sendto(answer(query, [record(TYPE_A, found)]) if found else answer(query, [], 3), client)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(0)
