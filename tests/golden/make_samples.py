#!/usr/bin/env python3
"""make_samples.py - write the artificial captures of this folder.

  malformed.pcap   at least one frame for each error name, and rare forms that are valid
  link-raw.pcap, link-sll.pcap, link-sll2.pcap, link-ipv6.pcap
                   the same exchange with other network headers

The result is always the same: no random value, no clock.
Usage: make_samples.py [FOLDER]      (default: the folder of this file)
"""

import base64
import ipaddress
import json
import pathlib
import struct
import sys

ETHERNET, RAW, LINUX_SLL, LINUX_SLL2 = 1, 101, 113, 276
PUSH_DATA, PUSH_ACK, PULL_DATA, PULL_RESP, PULL_ACK, TX_ACK = range(6)
START = 1_798_117_200  # 24 December 2026, 13:00:00 UTC
MAC = bytes.fromhex("020000000001")


def payload(text: str) -> dict:
    """The two JSON fields of a payload. The text is hexadecimal."""
    data = bytes.fromhex(text)
    return {"size": len(data), "data": base64.b64encode(data).decode()}


# LoRaWAN: type (1 byte), address (4), control (1), counter (2), options, port, encrypted data, integrity code (4).
UPLINK = {"tmst": 4294967295, "freq": 868.1, "stat": 1, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5",
          **payload("80 0050d100 00 0000 01 0102030405060708 a1b2c3d4")}
ORDER = {"imme": False, "tmst": 999999, "freq": 868.1, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5",
         **payload("60 0050d100 20 0000 a1b2c3d4")}


def changed(packet: dict, **fields) -> dict:
    """A copy with other values. The value None removes the field."""
    return {name: value for name, value in (packet | fields).items() if value is not None}


def semtech(kind: int, body: bytes | dict = b"", token: int = 0xABCD, version: int = 2) -> bytes:
    """One Semtech message. A dictionary becomes a JSON text."""
    head = struct.pack(">BHB", version, token, kind)
    if kind in (PUSH_DATA, PULL_DATA, TX_ACK):
        head += bytes.fromhex("d15c000000000001")
    return head + (body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode())


def udp(content: bytes, to_server: bool, size: int | None) -> bytes:
    ports = (40000, 1700) if to_server else (1700, 40000)
    return struct.pack(">HHHH", *ports, len(content) + 8 if size is None else size, 0) + content


def addresses(to_server: bool, gateway: str, server: str) -> bytes:
    pair = (gateway, server) if to_server else (server, gateway)
    return b"".join(ipaddress.ip_address(address).packed for address in pair)


def ipv4(content: bytes, to_server: bool = True, flags: int = 0x4000, options: bytes = b"",
         udp_size: int | None = None, too_long: int = 0) -> bytes:
    """IPv4 and UDP. The checksums are 0: on the sender, a capture program sees them before they are computed."""
    segment = udp(content, to_server, udp_size)
    total = 20 + len(options) + len(segment) + too_long
    head = struct.pack(">BBHHHBBH", 0x45 + len(options) // 4, 0, total, 0, flags, 64, 17, 0)
    return head + addresses(to_server, "10.10.1.2", "10.10.2.2") + options + segment


def ipv6(content: bytes, to_server: bool) -> bytes:
    segment = udp(content, to_server, None)
    head = struct.pack(">IHBB", 6 << 28, len(segment), 17, 64)
    return head + addresses(to_server, "2001:db8::2", "2001:db8::1") + segment


def link_header(link: int, protocol: int) -> bytes:
    if link == ETHERNET:
        return MAC + MAC + struct.pack(">H", protocol)
    if link == LINUX_SLL:
        return struct.pack(">HHH8sH", 0, 1, len(MAC), MAC, protocol)
    if link == LINUX_SLL2:
        return struct.pack(">HHIHBB8s", protocol, 0, 2, 1, 0, len(MAC), MAC)
    return b""


def write(path: pathlib.Path, link: int, frames: list[tuple[bytes, int]]) -> None:
    """Write a capture file. Each frame is (captured bytes, length on the wire), one each millisecond."""
    with open(path, "wb") as file:
        file.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, link))
        for i, (frame, length) in enumerate(frames):
            file.write(struct.pack("<IIII", START, i * 1000, len(frame), length) + frame)


