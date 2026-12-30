#!/usr/bin/env python3
"""make_samples.py - write the artificial captures of this folder.

  malformed.pcap   at least one frame for each error name, and rare forms that are valid
  link-raw.pcap, link-sll.pcap, link-sll2.pcap, link-ipv6.pcap
                   the same exchange with other network headers
  orders.pcap      one device for each case of the linking (section 9 of the specification)
  orders-r5.pcap   the same rules with R = 5 s
  rare.pcap        two texts in one answer, and a clock that goes back (sections 9 and 10)
  gateways.pcap    one device for each case of the copies and the delays (section 13)
  status.pcap      the reports of the gateways: the packets that they transmitted (section 11)
  alarms.pcap      frames that come again, and many join requests (section 12)
  alarms-time.pcap the transmit time of ten gateways, more than one hour of traffic (section 12)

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
    # The program accepts more than JSON: a text that is not UTF-8 and has a TAB; a byte order mark, and the numbers 01, -.5 and 1.
    add(ipv4(semtech(TX_ACK, b'{"txpk_ack":{"error":"caf\xe9\tnoir"}}')))
    add(ipv4(semtech(PUSH_DATA, b'\xef\xbb\xbf{"stat":{"txnb":01,"lati":-.5,"alti":1.,"desc":"caf\xe9"}}')))
    # 16 levels of brackets are permitted. BAD_JSON (2 times): 17 levels, and half of a character of two "\u".
    add(ipv4(semtech(PUSH_DATA, b'{"stat":{},"x":' + 15 * b"[" + 15 * b"]" + b"}")))
    add(ipv4(semtech(PUSH_DATA, b'{"stat":{},"x":' + 16 * b"[" + 16 * b"]" + b"}")))
    add(ipv4(semtech(TX_ACK, rb'{"txpk_ack":{"error":"\ud83d"}}')))
    # The filter refuses these two, so they give no line: the protocol TCP with port 1700, and UDP with port 1701.
    packet = ipv4(push)
    add(packet[:9] + b"\x06" + packet[10:])
    add(packet[:22] + struct.pack(">H", 1701) + packet[24:])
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
        self.items: list[tuple[int, bytes, int]] = []

    def add(self, time_us: int, message: bytes, to_server: bool, port: int = 40000, clock_us: int = 0) -> None:
        """`clock_us` is an error of the clock of the capture. The order of the messages does not change."""
        frame = link_header(ETHERNET, 0x0800) + ipv4(message, to_server, gateway_port=port)
        self.items.append((time_us, frame, time_us + clock_us))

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
              token: int | None = None, wait_us: int = 150, port: int = 40000, size: int = 12, gateway: int = 1, **fields) -> int:
        """An order that arrives some milliseconds after the uplink, and the answer of the gateway. Give the start."""
        start_us = uplink_us + self.delay_us + (window - 1) * 1_000_000
        token = 0x1000 + device if token is None else token
        data = payload(f"60 {device:02x}50d100 20 0100 {'00' * (size - 12)} a1b2c3d4")
        packet = changed(ORDER, tmst=self.tmst(start_us), **data) | fields
        time_us = uplink_us + round(arrival_ms * 1000)
        self.add(time_us, semtech(PULL_RESP, {"txpk": packet}, token=token), False, port)
        if answer is not None:
            body = answer if isinstance(answer, bytes) else {"txpk_ack": {"error": answer}}
            self.add(time_us + wait_us, semtech(TX_ACK, body, token=token, gateway=gateway), True, port)
        return start_us

    def write(self, path: pathlib.Path) -> None:
        items = sorted(self.items, key=lambda item: item[0])
        write(path, ETHERNET, [(frame, len(frame)) for _, frame, _ in items], [shown_us for *_, shown_us in items])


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


def rare_cases() -> Traffic:
    """The last byte of the device address is the number of the case. A new case starts each 10 seconds."""
    traffic = Traffic(counter=0, delay_us=1_000_000)
    at = lambda case: case * 10_000_000
    for case, answer in (
        (1, b'{"txpk_ack":{"warn":"TX_POWER","error":"NONE"}}'),  # accepted: "NONE" is not the text of the warning
        (2, b'{"txpk_ack":{"warn":"LOW=1","error":"NONE"}}'),  # the same, with a warning that is not known
        (3, b'{"txpk_ack":{"warn":"LOW=1","error":"TOO_LATE"}}'),  # refused: the table has the text of the refusal
        (4, "NO_TX_ACK"),  # a refusal with the word that the table has for 5
        (5, None),
    ):
        traffic.uplink(at(case), case)
        traffic.order(at(case), case, 340, answer)

    # 6 to 9: the clock of the capture goes back by 60 s after 7. The window of 7 and of 9 is not over: 0.5 s after them.
    for case in (6, 7, 8, 9):
        traffic.uplink(at(case), case)
        traffic.add(at(case) + 500_000, semtech(PULL_DATA), True)
    traffic.items = [(time_us, frame, shown_us - (60_000_000 if time_us >= at(8) else 0)) for time_us, frame, shown_us in traffic.items]
    return traffic


class Gateway(Traffic):
    """One of several gateways, with its own counter, port and round trip."""

    def __init__(self, number: int, counter: int = 0) -> None:
        super().__init__(counter, delay_us=1_000_000)
        self.number, self.port = number, 40000 + number

    def heard(self, time_us: int, case: int, trip_us: int | None = 200_000, token: int | None = None, f_cnt: int = 1,
              mic: str = "a1b2c3d4", confirmed: bool = True, apart_us: int = 0, status: dict | None = None,
              clock_us: int = 0) -> int:
        """The frame of one device, and the PUSH_ACK after the round trip. `apart_us` changes only the `tmst`."""
        token = 0x2000 + 16 * case + self.number if token is None else token
        frame = payload(f"{'80' if confirmed else '40'} {case:02x}50d100 00 {f_cnt:02x}00 01 aabbccdd {mic}")
        content = {"rxpk": [changed(UPLINK, tmst=self.tmst(time_us + apart_us), **frame)]} | ({"stat": status} if status else {})
        self.add(time_us, semtech(PUSH_DATA, content, token=token, gateway=self.number), True, self.port, clock_us)
        if trip_us is not None:
            self.acknowledge(time_us + trip_us, token)
        return time_us

    def acknowledge(self, time_us: int, token: int, clock_us: int = 0) -> None:
        self.add(time_us, semtech(PUSH_ACK, token=token), False, self.port, clock_us)

    def sent(self, heard_us: int, case: int, arrival_ms: float, answer: str | None = "NONE", window: int = 1, **more) -> int:
        """An order for a frame that this gateway heard, and the answer. Give the start."""
        return self.order(heard_us, case, arrival_ms, answer, window, port=self.port, gateway=self.number, **more)

    def report(self, time_us: int, status: dict, token: int = 0x5000) -> None:
        """A PUSH_DATA with only a status."""
        self.add(time_us, semtech(PUSH_DATA, {"stat": status}, token=token, gateway=self.number), True, self.port)


def together(*gateways: Traffic) -> Traffic:
    """One capture with the messages of all the gateways."""
    result = Traffic(0, 0)
    for gateway in gateways:
        result.items += gateway.items
    return result


def several_gateways() -> Traffic:
    """The last byte of the device address is the number of the case. A new case starts each 20 seconds.

    31 and 32 are not cases: they are the second devices of 21 and 26.
    """
    a, b, c = Gateway(1), Gateway(2, counter=2**32 - 280_050_000), Gateway(3, counter=123_456_789)
    at = lambda case: case * 20_000_000

    # 1 to 7: the class of a frame.
    a.sent(a.heard(at(1), 1), 1, 540)  # the answer comes through the first copy
    b.heard(at(1) + 300, 1, 600_001)
    a.heard(at(2), 2)  # through the second copy
    b.sent(b.heard(at(2) + 300, 2, 600_000), 2, 940)
    a.heard(at(3), 3)  # through the second copy, for RX2
    b.sent(b.heard(at(3) + 300, 3, 700_000), 3, 1040, "TOO_EARLY")
    b.sent(at(3) + 300, 3, 1742, window=2)
    for gateway in (a, b, c):  # no answer: the first copy has the class
        gateway.heard(at(4) + gateway.number, 4)
    a.heard(at(5), 5, confirmed=False)
    b.sent(b.heard(at(5) + 1, 5, confirmed=False), 5, 540)
    a.sent(a.heard(at(6), 6), 6, 990, "TOO_LATE")  # an order for each copy: the refused one is in the line of the copy
    b.sent(b.heard(at(6) + 20, 6), 6, 640, token=0x1106)
    a.sent(a.heard(at(7), 7), 7, 990, "TOO_LATE")  # two copies with the class LOST: the first one keeps it
    b.sent(b.heard(at(7) + 20, 7), 7, 991, "TOO_LATE", token=0x1107)

    # 8 to 19: what is a copy. The window RX2 opens 2 s after the first copy.
    a.heard(at(8), 8)
    b.heard(at(8) + 1_999_999, 8)
    a.heard(at(9), 9)
    b.heard(at(9) + 2_000_000, 9)  # a new frame
    a.heard(at(10), 10)
    b.heard(at(10) + 1_500_000, 10)
    c.heard(at(10) + 2_000_000, 10)  # 0.5 s after the second copy, but 2 s after the first one: a new frame
    for case, apart_us in ((11, 99_999), (12, 100_000), (13, -99_999)):  # a copy, a new frame, a copy
        a.heard(at(case), case)
        a.heard(at(case) + 40, case, apart_us=apart_us - 40, token=0x3000 + case)
    b.heard(at(14), 14)  # the counter returns to zero between the two receptions: a copy
    b.heard(at(14) + 60, 14, apart_us=99_999 - 60, token=0x300E)
    a.heard(at(15), 15)
    b.heard(at(15) + 60, 15, mic="a1b2c3d5")  # a frame of another network with the same address
    a.heard(at(16), 16)
    b.heard(at(16) + 60, 16, f_cnt=2)
    for start_us in (at(17), at(17) + 2_500_000):  # the device repeats its frame: two frames, each one with a copy
        a.heard(start_us, 17, token=start_us % 65521)
        b.heard(start_us + 60, 17, token=start_us % 65521)
    a.heard(at(18), 18)  # one gateway hears the frame again after 1 s: a new frame, and the late copy belongs to it
    a.heard(at(18) + 1_000_000, 18, token=0x3012)
    b.heard(at(18) + 1_100_000, 18)
    c.sent(c.heard(at(19), 19), 19, 990, "TOO_LATE")  # a third reception by the same gateway is compared with the first one
    c.heard(at(19) + 10, 19, apart_us=60_000, token=0x3013)
    c.heard(at(19) + 20, 19, apart_us=120_000, token=0x4013)

    # 20 to 28: which PUSH_ACK. The addresses, the token, 10 s at the most, the last PUSH_DATA without one.
    a.sent(a.heard(at(20), 20, None), 20, 540)
    a.heard(at(21), 21, 200_000, token=0x7777)
    a.heard(at(21) + 50_000, 31, 200_000, token=0x7777)  # two wait: the first PUSH_ACK answers the last one, the device 31
    a.heard(at(22), 22, 10_000_000)
    a.heard(at(23), 23, 10_000_001)
    a.heard(at(24), 24, None)
    b.acknowledge(at(24) + 200_000, 0x2000 + 16 * 24 + 1)  # the token of the first gateway, to the second one
    a.acknowledge(at(24) + 300_000, 0x9999)
    a.heard(at(25), 25, None, token=0x6666)
    a.report(at(25) + 100_000, {"rxnb": 0}, token=0x6666)  # a PUSH_DATA without a packet also waits for its PUSH_ACK
    a.acknowledge(at(25) + 200_000, 0x6666)
    two = [changed(UPLINK, tmst=a.tmst(at(26) + i), **payload(f"80 {26 + 6 * i:02x}50d100 00 0100 01 aabbccdd a1b2c3d4")) for i in (0, 1)]
    a.add(at(26), semtech(PUSH_DATA, {"rxpk": two}, token=0x2626), True, a.port)  # one datagram, the devices 26 and 32: two round trips
    a.acknowledge(at(26) + 180_000, 0x2626)
    a.acknowledge(at(26) + 190_000, 0x2626)  # a second PUSH_ACK: nothing waits
    a.sent(a.heard(at(27), 27), 27, 560, window=2)  # directly for RX2: this order gives the time of the server
    a.sent(a.heard(at(28), 28), 28, 520, "COLLISION_PACKET")  # the first order gives the time, the second one counts
    a.sent(at(28), 28, 620)

    # 29 and 30: the clock of the capture goes back. A negative age is below each limit, and the half of -3 us is -2 us.
    a.heard(at(29), 29)
    b.heard(at(29) + 50, 29, clock_us=-90)
    a.heard(at(30), 30, None)
    a.acknowledge(at(30) + 1, 0x2000 + 16 * 30 + 1, clock_us=-4)
    b.heard(at(30) + 500, 30, 1_400_001)
    b.sent(at(30) + 500, 30, 2657.001, "TOO_LATE", window=2)  # 1957.501 ms at the other gateway: in time, but not with -1 us

    # 33 to 41: lost through the slow gateway. The first number is the time of the order at the other gateway in us.
    def lost(case: int, arrival_us: int, trip_us: int | None, window: int = 1, slow_us: int | None = 1_400_001) -> None:
        a.heard(at(case), case, trip_us)
        b.heard(at(case) + 500, case, slow_us)
        late_us = arrival_us - (trip_us or 0) // 2 + (slow_us or 0) // 2 - 500
        b.sent(at(case) + 500, case, late_us / 1000, "TOO_EARLY" if window == 1 else "TOO_LATE", window)

    lost(33, 957_499, 1_000_101)  # in time for RX1, too late for RX2 after a refusal
    lost(34, 957_500, 1_000_101)  # 1 us later: not in time
    lost(35, 957_500, 999_999)  # too late for RX1, in time for RX2
    lost(36, 957_500, 1_000_000)  # 1 us later: not in time
    lost(37, 1_957_499, 200_001, window=2)  # an order for RX2 has only one limit
    lost(38, 1_957_500, 200_001, window=2)
    lost(39, 1_100_000, None)  # the other gateway has no round trip: no result
    lost(40, 1_100_000, 200_000, slow_us=None)  # the slow gateway has none
    lost(41, 957_500, 1_000_101)  # a third gateway is fast enough
    c.heard(at(41) + 700, 41, 50_000)
    a.sent(a.heard(at(42), 42), 42, 1100, "TOO_EARLY")  # one gateway hears it two times: no other gateway
    a.heard(at(42) + 10, 42, 100, token=0x302A)

    # 43: open at the end of the capture. Its class can still change, so it is not in the last line.
    a.heard(at(43), 43)
    b.sent(b.heard(at(43) + 100, 43), 43, 1100, "TOO_EARLY")
    return together(a, b, c)


def reports() -> Traffic:
    """Eight gateways with reports. The time of an order for RX1 is 965 ms after its uplink: the start - 35 ms."""
    first, second, third, fourth, fifth, *wrong = (Gateway(number) for number in (0x0B, 2, 3, 4, 5, 6, 7, 8, 9))
    begin, end = 10_000_123, 70_000_456

    first.report(begin, {"rxnb": 1, "txnb": 9})  # the packets before the first report do not count
    for case, time_us in ((1, begin), (2, begin + 1), (3, end), (4, end + 1)):  # outside, inside, inside, outside
        heard_us = time_us - 965_000
        first.sent(first.heard(heard_us, case), case, 540)
    first.heard(40_000_000, 5, status={"txnb": 2})  # a report together with a packet
    first.sent(40_000_000, 5, 990, "TOO_LATE")
    first.sent(40_000_000, 5, 1500, window=2)
    first.sent(first.heard(50_000_000, 6), 6, 540)  # two accepted orders for one window: the two count
    first.sent(50_000_000, 6, 560)
    first.report(end, {"rxnb": 1, "txnb": 1})

    second.report(20_000_000, {"txnb": 1})  # one report without a number: no line
    second.report(50_000_000, {"rxnb": 1})
    second.report(80_000_000, {"txnb": 1})
    third.report(20_000_000, {"txnb": 1})  # only one report: no line

    # A gateway without an uplink. A join accept has no known start: the time of its TX_ACK counts.
    accept = payload("20 0102030405060708 0910111213141516")
    fourth.report(20_000_000, {"txnb": 0})
    fourth.report(50_000_000, {"txnb": 2.0})
    for i, ack_us in enumerate((20_000_000, 20_000_001, 50_000_000, 50_000_001)):  # outside, inside, inside, outside
        fourth.sent(ack_us - 150, 7, 0, token=0x4100 + i, tmst=i, **accept)
    fourth.sent(30_000_000, 7, 0, "TOO_LATE", token=0x4200, tmst=9, **accept)

    fifth.report(20_000_000, {"txnb": 0})  # it transmitted packets that the capture does not have: a negative difference
    fifth.report(50_000_000, {"txnb": 3})
    fifth.report(80_000_000, {"txnb": 1})
    for gateway, value in zip(wrong, (2**32, -1, "2", 1.5), strict=True):  # not a number of packets: no line
        gateway.report(20_000_000, {"txnb": 1})
        gateway.report(50_000_000, {"txnb": value})
    return together(first, second, third, fourth, fifth, *wrong)


def data_frame(address: int, counter: int, mic: int, kind: int = 0x80) -> dict:
    return payload(f"{kind:02x} {address.to_bytes(4, 'little').hex()} 00 {counter.to_bytes(2, 'little').hex()} 01 01020304 {mic:08x}")


def join_request(number: int) -> dict:
    return payload(f"00 {'00' * 8} {number:016x} 0000 {number:08x}")


def repeated_frames() -> Traffic:
    """The rules for repeated frames and for join requests. Each case has its own device or its own gateway."""
    traffic = Traffic(counter=1_000_000, delay_us=1_000_000)

    def add(time_ms: float, *packets: dict, gateway: int = 1, **fields) -> None:
        """One PUSH_DATA with one packet for each frame."""
        number = len(traffic.items)
        items = [changed(UPLINK, tmst=1_000_000 + 1000 * number + i, **packet, **fields) for i, packet in enumerate(packets)]
        traffic.add(round(time_ms * 1000), semtech(PUSH_DATA, {"rxpk": items}, token=number, gateway=gateway), True)

    # 1. A device repeats its newest frame, then goes on: normal.
    for time_ms, counter in ((0, 0), (5_000, 0), (9_000, 0), (20_000, 1), (25_000, 1), (40_000, 2)):
        add(time_ms, data_frame(0xA1, counter, 0x100 + counter))
    # 2. An older frame comes again two times, through another gateway: two alarms. Then the newest one: normal.
    for time_ms, counter in ((1_000, 4), (21_000, 5), (41_000, 6)):
        add(time_ms, data_frame(0xA2, counter, 0x200 + counter))
    add(61_000, data_frame(0xA2, 4, 0x204), gateway=2)
    add(62_000, data_frame(0xA2, 4, 0x204), gateway=2)
    add(63_000, data_frame(0xA2, 6, 0x206))
    # 3. The same counter with another MIC is a new frame, for example after a new start of the device.
    for time_ms, mic in ((2_000, 0x300), (22_000, 0x301), (42_000, 0x302)):
        add(time_ms, data_frame(0xA3, 0, mic))
    add(64_000, data_frame(0xA3, 0, 0x300))  # an alarm
    # 4. Two gateways receive one frame, then the next one comes: normal.
    add(3_000, data_frame(0xA4, 7, 0x407))
    add(3_050, data_frame(0xA4, 7, 0x407), gateway=2)
    add(23_000, data_frame(0xA4, 8, 0x408))
    # 5. The counter returns to 0 after 65535: this frame is newer, not older. Then an older one: an alarm.
    for time_ms, counter in ((4_000, 65_534), (24_000, 65_535), (44_000, 0)):
        add(time_ms, data_frame(0xA5, counter, 0x500 + counter % 7))
    add(65_000, data_frame(0xA5, 65_535, 0x500 + 65_535 % 7))
    # 6. Three packets in one message. The third one is equal to the first one: an alarm.
    add(66_000, data_frame(0xA6, 1, 0x601), data_frame(0xA6, 2, 0x602), data_frame(0xA6, 1, 0x601))
    # 7. Not used: a bad CRC, a malformed packet, a downlink frame, a type that is not data.
    add(67_000, data_frame(0xA7, 1, 0x701))
    add(68_000, data_frame(0xA7, 2, 0x702))
    add(69_000, data_frame(0xA7, 1, 0x701), stat=-1)
    add(70_000, data_frame(0xA7, 1, 0x701) | {"size": 3})
    add(71_000, data_frame(0xA7, 1, 0x701, kind=0x60))
    add(72_000, data_frame(0xA7, 1, 0x701, kind=0xE0))
    add(73_000, data_frame(0xA7, 1, 0x701), stat=0)  # without a CRC, but correct: an alarm
    add(74_000, data_frame(0xA7, 1, 0x701, kind=0x40))  # another type, the same counter and MIC: an alarm too
    # 8. The list has 64 frames. The 65th removes the first one, which is a new frame if it comes again.
    for counter in range(65):
        add(80_000 + 10 * counter, data_frame(0xA8, counter, 0x800 + counter))
    add(81_000, data_frame(0xA8, 1, 0x801))  # still in the list: an alarm
    add(81_010, data_frame(0xA8, 0, 0x800))  # not in the list: new, and it removes counter 1
    add(81_020, data_frame(0xA8, 64, 0x840))  # now an older one: an alarm
    add(81_030, data_frame(0xA8, 1, 0x801))  # new again
    # 9. The tenth join request comes 9.999999 s after the first one: an alarm.
    for number in range(9):
        add(100_000 + 100 * number, join_request(number), gateway=3)
    add(109_999.999, join_request(9), gateway=3)
    # 10. It comes exactly 10 s after the first one: no alarm.
    for number in range(9):
        add(100_001 + 100 * number, join_request(number), gateway=4)
    add(110_001, join_request(9), gateway=4)
    # 11. Fifteen join requests, a pause, ten more: two alarms.
    for number in range(15):
        add(120_000 + 200 * number, join_request(number), gateway=5)
    for number in range(10):
        add(140_000 + 200 * number, join_request(number), gateway=5)
    # 12. Twelve join requests in one message: one alarm.
    add(150_000, *(join_request(number) for number in range(12)), gateway=6)
    # 13. A rejoin request is not a join request: no alarm.
    add(151_000, *(payload(f"c0 00 000000 {number:016x} 0000 {number:08x}") for number in range(12)), gateway=7)
    return traffic


LONG = {"datr": "SF12BW125", "size": 255}  # too long for LoRaWAN, but few packets are then sufficient
LONG_US = 9_019_392  # its time on air


class Radio:
    """One gateway with its own port. Each transmission starts 12 s after the one before it."""

    def __init__(self, traffic: Traffic, gateway: int, start_us: int) -> None:
        self.traffic, self.gateway, self.time_us, self.number = traffic, gateway, start_us, 0

    def send(self, freq: float = 868.1, answer: bytes | str | None = "NONE", at_us: int | None = None, confirmed: bool = True, **fields) -> int:
        """One uplink and its order for RX1. The transmission starts at at_us. Give this time."""
        start_us = self.time_us if at_us is None else at_us
        self.time_us = start_us + 12_000_000
        self.number += 1
        device = (self.gateway * 16 + self.number) % 256
        uplink_us, token = start_us - 1_000_000, self.gateway * 256 + self.number
        self.traffic.uplink(uplink_us, device, confirmed=confirmed, gateway=self.gateway)
        self.traffic.order(uplink_us, device, 340, answer, token=token, port=41_000 + self.gateway, freq=freq, **(LONG | fields))
        return start_us


def transmit_times() -> Traffic:
    """One gateway for each rule of the transmit time. The limits are 36 s in the two bands of RX1 and 360 s in the band of RX2."""
    traffic = Traffic(counter=5_000_000, delay_us=1_000_000)
    second = 1_000_000
    # 1. Exactly 36 s: no alarm. One packet more: an alarm. Three long packets, then 29 packets at SF7 with 56 or 57 blocks of 5 symbols.
    radio = Radio(traffic, 1, 10 * second)
    for _ in range(3):
        radio.send()
    for number in range(29):
        radio.send(datr="SF7BW125", size=(28 * (57 if number < 5 else 56) - 16) // 8)
    radio.send(datr="SF7BW125", size=12)
    # 2. The band of RX2: two packets 1 Hz outside of it, then 40 packets on its two edges. The alarm comes at the last one.
    radio = Radio(traffic, 2, 11 * second)
    for freq in (869.399999, 869.650001, *(869.4, 869.65) * 20):
        radio.send(freq)
    # 3. The same for the two other bands: the alarm comes at the fourth packet inside of each one.
    radio = Radio(traffic, 3, 12 * second)
    for freq in (868.600001, 868.0, 868.6, 868.0, 868.6, 864.999999, 865.0, 867.999999, 865.0, 867.999999):
        radio.send(freq)
    # 4. Three packets inside the band 868, then the nearest frequencies outside of each band: no alarm.
    radio = Radio(traffic, 4, 13 * second)
    for freq in (868.3, 868.3, 868.3, 868.600001, 868.7, 868.8, 869.399999, 869.650001, 869.8, 864.999999, 864.9):
        radio.send(freq)
    # 5. The fourth packet ends exactly one hour after the start of the first one: no alarm.
    # 6. It ends 1 us earlier: an alarm.
    for gateway, earlier_us in ((5, 0), (6, 1)):
        radio = Radio(traffic, gateway, (14 + gateway) * second)
        first_us = radio.send()
        radio.send()
        radio.send()
        radio.send(at_us=first_us + 3600 * second - LONG_US - earlier_us)
    # 7. Above the limit, then below it, then above again: two alarms.
    radio = Radio(traffic, 7, 21 * second)
    for _ in range(5):
        radio.send()
    radio.send(at_us=3800 * second)
    for _ in range(4):
        radio.send()
    # 8. Three packets count. A refused order, a radio that is busy, an order without an answer and an order without an uplink do not: no alarm.
    radio = Radio(traffic, 8, 22 * second)
    last_us = [radio.send() for _ in range(3)][-1]
    radio.send(answer="TOO_LATE")
    radio.send(at_us=last_us + 5 * second)
    radio.send(answer="COLLISION_PACKET")
    radio.send(answer=None)
    traffic.order(200 * second, 0xEE, 340, token=0x08EE, port=41_008, freq=868.1, **LONG)
    # 9. A warning is an accepted order, and an uplink without confirmation can have an order: an alarm.
    # 10. The same times at another gateway: two alarms at the same moment, in the order of the gateways.
    for gateway in (10, 9):
        radio = Radio(traffic, gateway, 23 * second)
        for number in range(4):
            radio.send(answer=b'{"txpk_ack":{"warn":"TX_POWER","value":27}}' if number % 2 else "NONE", confirmed=number != 2)
    return traffic


def main() -> None:
    folder = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).parent
    orders().write(folder / "orders.pcap")
    orders_r5().write(folder / "orders-r5.pcap")
    rare_cases().write(folder / "rare.pcap")
    several_gateways().write(folder / "gateways.pcap")
    reports().write(folder / "status.pcap")
    repeated_frames().write(folder / "alarms.pcap")
    transmit_times().write(folder / "alarms-time.pcap")
    write(folder / "malformed.pcap", ETHERNET, malformed())
    write(folder / "link-raw.pcap", RAW, exchange(RAW, 4))
    write(folder / "link-sll.pcap", LINUX_SLL, exchange(LINUX_SLL, 4))
    write(folder / "link-sll2.pcap", LINUX_SLL2, exchange(LINUX_SLL2, 4))
    write(folder / "link-ipv6.pcap", ETHERNET, exchange(ETHERNET, 6))


if __name__ == "__main__":
    main()
