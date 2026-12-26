#!/usr/bin/env python3
"""diagnose.py - which part of the link between a gateway and its server is broken: the name, the path or the service?

Usage: diagnose.py SERVER [--port 1700] [--dns ADDRESS[:PORT]] [-R 1] [-m 42.5] [--server-time 341]
  SERVER  the name or the IPv4 address in the configuration of the gateway. Start the program on the gateway.

Four steps. The program stops at the first one that fails. The last line is the conclusion.

  1. Name     a DNS query (RFC 1035) for the IPv4 address, built here byte by byte. It goes to the first server of
              /etc/resolv.conf, or to --dns. The file /etc/hosts and the search domains are not used.
  2. Path     ping. Some servers do not answer to it, so the path is broken only if step 3 fails too.
  3. Service  PULL_DATA of the Semtech protocol. The server must answer with PULL_ACK.
  4. Delay    the round trip of step 3, the median of five, against the two limits of docs/spec/SPEC.md, section 13:
              R - m - S for RX1, and (R + 1 s - m - S) / 2 for RX2 after a refusal.

Exit code: 0 the answers can arrive in time. 2 wrong options. 3 name. 4 path. 5 service. 6 no answer in time.
It needs no root rights, and only the standard library.
"""

import argparse
import contextlib
import dataclasses
import io
import ipaddress
import os
import pathlib
import re
import secrets
import socket
import statistics
import struct
import subprocess
import sys
import time

from measures import to_us
from probe import PROTOCOL_VERSION, PULL_ACK, PULL_DATA, exchange, parse_eui

TIMEOUT_S = 2.0
DNS_ATTEMPTS = 2
PULL_ATTEMPTS = 3  # of the first PULL_DATA. A packet can be lost
MORE_PULLS = 4  # for the median
TYPE_A, TYPE_CNAME, CLASS_IN = 1, 5, 1
RCODES = {2: "SERVFAIL", 5: "REFUSED"}
US_PER_S = 10**6
Name = tuple[bytes, ...]  # the labels, in small letters


# --- 1. Name --------------------------------------------------------------


class DnsError(Exception):
    """The text is the conclusion."""


class OtherAnswer(DnsError):
    """Not the answer to our question."""


def dns_query(name: str, identifier: int) -> bytes:
    """One question for the type A. ValueError: this cannot be the name of a computer."""
    labels = name.removesuffix(".").encode("idna").split(b".")
    if not all(re.fullmatch(rb"[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?", label) for label in labels) or labels[-1].isdigit():
        raise ValueError(f"not a name and not an IPv4 address: '{name}'")
    encoded = b"".join(bytes([len(label)]) + label for label in labels) + b"\0"
    if len(encoded) > 255:
        raise ValueError(f"the name is too long: '{name}'")
    # Flags: only "recursion desired". One question, no record.
    return struct.pack(">HHHHHH", identifier, 0x0100, 1, 0, 0, 0) + encoded + struct.pack(">HH", TYPE_A, CLASS_IN)


def read_name(data: bytes, at: int) -> tuple[Name, int]:
    """The labels, and the position after the name. A pointer must go to an earlier byte than the part of the name
    that contains it, so the loop always ends."""
    labels: list[bytes] = []
    size = 1
    begin, after = at, None
    while True:
        if at >= len(data):
            raise DnsError("The answer of the DNS server is wrong: a name is cut.")
        length = data[at]
        if length >= 0xC0:
            if at + 2 > len(data):
                raise DnsError("The answer of the DNS server is wrong: a pointer is cut.")
            target = struct.unpack_from(">H", data, at)[0] & 0x3FFF
            if target >= begin:
                raise DnsError("The answer of the DNS server is wrong: a pointer does not go backwards.")
            after = at + 2 if after is None else after
            begin = at = target
            continue
        if length >= 0x40:
            raise DnsError("The answer of the DNS server is wrong: unknown type of label.")
        at += 1
        if length == 0:
            return tuple(labels), at if after is None else after
        size += 1 + length
        if at + length > len(data) or size > 255:
            raise DnsError("The answer of the DNS server is wrong: a name is cut or too long.")
        labels.append(data[at : at + length].lower())
        at += length


