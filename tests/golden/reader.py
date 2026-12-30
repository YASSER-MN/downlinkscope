#!/usr/bin/env python3
"""reader.py - second reader of the capture files, independent of the C program.

It writes the text that "downlinkscope -r FILE -v" must write. The two
programs follow the same specification (docs/spec/SPEC.md, section 8), but
they share no code: this file uses only the standard library of Python.

Usage: reader.py FILE.pcap [--more] > FILE.verbose.txt

With --more, three fields follow that the option -v does not show, for linker.py:
"n" (number of the datagram) for each line of a PUSH_DATA, "txnb" for the first line
of a PUSH_DATA with a status, and "mic" for each LoRaWAN data frame.
"""

import base64
import collections
import ipaddress
import json
import re
import struct
import sys

ETHERNET, RAW, RAW_LINUX, LINUX_SLL, LINUX_SLL2 = 1, 12, 101, 113, 276
MESSAGES = ["PUSH_DATA", "PUSH_ACK", "PULL_DATA", "PULL_RESP", "PULL_ACK", "TX_ACK"]
LORAWAN = ["JOIN_REQUEST", "JOIN_ACCEPT", "UNCONFIRMED_UP", "UNCONFIRMED_DOWN", "CONFIRMED_UP", "CONFIRMED_DOWN",
           "REJOIN_REQUEST", "PROPRIETARY"]
CODES = ["TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED"]
CODING_RATES = {"4/5": "4/5", "4/6": "4/6", "2/3": "4/6", "4/7": "4/7", "4/8": "4/8", "1/2": "4/8"}
UINT32 = 2**32 - 1
JSON_LEVELS = 16
# A string, a bracket, or a number: also the forms of a number that JSON does not permit.
JSON_TOKEN = re.compile(rb'"(?:[^"\\]|\\.)*"|[][{}]|-\.[0-9][-+.0-9eE]*|-?[0-9][-+.0-9eE]*', re.DOTALL)
JSON_NUMBER = re.compile(rb"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?")
SHOW_MORE = "--more" in sys.argv[2:]
# The order of the names in the last line of the output.
DATAGRAM_ERRORS = ["TRUNCATED", "NOT_UDP", "FRAGMENT", "BAD_HEADER", "SHORT", "BAD_VERSION", "BAD_TYPE", "BAD_JSON",
                   "MISSING_FIELD", "WRONG_FIELD_TYPE", "BAD_VALUE", "TOO_MANY_PACKETS"]
PACKET_ERRORS = ["BAD_BASE64", "BAD_SIZE", "LORAWAN_SHORT", "LORAWAN_BAD_OPTIONS"]


class Malformed(Exception):
    """The argument is the name of the error."""


# --- Capture file and network headers ----------------------------------------


def frames(data: bytes):
    """Give (link type, time in microseconds, captured bytes, length on the wire) for each frame."""
    order = {b"\xd4\xc3\xb2\xa1": ("<", 1), b"\xa1\xb2\xc3\xd4": (">", 1),
             b"\x4d\x3c\xb2\xa1": ("<", 1000), b"\xa1\xb2\x3c\x4d": (">", 1000)}
    endian, divisor = order[data[:4]]
    link = struct.unpack(endian + "I", data[20:24])[0] & 0xFFFF
    at = 24
    while at < len(data):
        seconds, fraction, captured, length = struct.unpack(endian + "IIII", data[at:at + 16])
        yield link, seconds * 1_000_000 + fraction // divisor, data[at + 16:at + 16 + captured], length
        at += 16 + captured


def ip_packet(link: int, frame: bytes) -> bytes:
    """Remove the header of the link layer. The result is empty if the content is not IP."""
    if link in (RAW, RAW_LINUX):
        return frame
    size, protocol_at = {ETHERNET: (14, 12), LINUX_SLL: (16, 14), LINUX_SLL2: (20, 0)}[link]
    is_ip = frame[protocol_at:protocol_at + 2] in (b"\x08\x00", b"\x86\xdd")
    return frame[size:] if is_ip else b""


