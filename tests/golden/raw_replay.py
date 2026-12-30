#!/usr/bin/env python3
"""raw_replay.py - send the frames of captures again, byte for byte, with a RAW socket.

Usage: raw_replay.py INTERFACE FILE.pcap [FILE.pcap ...]
With an ordinary UDP socket, the kernel writes the headers: a fragment, a wrong length or the address of another
computer are not possible. A RAW socket (AF_PACKET) gives the complete frame to the interface. A capture without
Ethernet headers gets them here. A frame that is cut in its file is not sent. live.sh uses this program in a private
network namespace, so no frame leaves the computer.
"""

import socket
import struct
import sys

import reader

ETHERNET, RAW, COOKED, COOKED_2 = 1, 101, 113, 276  # link types of a capture file
ADDRESSES = bytes.fromhex("020000000002 020000000001")  # destination, source: locally administered


def ethernet(link: int, frame: bytes) -> bytes:
    """The same packet as an Ethernet frame."""
    if link == ETHERNET:
        return frame
    if link == COOKED:
        return ADDRESSES + frame[14:16] + frame[16:]  # its header has 16 bytes, with the protocol at the end
    if link == COOKED_2:
        return ADDRESSES + frame[:2] + frame[20:]  # 20 bytes, with the protocol at the start
    if link == RAW:
        return ADDRESSES + struct.pack(">H", 0x86DD if frame[0] >> 4 == 6 else 0x0800) + frame
    raise ValueError(f"link type {link}")


def main() -> None:
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW) as sender:
        sender.bind((sys.argv[1], 0))
        for path in sys.argv[2:]:
            with open(path, "rb") as file:
                frames = list(reader.frames(file.read()))
            for link, _, frame, length in frames:
                if len(frame) == length:
                    sender.send(ethernet(link, frame))


if __name__ == "__main__":
    main()