def read_answer(data: bytes, query: bytes) -> str:
    """The first IPv4 address of the name in the question, also through CNAME records of the same answer."""
    if len(data) < 12:
        raise OtherAnswer("The answer of the DNS server is wrong: it is cut.")
    identifier, flags, questions, records = struct.unpack_from(">HHHH", data)
    rcode = flags & 0xF
    if identifier != struct.unpack_from(">H", query)[0] or not flags & 0x8000:
        raise OtherAnswer("The answer of the DNS server is wrong: another identifier.")
    name, _ = read_name(query, 12)
    at = 12
    if questions == 1:
        asked, at = read_name(data, at)
        if (asked, data[at : at + 4]) != (name, query[-4:]):
            raise OtherAnswer("The answer of the DNS server is wrong: another question.")
        at += 4
    elif questions != 0 or rcode == 0:  # some servers do not repeat the question when they refuse it
        raise OtherAnswer("The answer of the DNS server is wrong: no question.")
    if rcode == 3:
        raise DnsError("The name does not exist (NXDOMAIN). Check its spelling in the configuration of the gateway.")
    if rcode != 0:
        raise DnsError(f"The DNS server gives no address: {RCODES.get(rcode, f'code {rcode}')}. Try another one with --dns.")

    addresses: dict[Name, str] = {}
    aliases: dict[Name, Name] = {}
    for _ in range(records):
        owner, at = read_name(data, at)
        if at + 10 > len(data):
            raise DnsError("The answer of the DNS server is wrong: a record is cut.")
        kind, group, _, length = struct.unpack_from(">HHIH", data, at)
        at += 10
        if at + length > len(data):
            raise DnsError("The answer of the DNS server is wrong: a record is cut.")
        if (kind, group) == (TYPE_A, CLASS_IN):
            if length != 4:
                raise DnsError("The answer of the DNS server is wrong: an address without 4 bytes.")
            addresses.setdefault(owner, socket.inet_ntoa(data[at : at + 4]))
        elif (kind, group) == (TYPE_CNAME, CLASS_IN):
            aliases[owner], end = read_name(data, at)
            if end != at + length:
                raise DnsError("The answer of the DNS server is wrong: a CNAME with another length.")
        at += length

    for _ in range(len(aliases) + 1):
        if name in addresses:
            return addresses[name]
        if name not in aliases:
            break
        name = aliases[name]
    else:
        raise DnsError("The answer of the DNS server is wrong: the CNAME records make a circle.")
    if flags & 0x0200:  # TC
        raise DnsError("The answer of the DNS server is cut, and it has no address.")
    raise DnsError("The name exists, but it has no IPv4 address. The Semtech protocol of this gateway needs one.")


def first_nameserver(text: str) -> str | None:
    """text: /etc/resolv.conf"""
    found = re.search(r"^nameserver[ \t]+([^\s#;]+)", text, re.MULTILINE)
    return found[1] if found else None


def resolve(query: bytes, server: str, port: int) -> str:
    """Two attempts, with the same question and the same socket: a late answer to the first one is good too."""
    silent = DnsError(f"The DNS server {server} does not answer. Check the network of the gateway, or try another one with --dns.")
    try:
        family, _, _, _, address = socket.getaddrinfo(server, port, type=socket.SOCK_DGRAM, flags=socket.AI_NUMERICHOST)[0]
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            for _ in range(DNS_ATTEMPTS):
                sock.send(query)
                deadline = time.monotonic() + TIMEOUT_S
                while (remaining := deadline - time.monotonic()) > 0:
                    sock.settimeout(remaining)
                    try:
                        return read_answer(sock.recv(4096), query)
                    except TimeoutError:
                        break
                    except OtherAnswer as exc:
                        silent = exc
    except ConnectionRefusedError as exc:
        raise DnsError(f"The computer {server} answers, but nothing listens on its UDP port {port} for DNS.") from exc
    except OSError as exc:
        raise DnsError(f"The DNS server {server} cannot be reached: {exc.strerror or exc}.") from exc
    raise silent


# --- 2. Path --------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Ping:
    average_ms: float | None  # None: no answer
    text: str
    is_possible: bool = True  # False: ping did not start, so nothing is known about its answers


def read_ping(text: str) -> Ping:
    """text: the output of ping, in English."""
    count = re.search(r"(\d+) packets transmitted, (\d+)", text)
    times = re.search(r"min/avg/max\S* = [\d.]+/([\d.]+)/", text)
    if count and times:
        return Ping(float(times[1]), f"{count[2]} of {count[1]} answers")
    # With a line of packets, ping started, and the refusal comes from a firewall of this computer.
    if not count and re.search("not permitted|permission denied", text, re.IGNORECASE):
        return Ping(None, "this user has no right to use ping", False)
    return Ping(None, "no route" if "unreachable" in text.lower() else "no answer")