def filter_accepts(packet: bytes) -> bool:
    """The capture filter "udp port 1700". The second fragment of a datagram has no port."""
    if not packet:
        return False
    if packet[0] >> 4 == 4:
        udp_at, is_udp = (packet[0] & 15) * 4, packet[9:10] == b"\x11" and int.from_bytes(packet[6:8], "big") & 0x1FFF == 0
    else:
        udp_at, is_udp = 40, packet[6:7] == b"\x11"
    port = (1700).to_bytes(2, "big")
    return is_udp and port in (packet[udp_at:udp_at + 2], packet[udp_at + 2:udp_at + 4])


def datagram(packet: bytes, is_cut: bool) -> tuple[str, bytes]:
    """Give the addresses and the content of the UDP datagram."""
    if packet[0] >> 4 == 4:
        header, total = (packet[0] & 15) * 4, int.from_bytes(packet[2:4], "big")
        source, destination = packet[12:16], packet[16:20]
        if int.from_bytes(packet[6:8], "big") & 0x3FFF:  # "more fragments", or an offset
            raise Malformed("FRAGMENT")
    else:
        header, total = 40, 40 + int.from_bytes(packet[4:6], "big")
        source, destination = packet[8:24], packet[24:40]
    if total > len(packet):
        raise Malformed("TRUNCATED" if is_cut else "BAD_HEADER")
    if header < 20 or total < header + 8:
        raise Malformed("BAD_HEADER")
    source_port, destination_port, size = struct.unpack(">HHH", packet[header:header + 6])
    if not 8 <= size <= total - header:
        raise Malformed("BAD_HEADER")
    names = []
    for address, port in (source, source_port), (destination, destination_port):
        text = str(ipaddress.ip_address(address))
        names.append(f"[{text}]:{port}" if ":" in text else f"{text}:{port}")
    return f"{names[0]} > {names[1]}", packet[header + 8:header + size]


# --- JSON fields ---------------------------------------------------------------


def field(item: dict, name: str, kind: type):
    """Give a necessary field. In Python, true and false are also integers: they are not numbers here."""
    if name not in item:
        raise Malformed("MISSING_FIELD")
    value = item[name]
    kinds = (int, float) if kind is float else kind
    if not isinstance(value, kinds) or isinstance(value, bool) != (kind is bool):
        raise Malformed("WRONG_FIELD_TYPE")
    return value


def integer(item: dict, name: str, lowest: int, highest: int) -> int:
    value = field(item, name, float)
    if not lowest <= value <= highest or value != int(value):
        raise Malformed("BAD_VALUE")
    return int(value)


def standard_text(data: bytes) -> bytes:
    """The numbers 01, 1. and -.5 in the form of the standard. Too many levels of brackets are an error."""
    level = 0

    def change(found: re.Match) -> bytes:
        nonlocal level
        token = found[0]
        level += (token in (b"{", b"[")) - (token in (b"}", b"]"))
        if level > JSON_LEVELS:
            raise Malformed("BAD_JSON")
        if token[:1] in b'"[]{}' or JSON_NUMBER.fullmatch(token):
            return token
        try:
            return repr(float(token)).encode()
        except ValueError:
            return token

    return JSON_TOKEN.sub(change, data)


def text_bytes(text: str) -> bytes:
    """The bytes of a JSON text, also if they are not UTF-8."""
    return text.encode("utf-8", "surrogateescape")


def json_object(data: bytes) -> dict:
    """The end of section 8, "Malformed datagrams", has the differences from the standard."""

    def first_counts(pairs):
        fields = {}
        for name, value in pairs:
            fields.setdefault(name, value)
        return fields

    escapes = re.sub(rb"\\[^u]", b"", data)  # only the escapes "\u" stay, then without the pairs that make one character
    escapes = re.sub(rb"(?i)\\ud[89ab]..\\ud[c-f]..", b"", escapes)
    if re.search(rb"(?i)[\x00-\x08\x0b\x0c\x0e-\x1f]|\\u(0000|d[89a-f])", escapes):
        raise Malformed("BAD_JSON")
    text = standard_text(data.removeprefix(b"\xef\xbb\xbf")).decode("utf-8", "surrogateescape")
    try:
        root = json.loads(text, object_pairs_hook=first_counts, strict=False)
    except ValueError:
        raise Malformed("BAD_JSON") from None
    if not isinstance(root, dict):
        raise Malformed("WRONG_FIELD_TYPE")
    return root


