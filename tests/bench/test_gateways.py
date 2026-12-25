#!/usr/bin/env python3
"""test_gateways.py - tests of the complete simulated gateway (refsim.py), without the bench and without waiting.

The class World takes the place of the clock, the network and the server. Only the standard library
is necessary. 'make test' builds build/libgateway.so first.
Usage: test_gateways.py (from the root of the repository)
"""

import contextlib
import ctypes
import hashlib
import heapq
import io
import itertools
import json
import math
import os
import pathlib
import socket
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import refsim  # noqa: E402

FIRST = "10.10.1.2"
US, MS, S = 1_000, 1_000_000, 1_000_000_000  # in ns


class Endpoint:
    """The socket of a gateway."""

    def __init__(self, world):
        self.world = world
        self.source = FIRST
        self.inbox = []

    def bind(self, address):
        self.source = address[0]

    def connect(self, address):
        self.world.server_address = address

    def send(self, data):
        self.world.sent.append((self.world.ns // US, self.source, data))
        self.world.after(self.world.up_ms[self.source] * MS, lambda: self.world.receive(self, data))

    def recv(self, _):
        return self.inbox.pop(0)


class World:
    """refsim gets this object as its modules time, select and socket. The clock moves only in select(), so
    each run gives the same result. The counter of the gateway returns to 0 after 5 s.

    The server is a small one: PUSH_ACK and PULL_ACK at once, p ms after an uplink the order for RX1, and
    1 ms after a refusal the order for RX2, with the same token."""

    AF_INET, SOCK_DGRAM = socket.AF_INET, socket.SOCK_DGRAM
    P_MS = 340

    def __init__(self, up_ms, down_ms=None):
        """The delays in ms: address of the gateway, delay."""
        self.up_ms = up_ms
        self.down_ms = down_ms or up_ms
        self.ns = 4_290 * S
        self.events = []
        self.number = itertools.count()
        self.tokens = itertools.count(0x1000)
        self.sent = []
        self.second_orders = {}

    # The modules
    def monotonic_ns(self):
        return self.ns

    def monotonic(self):
        return self.ns / S

    def time_ns(self):
        return 1_800_000_000 * S + self.ns

    def socket(self, *_):
        return Endpoint(self)

    def select(self, read, _write, _errors, timeout):
        end = self.ns + math.ceil(timeout * S)
        while not any(endpoint.inbox for endpoint in read):
            if not self.events or self.events[0][0] > end:
                self.ns = end
                break
            self.ns, _, action = heapq.heappop(self.events)
            action()
        return [endpoint for endpoint in read if endpoint.inbox], [], []

    # The server
    def after(self, ns, action):
        heapq.heappush(self.events, (self.ns + ns, next(self.number), action))

    def answer(self, endpoint, data):
        self.after(self.down_ms[endpoint.source] * MS, lambda: endpoint.inbox.append(data))

    def receive(self, endpoint, data):
        kind, token = data[3], data[1:3]
        if kind == refsim.PULL_DATA:
            self.answer(endpoint, b"\x02" + token + bytes([refsim.PULL_ACK]))
        elif kind == refsim.PUSH_DATA:
            self.answer(endpoint, b"\x02" + token + bytes([refsim.PUSH_ACK]))
            for rxpk in json.loads(data[12:]).get("rxpk", []):
                self.after(self.P_MS * MS, lambda rxpk=rxpk: self.order(endpoint, rxpk))
        elif kind == refsim.TX_ACK and data[12:]:
            second = self.second_orders.pop(token, None)
            if second is not None:
                self.after(1 * MS, lambda: self.answer(endpoint, second))

    def order(self, endpoint, rxpk):
        token = next(self.tokens).to_bytes(2, "big")
        first, second = (
            b"\x02" + token + bytes([refsim.PULL_RESP]) + json.dumps({"txpk": {
                "tmst": (rxpk["tmst"] + seconds * 10**6) % 2**32, "freq": 868.1, "modu": "LORA", "datr": datr,
                "codr": "4/5", "size": 12, "data": "",
            }}).encode()
            for seconds, datr in ((1, "SF7BW125"), (2, "SF12BW125"))
        )  # fmt: skip
        self.second_orders[token] = second
        self.answer(endpoint, first)


def run_program(world, *options, devices=8):
    """refsim.main() in this world. The result: its log and its packet log."""
    with tempfile.TemporaryDirectory() as name:
        folder = pathlib.Path(name)
        table = "dev_eui,dev_addr,nwk_s_key,app_s_key\n"
        table += "".join(f"{number:016x},{0x00D15000 + number:08x},{number:032x},{0:032x}\n" for number in range(devices))
        (folder / "devices.csv").write_text(table, encoding="ascii")
        command = [
            "refsim.py", "--devices-file", str(folder / "devices.csv"), "--log", str(folder / "log.csv"),
            "--packets", str(folder / "packets.csv"), "--queue-log", os.devnull, *map(str, options),
        ]  # fmt: skip
        refsim.random.seed(1)
        errors = io.StringIO()
        sys.stdout.flush()
        output = os.dup(1)  # the program gives its descriptor 1 to the original code
        try:
            with (
                mock.patch.object(refsim, "time", world), mock.patch.object(refsim, "select", world),
                mock.patch.object(refsim, "socket", world), mock.patch.object(sys, "argv", command),
                mock.patch.object(refsim, "cmac", lambda key, data: hashlib.sha256(key + data).digest()[:16]),
                contextlib.redirect_stderr(errors),
            ):  # fmt: skip
                code = refsim.main()
        finally:
            ctypes.CDLL(None).fflush(None)  # the texts of the original code
            os.dup2(output, 1)
            os.close(output)
        if code != 0:
            raise AssertionError(f"refsim.py: exit code {code}: {errors.getvalue()}")
        return (folder / "log.csv").read_text(encoding="ascii"), (folder / "packets.csv").read_text(encoding="ascii")


class Unchanged(unittest.TestCase):
    """Without a new option, the program sends the same datagrams at the same times, and writes the same two
    logs, as the version that measured E1 to E10 (074aef9). The sums were made with that version."""

    RUNS = [
        ("RX1", 50, ("--count", 12, "--gap", 2.2),
         "c92bd8f430c4cc8e5359a534bf9bb5cd3e486a5d1598d2ebfbbf09a70ddc3081"),
        ("RX2", 380, ("--count", 24, "--gap", 0.7),
         "19398564682f4e72503ddd2de51f2b6b756c4a5e6c1f3d660c1765e52a6300ef"),
        ("LOST", 500, ("--count", 5, "--gap", 2.2, "--first-fcnt", 7),
         "96f5767af3e2c7ebad47854389090ba6600eb451ddad250274bf5dd30f34da01"),
        ("packet_forwarder", 311, ("--count", 5, "--gap", 2.2, "--min-lead-us", 32500),
         "0a83f62b81a5c665cb5d7798568f6ad1cc448f60278fa8c6bb02a328592fa405"),
        ("random times", 100, ("--duration", 60, "--seed", 3, "--devices", 5, "--drain", 4),
         "f0fef68c1bb47044a3840d4593c1ebf0c0b07e8060fa4e77f848e3163b2b266d"),
    ]  # fmt: skip

    def test_same_output(self):
        for name, delay_ms, options, expected in self.RUNS:
            with self.subTest(name=name):
                world = World({FIRST: delay_ms})
                log, packets = run_program(world, *options)
                sent = "".join(f"{time} {data.hex()}\n" for time, _, data in world.sent)
                self.assertEqual(hashlib.sha256((sent + log + packets).encode()).hexdigest(), expected, log)


if __name__ == "__main__":
    unittest.main()
