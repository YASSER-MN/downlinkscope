#!/usr/bin/env python3
"""test_gateways.py - tests of the complete simulated gateway (refsim.py), without the bench and without waiting.

The class World takes the place of the clock, the network and the server. Only the standard library
is necessary. 'make test' builds build/libgateway.so first.
Usage: test_gateways.py (from the root of the repository)
"""

import contextlib
import csv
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
import test_queue  # noqa: E402

FIRST, SECOND = "10.10.1.2", "10.10.1.3"
EUI, EUI2 = "d15c000000000001", "d15c000000000002"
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
    1 ms after a refusal the order for RX2, with the same token. If copies of a frame come in 200 ms, the
    one with the best signal gets the order, and a later copy gets nothing (F17)."""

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
        self.copies = {}  # frame: time of the first copy, copies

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
                self.uplink(endpoint, rxpk)
        elif kind == refsim.TX_ACK and data[12:]:
            second = self.second_orders.pop(token, None)
            if second is not None:
                self.after(1 * MS, lambda: self.answer(endpoint, second))

    def uplink(self, endpoint, rxpk):
        first, copies = self.copies.setdefault(rxpk["data"], (self.ns, []))
        if self.ns - first <= 200 * MS:
            copies.append((endpoint, rxpk))
        if len(copies) == 1 and self.ns == first:
            self.after(self.P_MS * MS, lambda: self.order(*max(copies, key=lambda copy: copy[1]["lsnr"])))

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


def table(text):
    return list(csv.DictReader(io.StringIO(text)))


def uplinks_of(world):
    """Each PUSH_DATA with an uplink: time in us, address, EUI, token, rxpk."""
    return [
        (time, source, data[4:12].hex(), data[1:3], json.loads(data[12:])["rxpk"][0])
        for time, source, data in world.sent
        if data[3] == refsim.PUSH_DATA and b"rxpk" in data
    ]


class TwoGateways(unittest.TestCase):
    OPTIONS = ("--count", 10, "--gap", 2.2, "--second-gateway", EUI2)

    def run_two(self, fast_ms, slow_ms, *options):
        world = World({FIRST: fast_ms, SECOND: slow_ms})
        log, packets = run_program(world, *self.OPTIONS, *options)
        return world, table(log), table(packets)

    def test_one_frame_two_copies(self):
        """The same bytes at the same moment, from two addresses, with two counters."""
        world, _, _ = self.run_two(50, 240, "--signal=-1,8")
        copies = uplinks_of(world)
        self.assertEqual(len(copies), 20)
        differences = set()
        for left, right in zip(copies[::2], copies[1::2], strict=True):
            self.assertEqual(left[0], right[0])
            self.assertEqual((left[1:3], right[1:3]), ((FIRST, EUI), (SECOND, EUI2)))
            self.assertNotEqual(left[3], right[3])
            self.assertEqual((left[4]["lsnr"], right[4]["lsnr"]), (-1, 8))
            differences.add((right[4]["tmst"] - left[4]["tmst"]) % 2**32)
            for rxpk in (left[4], right[4]):
                del rxpk["lsnr"], rxpk["tmst"]
            self.assertEqual(left[4], right[4])
        self.assertEqual(differences, {1_234_567_890})

    def test_normal_signal(self):
        world, _, _ = self.run_two(50, 60)
        self.assertEqual({copy[4]["lsnr"] for copy in uplinks_of(world)}, {8})

    def test_log(self):
        """One line for each copy. The lead of the order: 1000 - fast - 340 - the gateway of the order."""
        for fast, slow, answering, lead_ms in ((50, 240, EUI2, 370), (50, 260, EUI, 560), (290, 330, EUI2, 40)):
            with self.subTest(fast=fast, slow=slow):
                _, log, _ = self.run_two(fast, slow, "--signal=-1,8")
                self.assertEqual([row["gateway"] for row in log], [EUI, EUI2] * 10)
                self.assertEqual([row["f_cnt"] for row in log[::2]], [row["f_cnt"] for row in log[1::2]])
                for row in log:
                    if row["gateway"] != answering:
                        self.assertEqual((row["result"], row["error_rx1"], row["radio"]), ("NO_ORDER", "", ""))
                    elif lead_ms > 42.5:
                        self.assertEqual((row["result"], row["lead_us_rx1"], row["radio"]), ("RX1", str(lead_ms * 1000), "SENT"))
                    else:
                        self.assertEqual((row["result"], row["error_rx1"], row["error_rx2"]), ("RX2", "TOO_LATE", "NONE"))

    def test_packet_log(self):
        """Each datagram with its gateway, in the order of each gateway."""
        world, _, packets = self.run_two(50, 240)
        self.assertEqual({row["gateway"] for row in packets}, {EUI, EUI2})
        for source, eui in ((FIRST, EUI), (SECOND, EUI2)):
            sent = [(data[1:3].hex(), str(len(data))) for _, address, data in world.sent if address == source]
            rows = [(row["token"], row["bytes"]) for row in packets if row["gateway"] == eui and row["direction"] == "sent"]
            self.assertEqual(rows, sent)
            kinds = [row["type"] for row in packets if row["gateway"] == eui]
            self.assertEqual(kinds.count("PULL_DATA"), kinds.count("PULL_ACK"))
            self.assertGreater(kinds.count("PULL_DATA"), 2)

    def test_wrong_options(self):
        for options in (("--signal", "1,2"), ("--second-gateway", EUI), ("--second-gateway", "12"),
                        ("--second-gateway", EUI2, "--signal", "1"), ("--second-gateway", EUI2, "--signal", "a,b")):  # fmt: skip
            with self.subTest(options=options), self.assertRaises(SystemExit) as stop:
                run_program(World({FIRST: 0, SECOND: 0}), "--count", 1, *options)
            self.assertEqual(stop.exception.code, 2)


class HalfDuplex(unittest.TestCase):
    """An uplink of 21 bytes at SF7 lasts 56.576 ms and ends at tmst."""

    UPLINK_US = 56_576

    def deaf(self, log, eui):
        """Calculated again, from the starts and the lengths of the frames that this gateway sent."""
        rows = [row for row in log if row["gateway"] == eui]
        ticks, last = 0, int(rows[0]["tmst"])
        times = []
        for row in rows:
            ticks, last = ticks + (int(row["tmst"]) - last) % 2**32, int(row["tmst"])
            times.append(ticks)
        frames = []
        for time, row in zip(times, rows, strict=True):
            if row["radio"] == "SENT":
                start = time + (1_000_000 if row["result"] == "RX1" else 2_000_000)
                frames.append((start, start + int(row["airtime_us"])))
        return [any(start < time and time - self.UPLINK_US < end for start, end in frames) for time in times]

    def check(self, world, *options, devices=8):
        log, _ = run_program(world, "--half-duplex", *options, devices=devices)
        log = [{"gateway": EUI} | row for row in table(log)]
        sent = {(eui, rxpk["tmst"]) for _, _, eui, _, rxpk in uplinks_of(world)}
        lost = {}
        for eui in {row["gateway"] for row in log}:
            rows = [row for row in log if row["gateway"] == eui]
            expected = self.deaf(log, eui)
            self.assertEqual([row["result"] == "NOT_RECEIVED" for row in rows], expected)
            for row, is_deaf in zip(rows, expected, strict=True):
                self.assertEqual((eui, int(row["tmst"])) in sent, not is_deaf)
                if is_deaf:
                    self.assertEqual((row["error_rx1"], row["error_rx2"], row["radio"], row["airtime_us"]), ("",) * 4)
            lost[eui] = sum(expected)
        return lost, len(log)

    def test_rx2(self):
        """One uplink each 0.7 s, and answers of 1.155 s: more than one half is not received."""
        lost, rows = self.check(World({FIRST: 380}), "--count", 40, "--gap", 0.7)
        self.assertEqual(rows, 40)
        self.assertGreater(lost[EUI], 15)

    def test_random_times(self):
        for delay_ms, seed in ((100, 1), (380, 1), (380, 2)):
            with self.subTest(delay_ms=delay_ms, seed=seed):
                lost, rows = self.check(World({FIRST: delay_ms}), "--duration", 300, "--seed", seed, devices=50)
                self.assertEqual(rows, 750)
                self.assertGreater(lost[EUI], 300 if delay_ms == 380 else 20)

    def test_only_the_gateway_that_transmits(self):
        options = ("--count", 40, "--gap", 0.7, "--second-gateway", EUI2, "--signal", "8,1")
        lost, rows = self.check(World({FIRST: 380, SECOND: 380}), *options)
        self.assertEqual(rows, 80)
        self.assertGreater(lost[EUI], 0)
        self.assertLess(lost[EUI2], lost[EUI])

    def test_limits(self):
        """Two frames, 500 to 541.216 ms and 600 to 641.216 ms. At 590 ms the radio already has the second one."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(test_queue.quiet())
            radio = refsim.Radio(42_500)
            for start in (500_000, 600_000):
                txpk = {"tmst": start, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "size": 12}
                self.assertEqual(radio.order(100_000, txpk, {})[0], "NONE")
            radio.looks(590_000)
            for begin, end, expected in (
                (400_000, 500_000, False), (400_000, 500_001, True), (541_215, 580_000, True), (541_216, 580_000, False),
                (510_000, 520_000, True), (541_216, 600_000, False), (550_000, 600_001, True), (400_000, 700_000, True),
            ):  # fmt: skip
                with self.subTest(begin=begin, end=end):
                    self.assertEqual(radio.transmits(begin, end), expected)

    def test_overwritten_frame(self):
        """A frame that another one replaced before its start was never on air. The one before stays known."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(test_queue.quiet())
            radio = refsim.Radio(42_500)
            for now, start in ((100_000, 400_000), (100_000, 500_000), (471_000, 520_000)):
                radio.looks(now)
                txpk = {"tmst": start, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "size": 12}
                self.assertEqual(radio.order(now, txpk, {})[0], "NONE")
            radio.looks(490_000)
            self.assertFalse(radio.transmits(500_000, 510_000))
            self.assertTrue(radio.transmits(510_000, 520_001))
            self.assertTrue(radio.transmits(441_215, 450_000))


if __name__ == "__main__":
    unittest.main()