# --- Radio packets ---------------------------------------------------------------


def lorawan_text(payload: bytes) -> str:
    """The fields of the LoRaWAN frame that are not encrypted."""
    kind = payload[0] >> 5 if payload else 0
    is_data = 2 <= kind <= 5
    if len(payload) < (12 if is_data else 5):
        raise Malformed("LORAWAN_SHORT")
    if not is_data:
        return f"lorawan={LORAWAN[kind]}"
    address, control, counter = struct.unpack("<IBH", payload[1:8])
    options = control & 15
    rest = len(payload) - 8 - options - 4  # between the options and the integrity code
    if rest < 0:
        raise Malformed("LORAWAN_BAD_OPTIONS")
    port = payload[8 + options] if rest else "none"
    text = f"lorawan={LORAWAN[kind]} addr={address:08x} fcnt={counter} ack={control >> 5 & 1} port={port}"
    text += f" opts={options}" if options else ""
    return text + (f" mic={payload[-4:].hex()}" if SHOW_MORE else "")


def payload_text(item: dict, counts: collections.Counter) -> str:
    """A bad payload does not refuse the message. The error is counted."""
    size, text = integer(item, "size", 0, 255), text_bytes(field(item, "data", str))
    counts["packets"] += 1
    core = text.rstrip(b"=")
    padding, complete = len(text) - len(core), -len(core) % 4
    try:
        if complete == 3 or padding not in (0, complete):
            raise Malformed("BAD_BASE64")
        if len(core) * 3 // 4 > 255:  # a radio packet has 255 bytes at most
            raise Malformed("BAD_SIZE")
        if not re.fullmatch(rb"[A-Za-z0-9+/]*", core):
            raise Malformed("BAD_BASE64")
        payload = base64.b64decode(core + b"=" * complete)
        if len(payload) != size:
            raise Malformed("BAD_SIZE")
        return f"size={size} {lorawan_text(payload)}"
    except Malformed as error:
        name = str(error)
        counts[name] += 1
        shown = name.replace("LORAWAN_", "lorawan=") if "LORAWAN" in name else f"payload={name}"
        return f"size={size} {shown}"


def data_rate(item: dict) -> str:
    modulation = field(item, "modu", str)
    if modulation == "FSK":
        return f"FSK{integer(item, 'datr', 1, UINT32)}"
    found = re.fullmatch(r"SF([0-9]{1,2})BW([0-9]{1,3})", field(item, "datr", str))
    if modulation != "LORA" or not found or not 5 <= int(found[1]) <= 12 or int(found[2]) == 0:
        raise Malformed("BAD_VALUE")
    return f"SF{int(found[1])}BW{int(found[2])}"


def packet_text(item, is_order: bool, counts: collections.Counter) -> str:
    """One received packet (rxpk) or one order (txpk)."""
    if not isinstance(item, dict):
        raise Malformed("WRONG_FIELD_TYPE")
    immediately = is_order and "imme" in item and field(item, "imme", bool)
    has_gps_time = is_order and "tmms" in item and field(item, "tmms", float) is not None
    if "tmst" not in item and (immediately or has_gps_time):
        text = "tmst=none"
    else:
        text = f"tmst={integer(item, 'tmst', 0, UINT32)}"
    hertz = int(field(item, "freq", float) * 1e6 + 0.5)
    if not 1 <= hertz <= UINT32:
        raise Malformed("BAD_VALUE")
    text += " imme=1" if immediately else ""
    text += f" freq={hertz // 1_000_000}.{hertz % 1_000_000:06} datr={data_rate(item)}"
    text += f" codr={CODING_RATES.get(field(item, 'codr', str), '?') if 'codr' in item else '?'}"
    text += " ncrc=1" if is_order and "ncrc" in item and field(item, "ncrc", bool) else ""
    if not is_order:
        text += " crc=" + ("none", "ok", "bad")[integer(item, "stat", -1, 1) if "stat" in item else 0]
    return f"{text} {payload_text(item, counts)}"


# --- Semtech messages ----------------------------------------------------------


def printable(text: str) -> str:
    """The text of a message must not control the terminal. The program keeps 31 bytes."""
    return "".join(chr(b) if 32 <= b < 127 and b not in b'"\\' else f"\\x{b:02x}" for b in text_bytes(text)[:31])


