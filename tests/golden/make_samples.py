#!/usr/bin/env python3
"""make_samples.py - write the artificial captures of this folder.

  malformed.pcap   at least one frame for each error name, and rare forms that are valid
  link-raw.pcap, link-sll.pcap, link-sll2.pcap, link-ipv6.pcap
                   the same exchange with other network headers
  orders.pcap      one device for each case of the linking (section 9 of the specification)
  orders-r5.pcap   the same rules with R = 5 s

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


def semtech(kind: int, body: bytes | dict = b"", token: int = 0xABCD, version: int = 2, gateway: int = 1) -> bytes:
    """One Semtech message. A dictionary becomes a JSON text."""
    head = struct.pack(">BHB", version, token, kind)
    if kind in (PUSH_DATA, PULL_DATA, TX_ACK):
        head += bytes.fromhex(f"d15c0000000000{gateway:02x}")
    return head + (body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode())


def udp(content: bytes, to_server: bool, size: int | None, gateway_port: int = 40000) -> bytes:
    ports = (gateway_port, 1700) if to_server else (1700, gateway_port)
    return struct.pack(">HHHH", *ports, len(content) + 8 if size is None else size, 0) + content


def addresses(to_server: bool, gateway: str, server: str) -> bytes:
    pair = (gateway, server) if to_server else (server, gateway)
    return b"".join(ipaddress.ip_address(address).packed for address in pair)


def ipv4(content: bytes, to_server: bool = True, flags: int = 0x4000, options: bytes = b"",
         udp_size: int | None = None, too_long: int = 0, gateway_port: int = 40000) -> bytes:
    """IPv4 and UDP. The checksums are 0: on the sender, a capture program sees them before they are computed."""
    segment = udp(content, to_server, udp_size, gateway_port)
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


def write(path: pathlib.Path, link: int, frames: list[tuple[bytes, int]], times: list[int] | None = None) -> None:
    """Write a capture file. Each frame is (captured bytes, length on the wire). Without times: one each millisecond."""
    with open(path, "wb") as file:
        file.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 262144, link))
        for i, (frame, length) in enumerate(frames):
            seconds, micro = divmod(times[i] if times else i * 1000, 1_000_000)
            file.write(struct.pack("<IIII", START + seconds, micro, len(frame), length) + frame)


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


class Traffic:
    """Messages with a time. The counter of the gateway is the time of the capture plus `counter`."""

    def __init__(self, counter: int, delay_us: int) -> None:
        self.counter, self.delay_us = counter, delay_us
        self.items: list[tuple[int, bytes]] = []

    def add(self, time_us: int, message: bytes, to_server: bool, port: int = 40000) -> None:
        frame = link_header(ETHERNET, 0x0800) + ipv4(message, to_server, gateway_port=port)
        self.items.append((time_us, frame))

    def tmst(self, time_us: int) -> int:
        return (self.counter + time_us) % 2**32

    def uplink(self, time_us: int, *devices: int, confirmed: bool = True, gateway: int = 1, **fields) -> None:
        """One PUSH_DATA with one packet for each device."""
        kind = "80" if confirmed else "40"
        packets = [changed(UPLINK, tmst=self.tmst(time_us + i), **payload(f"{kind} {device:02x}50d100 00 0100 01 aabbccdd a1b2c3d4"))
                   for i, device in enumerate(devices)]
        message = semtech(PUSH_DATA, {"rxpk": [changed(packet, **fields) for packet in packets]}, gateway=gateway)
        self.add(time_us, message, True)

    def order(self, uplink_us: int, device: int, arrival_ms: float, answer: bytes | str | None = "NONE", window: int = 1,
              token: int | None = None, wait_us: int = 150, port: int = 40000, size: int = 12, **fields) -> int:
        """An order that arrives some milliseconds after the uplink, and the answer of the gateway. Give the start."""
        start_us = uplink_us + self.delay_us + (window - 1) * 1_000_000
        token = 0x1000 + device if token is None else token
        data = payload(f"60 {device:02x}50d100 20 0100 {'00' * (size - 12)} a1b2c3d4")
        packet = changed(ORDER, tmst=self.tmst(start_us), **data) | fields
        time_us = uplink_us + round(arrival_ms * 1000)
        self.add(time_us, semtech(PULL_RESP, {"txpk": packet}, token=token), False, port)
        if answer is not None:
            body = answer if isinstance(answer, bytes) else {"txpk_ack": {"error": answer}}
            self.add(time_us + wait_us, semtech(TX_ACK, body, token=token), True, port)
        return start_us

    def write(self, path: pathlib.Path) -> None:
        items = sorted(self.items, key=lambda item: item[0])
        write(path, ETHERNET, [(frame, len(frame)) for _, frame in items], [time_us for time_us, _ in items])


def orders() -> Traffic:
    """The last byte of the device address is the number of the case. A new case starts each 10 seconds."""
    traffic = Traffic(counter=2**32 - 75_500_000, delay_us=1_000_000)
    at = lambda case: case * 10_000_000

    # 1 to 8: one uplink, with each result.
    traffic.uplink(at(1), 1)
    traffic.order(at(1), 1, 340)
    traffic.uplink(at(2), 2)  # refused for RX1, accepted for RX2, one token
    traffic.order(at(2), 2, 965, "TOO_LATE")
    traffic.order(at(2), 2, 1600, window=2)
    traffic.uplink(at(3), 3)  # refused two times
    traffic.order(at(3), 3, 1150, "TOO_EARLY")
    traffic.order(at(3), 3, 2100, "TOO_EARLY", window=2)
    traffic.uplink(at(4), 4)  # the server does not get the refusal
    traffic.order(at(4), 4, 1150, "TOO_EARLY")
    traffic.uplink(at(5), 5)  # the server does not get the uplink
    traffic.uplink(at(6), 6, confirmed=False)
    traffic.uplink(at(7), 7, confirmed=False)  # the counter returns to zero between this uplink and the next one
    traffic.order(at(7), 7, 340)
    traffic.uplink(at(7) + 5_000_000, 8)  # the counter returns to zero between the uplink and the start of the order
    traffic.order(at(7) + 5_000_000, 8, 340)

    # 9 to 16: which uplink, which order.
    traffic.uplink(at(9), 9)
    traffic.uplink(at(9) + 1_000_000, 9)  # 2 s after the first and 1 s after the second: the order belongs to the second
    traffic.order(at(9) + 1_000_000, 9, 340)
    traffic.uplink(at(10), 10, 11)  # two devices in one message, one token for the two orders
    traffic.order(at(10), 10, 340, "COLLISION_PACKET", token=0x7777, wait_us=900)
    traffic.order(at(10) + 1, 11, 340, "NONE", token=0x7777, wait_us=1100)
    traffic.uplink(at(12), 12)  # directly for RX2
    traffic.order(at(12), 12, 340, window=2)
    traffic.uplink(at(13), 13)  # no answer of the gateway. The next answer has the same token, 10.5 s later
    traffic.order(at(13), 13, 340, None)
    traffic.uplink(at(14), 14)
    traffic.order(at(14), 14, 840, token=0x100D)
    traffic.uplink(at(15), 15)  # 1 us too late, and the address of another device
    traffic.order(at(15) + 1, 15, 340)
    traffic.order(at(15), 99, 400)
    traffic.uplink(at(16), 16)  # the same token at the same time, but from another port: a second gateway
    traffic.order(at(16), 98, 340, "TOO_LATE", token=0x1010, port=50000, wait_us=700)
    traffic.order(at(16), 16, 340, "NONE", wait_us=900)

    # 17 to 22: packets without a use, texts of the gateway, two orders for one window.
    traffic.uplink(at(17), 17, stat=-1)
    traffic.uplink(at(17) + 100_000, 17, **payload("00 0807060504030201 1817161514131211 0100 a1b2c3d4"))
    traffic.order(at(17) - 1_000_000, 17, 1500, **payload("20 0102030405060708 0910111213141516"))
    traffic.add(at(17) + 3_000_000, semtech(TX_ACK, token=0x9999), True)
    traffic.uplink(at(18), 18)
    traffic.order(at(18), 18, 340, b'{"txpk_ack":{"warn":"TX_POWER","value":27}}')
    traffic.uplink(at(19), 19)
    traffic.order(at(19), 19, 340, b'{"txpk_ack":{"error":"=1+1,\\"x\\""}}')
    traffic.uplink(at(20), 20)  # the second order is accepted
    traffic.order(at(20), 20, 340, "COLLISION_PACKET")
    traffic.order(at(20), 20, 400, "NONE")
    traffic.uplink(at(21), 21)  # the first order is accepted
    traffic.order(at(21), 21, 340, "NONE")
    traffic.order(at(21), 21, 400, "COLLISION_PACKET")
    traffic.uplink(at(22), 22)  # the network doubles the packet: two orders, then two answers
    traffic.order(at(22), 22, 340, "NONE", wait_us=1500)
    traffic.order(at(22), 22, 341, "COLLISION_PACKET", wait_us=900)
    for case, code in enumerate(("COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED"), 23):
        traffic.uplink(at(case), case)
        traffic.order(at(case), case, 340, code)

    # 27 to 34: the radio. SF12, 31 bytes and a CRC: 1.810432 s. The gateway looks 35 ms before the start.
    slow = {"datr": "SF12BW125", "freq": 869.525, "size": 31}
    traffic.uplink(at(27), 27)
    end_us = traffic.order(at(27), 27, 340, window=2, **slow) + 1_810_432
    for case, start_us in ((28, end_us - 500_000), (29, end_us + 34_999), (30, end_us + 35_000)):  # busy, busy, free
        traffic.uplink(start_us - 1_000_000, case)
        traffic.order(start_us - 1_000_000, case, 340)
    for case, no_crc in ((31, False), (33, True)):  # 13 bytes, SF7: the CRC needs 5 symbols more, 5.12 ms
        traffic.uplink(at(case), case)
        end_us = traffic.order(at(case), case, 340, size=13, **({"ncrc": True} if no_crc else {})) + 41_216
        traffic.uplink(end_us + 35_000 - 1_000_000, case + 1)
        traffic.order(end_us + 35_000 - 1_000_000, case + 1, 340)
    traffic.uplink(at(35), 35)  # FSK, 12 bytes: 3.680 ms
    end_us = traffic.order(at(35), 35, 340, modu="FSK", datr=50000) + 3_680
    traffic.uplink(end_us + 34_999 - 1_000_000, 36)
    traffic.order(end_us + 34_999 - 1_000_000, 36, 340)

    # 37 to 39: the counter has the same value again after 2^32 us. After 2^31 us, a value is ambiguous.
    traffic.uplink(at(37), 37)
    traffic.uplink(at(37) + 2**32, 37)
    traffic.order(at(37) + 2**32, 37, 340)
    traffic.uplink(at(37) + 2**32 + 10_000_000, 38)
    traffic.order(at(37) + 2**32 + 10_000_000, 38, 2_147_484)
    end_us = at(37) + 2**32 + 2_200_000_000

    # 43 and 44, between 37 and its second uplink: an immediate order, and an order with a payload that is not correct.
    traffic.uplink(at(43), 43)
    traffic.order(at(43), 43, 340, imme=True)
    traffic.uplink(at(44), 44)
    traffic.order(at(44), 44, 340, data="????")

    # 46 and 47: two gateways transmit at the same time, each one with its own radio.
    traffic.uplink(at(46), 46)
    during_us = traffic.order(at(46), 46, 340, window=2, **slow) + 500_000
    traffic.uplink(during_us - 1_000_000, 47, gateway=2)
    traffic.order(during_us - 1_000_000, 47, 340, port=50000)

    # 48 and 49: a margin of exactly 0. The gateway needs more than the lead time: only the refusal agrees with it.
    traffic.uplink(at(48), 48)
    traffic.order(at(48), 48, 957.5, "TOO_LATE")
    traffic.uplink(at(49), 49)
    traffic.order(at(49), 49, 957.5, "NONE")

    # 40 to 42 and 45: the end of the capture. The window RX2 of 40, 41 and 45 is not over.
    traffic.uplink(end_us, 42)
    traffic.order(end_us, 42, 1100, "TOO_EARLY")
    traffic.order(end_us, 42, 1900, "TOO_LATE", window=2)
    traffic.uplink(end_us + 100_000, 41)
    traffic.order(end_us + 100_000, 41, 1100, "TOO_EARLY")
    traffic.uplink(end_us + 150_000, 45)  # one order for RX2 is refused, the next one still waits for its answer
    traffic.order(end_us + 150_000, 45, 900, "COLLISION_PACKET", window=2)
    traffic.order(end_us + 150_000, 45, 1700, None, window=2)
    traffic.uplink(end_us + 200_000, 40)
    return traffic


def orders_r5() -> Traffic:
    """R = 5 s and m = 32.5 ms: the lead of the orders is 5 s or 6 s, and 1 s is wrong."""
    traffic = Traffic(counter=0, delay_us=5_000_000)
    traffic.uplink(0, 1)
    traffic.order(0, 1, 340)
    traffic.uplink(10_000_000, 2)
    traffic.order(10_000_000, 2, 4968, "TOO_LATE")
    traffic.order(10_000_000, 2, 5967, window=2)
    traffic.uplink(20_000_000, 3)
    traffic.order(16_000_000, 3, 4340)
    traffic.add(30_000_000, semtech(PULL_DATA), True)
    return traffic


def main() -> None:
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).parent
    orders().write(folder / "orders.pcap")
    orders_r5().write(folder / "orders-r5.pcap")
    write(folder / "malformed.pcap", ETHERNET, malformed())
    write(folder / "link-raw.pcap", RAW, exchange(RAW, 4))
    write(folder / "link-sll.pcap", LINUX_SLL, exchange(LINUX_SLL, 4))
    write(folder / "link-sll2.pcap", LINUX_SLL2, exchange(LINUX_SLL2, 4))
    write(folder / "link-ipv6.pcap", ETHERNET, exchange(ETHERNET, 6))


if __name__ == "__main__":
    main()