def ping(address: str) -> Ping:
    try:
        result = subprocess.run(["ping", "-c", "3", "-W", "2", address], check=False, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env=os.environ | {"LC_ALL": "C"}, timeout=20)  # fmt: skip
    except FileNotFoundError:
        return Ping(None, "the program ping is not installed", False)
    except subprocess.TimeoutExpired:
        return Ping(None, "no answer")
    return read_ping(result.stdout)


# --- 3. Service -----------------------------------------------------------


@dataclasses.dataclass
class Service:
    round_trips_us: list[int] = dataclasses.field(default_factory=list)
    refused: bool = False  # ICMP port unreachable


def service(address: str, port: int, eui: bytes, timeout: float) -> Service:
    result = Service()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((address, port))

            def pull() -> None:
                request = bytes([PROTOCOL_VERSION]) + secrets.token_bytes(2) + bytes([PULL_DATA]) + eui
                text = io.StringIO()
                start = time.monotonic_ns()
                with contextlib.redirect_stdout(text):
                    good = exchange(sock, request, PULL_ACK, "PULL_DATA", timeout)
                if good:
                    result.round_trips_us.append((time.monotonic_ns() - start) // 1000)
                result.refused |= "port unreachable" in text.getvalue()

            for _ in range(PULL_ATTEMPTS):
                pull()
                if result.round_trips_us or result.refused:
                    break
            if result.round_trips_us:
                for _ in range(MORE_PULLS):
                    pull()
    except OSError:  # no route: step 2 has the reason
        pass
    return result


# --- 4. Delay -------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class Delay:
    window: str  # RX1, RX2, or "" if no answer is in time
    rx1_limit_us: int
    rx2_limit_us: int

    @property
    def code(self) -> int:
        return 0 if self.window else 6


def delay(round_trip_us: int, rx1_delay_s: int, lead_time_us: int, server_time_us: int) -> Delay:
    """Section 13 of the specification. At the limit, an order is late."""
    rest = rx1_delay_s * US_PER_S - lead_time_us - server_time_us
    rx1 = max(0, rest)
    rx2 = max(rx1, (rest + US_PER_S) // 2)
    return Delay("RX1" if round_trip_us < rx1 else "RX2" if round_trip_us < rx2 else "", rx1, rx2)


CONCLUSIONS = {
    "RX1": "All is good: the answers of the server can arrive in time for RX1.",
    "RX2": "The answers of the server can arrive in time only for RX2. With RX2 at SF12, each one occupies the radio of the "
           "gateway 28 times longer than in RX1 at SF7.",
    "": "The service answers, but no answer to a device can arrive in time. Three settings of the server help: rx1_delay, "
        "rx_window and deduplication_delay. See docs/NOTICE.md, section 8.",
}  # fmt: skip


# --- Program --------------------------------------------------------------


def dns_address(text: str) -> tuple[str, int]:
    host, separator, port = text.partition(":")
    ipaddress.IPv4Address(host)
    if separator and not (port.isdecimal() and 0 < int(port) < 65536):
        raise ValueError(f"not a port: '{port}'")
    return host, int(port or 53)


def port_number(text: str) -> int:
    if not text.isdecimal() or not 0 < int(text) < 65536:
        raise ValueError(f"not a port: '{text}'")
    return int(text)


def positive_us(text: str) -> int:
    if (value := to_us(text)) < 0:
        raise ValueError(f"below 0: '{text}'")
    return value


def find_address(name: str, query: bytes, dns: tuple[str, int] | None) -> str:
    """Step 1. DnsError with the conclusion if it fails."""
    if dns is None:
        try:
            server = first_nameserver(pathlib.Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            server = None
        if server is None:
            print("1. Name: FAIL")
            raise DnsError("This computer knows no DNS server: /etc/resolv.conf has no line 'nameserver'. Give one with --dns.")
        dns = (server, 53)
    start = time.monotonic()
    try:
        address = resolve(query, *dns)
    except DnsError:
        print(f"1. Name: FAIL, question to the DNS server {dns[0]}")
        raise
    print(f"1. Name: OK, {name} is {address} (DNS server {dns[0]}, {1000 * (time.monotonic() - start):.1f} ms)", flush=True)
    return address


def diagnosis(address: str, is_name: bool, args: argparse.Namespace) -> tuple[int, str]:
    """Steps 2 to 4: the exit code and the conclusion."""
    name = "The name is correct and the" if is_name else "The"
    path = ping(address)
    if path.average_ms is not None:
        print(f"2. Path: OK, {path.text} to ping, round trip {path.average_ms:.1f} ms", flush=True)
    found = service(address, args.port, args.gateway_eui, TIMEOUT_S * args.rx1_delay)
    if path.average_ms is None:
        if not found.round_trips_us and not found.refused:
            if not path.is_possible:
                print(f"2. Path: not known. No ping: {path.text}")
                return 4, (f"No answer from the computer {address} on UDP port {args.port}, and ping is not possible here. "
                           "Check the cable, the address, the router and the service.")  # fmt: skip
            print(f"2. Path: FAIL, {path.text}")
            start = "The name is correct, but the" if is_name else "The"
            return 4, f"{start} computer {address} cannot be reached: {path.text}. Check the cable, the address and the router."
        # An answer of the service, or the message "port unreachable" of the computer: the path is good.
        print(f"2. Path: OK, but {path.text} to ping" if path.is_possible else f"2. Path: OK, the computer answers in step 3. No ping: {path.text}")
    if found.refused and not found.round_trips_us:
        print(f"3. Service: FAIL, UDP port {args.port} is closed (ICMP port unreachable)")
        return 5, f"{name} computer answers, but nothing listens on UDP port {args.port}."
    if not found.round_trips_us:
        print(f"3. Service: FAIL, no PULL_ACK from UDP port {args.port}")
        return 5, f"{name} computer answers to ping, but not on UDP port {args.port}: a firewall, a wrong port or a stopped service."
    count = len(found.round_trips_us)
    print(f"3. Service: OK, PULL_ACK from UDP port {args.port}")

    round_trip = round(statistics.median(found.round_trips_us))
    result = delay(round_trip, args.rx1_delay, args.lead_time, args.server_time)
    beside = "" if path.average_ms is None else f", {path.average_ms:.1f} ms with ping"
    print(f"4. Delay: round trip {round_trip / 1000:.1f} ms (median of {count}{beside}). RX1 needs less than "
          f"{result.rx1_limit_us / 1000:.1f} ms, RX2 less than {result.rx2_limit_us / 1000:.1f} ms")  # fmt: skip
    note = " The computer does not answer to ping, which is not an error." if path.average_ms is None and path.is_possible else ""
    return result.code, CONCLUSIONS[result.window] + note


def main() -> int:
    parser = argparse.ArgumentParser(description="Which part of the link to the server is broken: name, path, service or delay?")
    parser.add_argument("server", metavar="SERVER", help="name or IPv4 address of the server")
    parser.add_argument("--port", type=port_number, default=1700, help="UDP port of the service (default: 1700)")
    parser.add_argument("--dns", type=dns_address, metavar="ADDRESS[:PORT]", help="DNS server (default: the first of /etc/resolv.conf)")
    parser.add_argument("-R", dest="rx1_delay", type=int, choices=range(1, 16), default=1, metavar="SECONDS",
                        help="delay of the window RX1, from 1 to 15 (default: 1)")  # fmt: skip
    parser.add_argument("-m", dest="lead_time", type=positive_us, default="42.5", metavar="MS",
                        help="time that the gateway needs before a transmission (default: 42.5)")  # fmt: skip
    parser.add_argument("--server-time", type=positive_us, default="341", metavar="MS",
                        help="time of the server for one answer. Default: 341, for ChirpStack 4.20.1 with its default "
                             "settings (median of the experiment E1, data/e1/limits.csv)")  # fmt: skip
    parser.add_argument("--gateway-eui", type=parse_eui, default=parse_eui("d15c0000000000ff"),
                        help="EUI in the PULL_DATA (default: d15c0000000000ff). Never the one of a gateway that works: "
                             "the server sends the answers of a gateway to the last address that used its EUI")  # fmt: skip
    args = parser.parse_args()
    try:
        address, query = str(ipaddress.IPv4Address(args.server)), b""
    except ValueError:
        try:
            query = dns_query(args.server, secrets.randbelow(2**16))
        except ValueError as exc:
            parser.error(f"SERVER: {exc}")

    if query:
        try:
            address = find_address(args.server, query, args.dns)
        except DnsError as exc:
            print(exc)
            return 3
    else:
        print(f"1. Name: not necessary, {address} is an address")
    code, conclusion = diagnosis(address, bool(query), args)
    print(conclusion)
    return code


if __name__ == "__main__":
    sys.exit(main())