def malformed() -> list[tuple[bytes, int]]:
    frames = []

    def add(packet: bytes, cut: int = 0, padding: int = 0) -> None:
        frame = link_header(ETHERNET, 0x0800) + packet + bytes(padding)
        frames.append((frame[:len(frame) - cut], len(frame)))

    push = semtech(PUSH_DATA, {"rxpk": [UPLINK]})
    # Network headers: TRUNCATED, FRAGMENT, BAD_HEADER (3 times).
    add(ipv4(push), cut=100)
    add(ipv4(push, flags=0x2000))
    add(ipv4(push, flags=0x0001))  # a later fragment has no port: the filter refuses it, so it gives no line
    add(ipv4(push, too_long=1))
    add(ipv4(push, udp_size=len(push) + 9))
    add(ipv4(push, udp_size=7))
    # Header of the message: SHORT (2 times), BAD_VERSION, BAD_TYPE.
    add(ipv4(b"\x02\xab\xcd"))
    add(ipv4(semtech(PULL_DATA)[:11]))
    add(ipv4(semtech(PULL_DATA, version=1)))
    add(ipv4(semtech(6)))
    # JSON text: BAD_JSON (4 times). The last one hides an error code behind a zero byte.
    add(ipv4(push[:-1]))
    add(ipv4(push + b"x"))
    add(ipv4(semtech(PUSH_DATA)))
    add(ipv4(semtech(TX_ACK, rb'{"txpk_ack":{"error":"\u0000TOO_LATE"}}')))
    # Fields: MISSING_FIELD, WRONG_FIELD_TYPE, BAD_VALUE (3 times), TOO_MANY_PACKETS.
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [UPLINK, changed(UPLINK, tmst=None)]})))
    add(ipv4(semtech(PULL_RESP, {"txpk": changed(ORDER, tmst="999999")}), to_server=False))
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [changed(UPLINK, tmst=4294967296)]})))
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [changed(UPLINK, datr="SF13BW125")]})))
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [changed(UPLINK, freq=0)]})))
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [UPLINK] * 256})))
    # A valid message with four bad packets: BAD_BASE64, BAD_SIZE, LORAWAN_SHORT, LORAWAN_BAD_OPTIONS.
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [changed(UPLINK, data="-" + UPLINK["data"][1:]),
                                          changed(UPLINK, size=20),
                                          changed(UPLINK, **payload("80 0050d1")),
                                          changed(UPLINK, **payload("80 0050d100 0f 0000 a1b2c3d4"))]})))
    # Rare forms that are valid: only a status; a join request and an FSK packet in one message; two kinds of orders.
    add(ipv4(semtech(PUSH_DATA, {"stat": {"rxnb": 0}})))
    join = payload("00 0807060504030201 1817161514131211 0100 a1b2c3d4")
    fsk = payload("40 0050d100 02 0100 0306 01 a1b2c3d4")
    add(ipv4(semtech(PUSH_DATA, {"rxpk": [
        changed(UPLINK, tmst=2147483648, stat=-1, codr="OFF", **join),
        changed(UPLINK, tmst=0, stat=0, modu="FSK", datr=50000, codr=None, **fsk)]})))
    add(ipv4(semtech(PULL_RESP, {"txpk": changed(ORDER, imme=True, tmst=None, freq=869.525, datr="SF9BW125")}), to_server=False))
    add(ipv4(semtech(PULL_RESP, {"txpk": changed(ORDER, imme=None, tmst=None, tmms=1234567890123)}), to_server=False))
    # Ethernet fills a short frame to 60 bytes. An IPv4 header can have options.
    add(ipv4(semtech(PUSH_ACK), to_server=False), padding=14)
    add(ipv4(semtech(PULL_DATA), options=bytes.fromhex("01010100")))
    # Answers of the gateway: three forms of "accepted", a refusal, a warning, an unknown code.
    add(ipv4(semtech(TX_ACK)), padding=6)
    add(ipv4(semtech(TX_ACK, b"\0")))
    add(ipv4(semtech(TX_ACK, {"txpk_ack": {"error": "NONE"}})))
    add(ipv4(semtech(TX_ACK, {"txpk_ack": {"error": "COLLISION_PACKET"}})))
    add(ipv4(semtech(TX_ACK, {"txpk_ack": {"warn": "TX_POWER", "value": 27}})))
    add(ipv4(semtech(TX_ACK, {"txpk_ack": {"error": 'NEW "CODE"\n\x1b[31m of a future gateway'}})))
    return frames


def exchange(link: int, version: int) -> list[tuple[bytes, int]]:
    """An uplink, its order and the answer of the gateway. The counter "tmst" wraps between the first two."""
    messages = [(semtech(PUSH_DATA, {"rxpk": [UPLINK]}), True), (semtech(PUSH_ACK), False),
                (semtech(PULL_RESP, {"txpk": ORDER}, token=0x1234), False), (semtech(TX_ACK, token=0x1234), True)]
    frames = []
    for content, to_server in messages:
        packet = ipv4(content, to_server) if version == 4 else ipv6(content, to_server)
        frame = link_header(link, 0x0800 if version == 4 else 0x86DD) + packet
        frames.append((frame, len(frame)))
    return frames


def main() -> None:
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).parent
    write(folder / "malformed.pcap", ETHERNET, malformed())
    write(folder / "link-raw.pcap", RAW, exchange(RAW, 4))
    write(folder / "link-sll.pcap", LINUX_SLL, exchange(LINUX_SLL, 4))
    write(folder / "link-sll2.pcap", LINUX_SLL2, exchange(LINUX_SLL2, 4))
    write(folder / "link-ipv6.pcap", ETHERNET, exchange(ETHERNET, 6))


if __name__ == "__main__":
    main()