def result_text(data: bytes) -> str:
    """The answer of the gateway to an order. No text means "accepted"."""
    if not data.strip(b" \t\r\n\0"):
        return "result=ACCEPTED"
    answer = field(json_object(data), "txpk_ack", dict)
    texts = {name: field(answer, name, str) if name in answer else "" for name in ("error", "warn")}
    names = {name: "ACCEPTED" if text in ("", "NONE") else text if text in CODES else "UNKNOWN"
             for name, text in texts.items()}
    line = f"result={names['error']}"
    if names["warn"] != "ACCEPTED":
        line += f" warning={names['warn']}"
    if "UNKNOWN" in names.values():
        line += f' text="{printable(texts["error" if names["error"] == "UNKNOWN" else "warn"])}"'
    return line


def sent_text(status: dict) -> str:
    """The number of packets that the gateway transmitted. A wrong value does not refuse the message."""
    try:
        return f" txnb={integer(status, 'txnb', 0, UINT32)}"
    except Malformed:
        return " txnb=none"


def message(data: bytes, counts: collections.Counter) -> tuple[str, list[str]]:
    """Give the name of the message, and one text for each line of the output."""
    if len(data) < 4:
        raise Malformed("SHORT")
    if data[0] != 2:
        raise Malformed("BAD_VERSION")
    if data[3] >= len(MESSAGES):
        raise Malformed("BAD_TYPE")
    name = MESSAGES[data[3]]
    start = f"token={data[1:3].hex()}"
    if name == "PULL_RESP":
        order = field(json_object(data[4:]), "txpk", dict)
        return name, [f"{start} {packet_text(order, True, counts)}"]
    if name in ("PUSH_ACK", "PULL_ACK"):
        return name, [start]
    if len(data) < 12:
        raise Malformed("SHORT")
    start += f" gw={data[4:12].hex()}"
    if name == "PULL_DATA":
        return name, [start]
    if name == "TX_ACK":
        return name, [f"{start} {result_text(data[12:])}"]
    root = json_object(data[12:])
    more = sent_text(field(root, "stat", dict)) if "stat" in root else ""
    packets = [] if "rxpk" not in root and "stat" in root else field(root, "rxpk", list)
    if len(packets) > 255:
        raise Malformed("TOO_MANY_PACKETS")
    lines = [f"{start} {packet_text(item, False, counts)}" for item in packets] or [f"{start} rxpk=0"]
    return name, [lines[0] + (more if SHOW_MORE else ""), *lines[1:]]


# --- Output ----------------------------------------------------------------------


def seconds(time_us: int) -> str:
    return f"{'-' if time_us < 0 else ''}{abs(time_us) // 1_000_000}.{abs(time_us) % 1_000_000:06}"


def total_text(total: int, noun: str, names: list[str], counts: collections.Counter) -> str:
    found = ", ".join(f"{name} {counts[name]}" for name in names if counts[name])
    return f"{total} {noun}, {sum(counts[name] for name in names)} malformed" + (f" ({found})" if found else "")


def main() -> None:
    with open(sys.argv[1], "rb") as file:
        data = file.read()
    totals = collections.Counter()
    first = None
    for link, time_us, frame, length in frames(data):
        packet = ip_packet(link, frame)
        if not filter_accepts(packet):
            continue
        counts = collections.Counter()
        place, size = "", len(frame)
        try:
            addresses, content = datagram(packet, len(frame) < length)
            place, size = addresses + " ", len(content)
            name, lines = message(content, counts)
        except Malformed as error:
            name, lines = "MALFORMED", [f"error={error} bytes={size}"]
            counts = collections.Counter([str(error)])  # the packets of a refused message do not count
        first = time_us if first is None else first
        number = f" n={totals['datagrams']}" if SHOW_MORE and name == "PUSH_DATA" else ""
        for line in lines:
            print(f"{seconds(time_us - first):>11} {name:<9} {place}{line}{number}")
        totals += counts
        totals["datagrams"] += 1
    print(f"downlinkscope: {total_text(totals['datagrams'], 'datagrams', DATAGRAM_ERRORS, totals)}; "
          f"{total_text(totals['packets'], 'packets', PACKET_ERRORS, totals)}")


if __name__ == "__main__":
    main()
