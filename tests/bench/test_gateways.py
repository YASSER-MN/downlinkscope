#!/usr/bin/env python3
"""test_gateways.py - tests of the complete simulated gateway (refsim.py), without the bench and without waiting.

The class World takes the place of the clock, the network and the server. Only the standard library
is necessary. 'make test' builds build/libgateway.so first.
Usage: test_gateways.py (from the root of the repository)
"""

import base64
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
import re
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROGRAM = ROOT / os.environ.get("DLS_PROGRAM", "build/downlinkscope")
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import campaign  # noqa: E402
import event_bytes  # noqa: E402
import plan  # noqa: E402
import refsim  # noqa: E402
import settings  # noqa: E402
import test_queue  # noqa: E402
import validate  # noqa: E402

FIRST, SECOND, SERVER = "10.10.1.2", "10.10.1.3", "10.10.2.2"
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
        self.world.capture.append((self.world.time_ns() // US, self.source, SERVER, data))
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

    def __init__(self, up_ms, down_ms=None, counter_check=True):
        """The delays in ms: address of the gateway, delay. counter_check: a repeated frame gets no answer (F21)."""
        self.counter_check = counter_check
        self.capture = []  # time in us, source, destination, datagram: what a capture at the gateways contains
        self.up_ms = up_ms
        self.down_ms = down_ms or up_ms
        self.ns = 4_290 * S
        self.events = []
        self.number = itertools.count()
        self.tokens = itertools.count(0x1000)
        self.sent = []
        self.second_orders = {}
        self.events_text = ""  # what a client of the broker writes (bench.sh events)
        self.statuses = {}  # token: gateway and answers of an order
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
        def arrive():
            endpoint.inbox.append(data)
            self.capture.append((self.time_ns() // US, SERVER, endpoint.source, data))

        self.after(self.down_ms[endpoint.source] * MS, arrive)

    def receive(self, endpoint, data):
        kind, token = data[3], data[1:3]
        if kind == refsim.PULL_DATA:
            self.answer(endpoint, b"\x02" + token + bytes([refsim.PULL_ACK]))
        elif kind == refsim.PUSH_DATA:
            self.answer(endpoint, b"\x02" + token + bytes([refsim.PUSH_ACK]))
            for rxpk in json.loads(data[12:]).get("rxpk", []):
                self.uplink(endpoint, rxpk)
        elif kind == refsim.TX_ACK:
            error = json.loads(data[12:])["txpk_ack"]["error"] if data[12:] else "NONE"
            statuses = self.statuses[token]
            statuses.append(validate.STATUSES.index(error))
            second = self.second_orders.pop(token, None)
            if error != "NONE" and second is not None:
                self.after(1 * MS, lambda: self.answer(endpoint, second))
            else:  # the end: a window without an order has the status 0
                answers = (statuses + [0])[:2]
                self.events_text += event_bytes.ack(int.from_bytes(token, "big"), *answers, gateway=data[4:12].hex())

    def uplink(self, endpoint, rxpk):
        if not self.counter_check and self.ns - self.copies.get(rxpk["data"], (self.ns,))[0] > 400 * MS:
            del self.copies[rxpk["data"]]
        first, copies = self.copies.setdefault(rxpk["data"], (self.ns, []))
        if self.ns - first <= 200 * MS:
            copies.append((endpoint, rxpk))
        if len(copies) == 1 and self.ns == first:
            self.after(self.P_MS * MS, lambda: self.order(*max(copies, key=lambda copy: copy[1]["lsnr"])))

    def order(self, endpoint, rxpk):
        number = next(self.tokens)
        token = number.to_bytes(2, "big")
        self.statuses[token] = []
        gateway = {FIRST: EUI, SECOND: EUI2}[endpoint.source]
        self.events_text += event_bytes.down(number, rxpk["tmst"], gateway=gateway)
        # An ACK: type, address of the device, ACK bit, counter, signature
        frame = b"\x60" + base64.b64decode(rxpk["data"])[1:5] + b"\x20" + token + bytes(4)
        first, second = (
            b"\x02" + token + bytes([refsim.PULL_RESP]) + json.dumps({"txpk": {
                "tmst": (rxpk["tmst"] + seconds * 10**6) % 2**32, "freq": 868.1, "modu": "LORA", "datr": datr,
                "codr": "4/5", "size": len(frame), "data": base64.b64encode(frame).decode(),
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
         "9443fda8dc50bade94f47eb125ceaf33c31e822619a78c4e19eb3622b1e40e9c"),
        ("RX2", 380, ("--count", 24, "--gap", 0.7),
         "f46e451b7c2f7085ae9530854b9e36e981cad7cb8da66bc840b04158fc063c25"),
        ("LOST", 500, ("--count", 5, "--gap", 2.2, "--first-fcnt", 7),
         "0f451d449d2b83941a1873d02abea18e3658585d94c222d6983b1ccce06fb592"),
        ("packet_forwarder", 311, ("--count", 5, "--gap", 2.2, "--min-lead-us", 32500),
         "0aab9ce663597d6924d0b2d9143984750fb0cc37c8b30abad5ac71e9c3a60fee"),
        ("random times", 100, ("--duration", 60, "--seed", 3, "--devices", 5, "--drain", 4),
         "7f8396462ba4110c87b700fa641c1876c4691d101cb09652b1b34740c5bba762"),
    ]  # fmt: skip

    def test_same_output(self):
        for name, delay_ms, options, expected in self.RUNS:
            with self.subTest(name=name):
                world = World({FIRST: delay_ms})
                log, packets = run_program(world, *options)
                sent = "".join(f"{time} {data.hex()}\n" for time, _, data in world.sent)
                self.assertEqual(hashlib.sha256((sent + log + packets).encode()).hexdigest(), expected, log)


def write_capture(world, path):
    """A pcap file with Ethernet, IPv4 and UDP. The port of the server is 1700."""
    with path.open("wb") as handle:
        handle.write(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 65535, 1))
        for time, source, destination, data in world.capture:
            ports = (1700, 40000) if source == SERVER else (40000, 1700)
            udp = struct.pack(">HHHH", *ports, 8 + len(data), 0) + data
            ip = struct.pack(">BBHHHBBH", 0x45, 0, 20 + len(udp), 0, 0, 64, 17, 0)
            frame = bytes(12) + b"\x08\x00" + ip + socket.inet_aton(source) + socket.inet_aton(destination) + udp
            handle.write(struct.pack("<IIII", time // 10**6, time % 10**6, len(frame), len(frame)) + frame)


def run_tool(world, *options):
    """The text and the CSV lines of the tool for this world."""
    with tempfile.TemporaryDirectory() as name:
        folder = pathlib.Path(name)
        write_capture(world, folder / "run.pcap")
        command = [PROGRAM, "-r", folder / "run.pcap", "-o", folder / "tool.csv", *options]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        return result.stdout, table((folder / "tool.csv").read_text(encoding="ascii"))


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


class Status(unittest.TestCase):
    """The report of the gateway each 30 s, with the fields of lora_pkt_fwd.c."""

    def reports(self, world):
        """Each report: time in s after the first datagram, source, fields."""
        found = [
            (time - world.sent[0][0], source, json.loads(data[12:])["stat"])
            for time, source, data in world.sent
            if data[3] == refsim.PUSH_DATA and b'"stat": {' in data
        ]
        return [(time / 10**6, source, stat) for time, source, stat in found]

    def test_fields(self):
        """38 uplinks in 84 s, each one with an order for RX1. Each number starts again after a report."""
        world = World({FIRST: 40})
        run_program(world, "--stat", "--count", 38, "--gap", 2.2)
        reports = self.reports(world)
        self.assertEqual([round(time, 3) for time, _, _ in reports], [30, 60])
        before = 0
        for time, _, stat in reports:
            sent = [uplink[0] - world.sent[0][0] for uplink in uplinks_of(world)]
            uplinks = sum(before <= moment < time * 10**6 for moment in sent)
            self.assertEqual({name: stat[name] for name in ("rxnb", "rxok", "rxfw")}, dict.fromkeys(("rxnb", "rxok", "rxfw"), uplinks))
            # The order comes 420 ms after the uplink, and the gateway takes it 960 to 970 ms after it.
            self.assertEqual(stat["dwnb"], sum(before <= moment + 420_000 < time * 10**6 for moment in sent))
            self.assertEqual(stat["txnb"], sum(before <= moment + 965_000 < time * 10**6 for moment in sent))
            self.assertEqual(stat["ackr"], 100)
            self.assertRegex(stat["time"], r"^20\d\d-\d\d-\d\d \d\d:\d\d:\d\d GMT$")
            before = time * 10**6
        self.assertEqual(list(reports[0][2]), ["time", "rxnb", "rxok", "rxfw", "ackr", "dwnb", "txnb"])

    def test_slow_push_ack(self):
        """The gateway waits for the PUSH_ACK for 100 ms only (F27)."""
        for delay_ms, expected in ((49, 100), (51, 0)):
            world = World({FIRST: delay_ms})
            run_program(world, "--stat", "--count", 30, "--gap", 2.2)
            self.assertEqual([stat["ackr"] for _, _, stat in self.reports(world)], [expected] * 2)

    def test_two_gateways(self):
        world = World({FIRST: 50, SECOND: 60})
        run_program(world, "--stat", "--count", 30, "--gap", 2.2, "--second-gateway", EUI2, "--signal", "8,1")
        reports = self.reports(world)
        self.assertEqual([source for _, source, _ in reports], [FIRST, SECOND] * 2)
        self.assertEqual([stat["txnb"] > 0 for _, _, stat in reports], [True, False] * 2)
        self.assertTrue(all(stat["rxnb"] > 12 for _, _, stat in reports))

    def test_tool(self):
        """The tool sees the difference between the accepted orders and those of the antenna: the busy radio."""
        world = World({FIRST: 380})
        log, _ = run_program(world, "--stat", "--count", 100, "--gap", 0.7)
        text, _ = run_tool(world, "-s")
        line = re.search(rf"^ +{EUI} +2 +(\S+) +(\d+) +(\d+) +(-?\d+)$", text, re.MULTILINE)
        self.assertIsNotNone(line, text)
        self.assertEqual(line[1], "30.000000")
        first, last = (time for time, _, _ in self.reports(world))
        start = int(table(log)[0]["tmst"])
        connected = (uplinks_of(world)[0][0] - world.sent[0][0]) / 10**6
        taken = {"SENT": 0, "EMITTING": 0}
        for row in table(log):
            time = connected + (int(row["tmst"]) - start) % 2**32 / 10**6 + 2 - 0.035
            taken[row["radio"]] += first < time <= last
        self.assertGreater(taken["EMITTING"], 10)
        self.assertEqual((int(line[2]), int(line[3]), int(line[4])), (sum(taken.values()), taken["SENT"], taken["EMITTING"]))

    def test_frames_that_count(self):
        """An order that another one replaces in the radio also counts: the original adds one after lgw_send()."""
        with contextlib.ExitStack() as stack:
            stack.enter_context(test_queue.quiet())
            radio = refsim.Radio(42_500)
            rows = [{}, {}, {}]
            for now, start, row in ((100_000, 500_000, rows[0]), (471_000, 520_000, rows[1]), (491_000, 550_000, rows[2])):
                radio.looks(now)
                txpk = {"tmst": start, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "size": 12}
                self.assertEqual(radio.order(now, txpk, row)[0], "NONE")
            radio.looks(550_000)
            self.assertEqual([row["radio"] for row in rows], ["OVERWRITTEN", "SENT", "EMITTING"])
            self.assertEqual(radio.taken, 2)


class Pause(unittest.TestCase):
    """The bridge on the gateway answers PULL_DATA before the server can send it an order."""

    def test_first_uplink(self):
        for options, pause in (((), 0), (("--pause", 4.6), 4.6)):
            world = World({FIRST: 10})
            log, _ = run_program(world, "--count", 5, "--gap", 2.2, *options)
            connected = world.sent[0][0] + 20_000
            self.assertAlmostEqual(uplinks_of(world)[0][0] - connected, pause * 10**6, delta=2)
            self.assertEqual([row["result"] for row in table(log)], ["RX1"] * 5)

    def test_long_pause(self):
        """The gateway sends its PULL_DATA each 10 s also during the pause."""
        world = World({FIRST: 10})
        run_program(world, "--count", 1, "--pause", 25)
        first = uplinks_of(world)[0][0]
        self.assertEqual(sum(data[3] == refsim.PULL_DATA and time < first for time, _, data in world.sent), 3)


class Repeated(unittest.TestCase):
    """The device gets no answer, and sends the same frame again."""

    OPTIONS = ("--count", 20, "--gap", 2.2, "--repeat", 1, "--repeat-after", 3)

    def pairs(self, world):
        frames = {}
        for time, _, _, _, rxpk in uplinks_of(world):
            frames.setdefault(rxpk["data"], []).append(time)
        return list(frames.values())

    def test_same_bytes(self):
        world = World({FIRST: 500})
        log, _ = run_program(world, *self.OPTIONS)
        pairs = self.pairs(world)
        self.assertEqual({len(times) for times in pairs}, {2})
        self.assertEqual({second - first for first, second in pairs}, {3_000_000})
        starts = [times[0] - pairs[0][0] for times in pairs]
        self.assertEqual(starts, [number * 2_200_000 for number in range(20)])
        self.assertEqual(len(table(log)), 40)

    def test_with_the_check_of_the_counter(self):
        """No second answer (F21). The tool counts 40 frames: a repetition is not a copy."""
        for delay_ms, first in ((100, "RX1"), (500, "LOST")):
            with self.subTest(delay_ms=delay_ms):
                world = World({FIRST: delay_ms})
                log, _ = run_program(world, *self.OPTIONS)
                results = [row["result"] for row in table(log)]
                self.assertEqual((results.count(first), results.count("NO_ORDER")), (20, 20))
                self.assertEqual([row["class"] for row in run_tool(world)[1]], results)

    def test_without_the_check(self):
        world = World({FIRST: 100}, counter_check=False)
        log, _ = run_program(world, *self.OPTIONS)
        self.assertEqual([row["result"] for row in table(log)], ["RX1"] * 40)

    def test_several_repetitions(self):
        world = World({FIRST: 100})
        run_program(world, "--count", 3, "--gap", 2.2, "--repeat", 2, "--repeat-after", 4.5)
        self.assertEqual([[b - a for a, b in itertools.pairwise(times)] for times in self.pairs(world)], [[4_500_000] * 2] * 3)

    def test_wrong_options(self):
        """A device listens until the end of its second window: it does not send again before R + 1 s."""
        for options in (("--repeat", 1), ("--repeat-after", 3), ("--repeat", 1, "--repeat-after", 2), ("--repeat", 0, "--repeat-after", 3),
                        ("--repeat", 1, "--repeat-after", 3, "--duration", 20, "--seed", 1)):  # fmt: skip
            with self.subTest(options=options), self.assertRaises(SystemExit) as stop:
                run_program(World({FIRST: 0}), *options)
            self.assertEqual(stop.exception.code, 2)


class Compared(unittest.TestCase):
    """validate.check_run() for complete runs with the new options: the tool, the log and the events agree."""

    TWO = ("--second-gateway", EUI2, "--signal=-1,8")

    def files(self, world, *options, env=None, devices=8):
        """The files of a run, as run.sh writes them. env: what is not the same as for one gateway."""
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        base = folder / "a"
        log, packets = run_program(world, *options, devices=devices)
        write_capture(world, folder / "a.pcap")
        subprocess.run([PROGRAM, "-r", folder / "a.pcap", "-o", folder / "a.tool.csv"], check=True, capture_output=True)
        for suffix, text in ((".gateway.csv", log), (".packets.csv", packets), (".events.txt", world.events_text)):
            (folder / f"a{suffix}").write_text(text, encoding="ascii")

        def round_trip(address):
            value = world.up_ms[address] + world.down_ms[address]
            return {"min": value, "avg": value, "max": value, "mdev": 0}

        content = {"delay_ms": world.up_ms[FIRST], "loss_pct": 0, "uplinks": 20, "rx1_delay_s": 1, "round_trip_ms": round_trip(FIRST)}
        if SECOND in world.up_ms:
            content |= {"second_delay_ms": world.up_ms[SECOND], "second_round_trip_ms": round_trip(SECOND)}
        (folder / "a.json").write_text(json.dumps(content | (env or {})), encoding="ascii")
        return base

    def run_two(self, fast_ms, slow_ms, *options, env=None):
        world = World({FIRST: fast_ms, SECOND: slow_ms})
        return self.files(world, "--count", 20, "--gap", 2.2, *self.TWO, *options, env=env)

    def good(self, base):
        line, differences, details = validate.check_run(base, PROGRAM)
        self.assertEqual(differences, {"packets": [], "uplinks": [], "events": []})
        self.assertIsNone(details["token_case"])
        self.assertEqual((line["events_missing"], line["malformed"], line["clock_spread_us"]), (0, 0, 0))
        return line

    def change(self, base, suffix, old, new):
        path = base.with_name(f"a{suffix}")
        text = path.read_text(encoding="ascii")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="ascii")

    def differences(self, base):
        return {name: found for name, found in validate.check_run(base, PROGRAM)[1].items() if found}

    def test_two_gateways(self):
        """p is the time of the server alone, also if the order takes another way than the first copy."""
        for fast, slow, expected in ((50, 240, "RX1"), (50, 260, "RX1"), (290, 330, "RX2"), (290, 500, "RX1"), (290, 480, "LOST")):
            with self.subTest(fast=fast, slow=slow):
                line = self.good(self.run_two(fast, slow))
                self.assertEqual((line["uplinks"], line[expected], line["COPY"], line["not_received"]), (40, 20, 20, 0))
                self.assertEqual((line["p_min_ms"], line["p_max_ms"]), ("340.000", "340.000"))
                self.assertIn((line["p2_min_ms"], line["p2_max_ms"]), {("1.000", "1.000"), ("", "")})
                self.assertEqual(line["lead_max_us"] == "", False)

    def test_one_gateway(self):
        line = self.good(self.files(World({FIRST: 380}), "--count", 20, "--gap", 2.2))
        self.assertEqual((line["RX2"], line["COPY"], line["not_received"], line["p_50_ms"]), (20, 0, 0, "340.000"))

    def test_two_directions(self):
        """The first order crosses each direction one time, and the round trip is their sum."""
        line = self.good(self.files(World({FIRST: 100}, {FIRST: 510}), "--count", 20, "--gap", 2.2))
        self.assertEqual((line["RX1"] + line["RX2"], line["p_50_ms"]), (20, "340.000"))

    def test_half_duplex(self):
        """The tool cannot see an uplink that the gateway did not hear, and this is not a difference."""
        world = World({FIRST: 380})
        base = self.files(world, "--half-duplex", "--count", 40, "--gap", 0.7, env={"uplinks": 40, "half_duplex": 1})
        line = self.good(base)
        self.assertGreater(line["not_received"], 15)
        self.assertEqual(line["uplinks"] + line["not_received"], 40)
        self.change(base, ".gateway.csv", "NOT_RECEIVED", "NO_ORDER")
        self.assertIn("uplinks", self.differences(base))

    def test_half_duplex_without_the_option(self):
        base = self.files(World({FIRST: 380}), "--half-duplex", "--count", 40, "--gap", 0.7, env={"uplinks": 40})
        self.assertIn("NOT_RECEIVED", self.differences(base)["uplinks"][-1])

    def test_repeated_frame(self):
        for check, results in ((True, (20, 20)), (False, (40, 0))):
            world = World({FIRST: 100}, counter_check=check)
            options = ("--count", 20, "--gap", 2.2, "--repeat", 1, "--repeat-after", 3)
            line = self.good(self.files(world, *options, env={"repeat": 1, "repeat_after_s": 3}))
            self.assertEqual((line["uplinks"], line["RX1"], line["NO_ORDER"], line["COPY"]), (40, *results, 0))

    def test_everything(self):
        """Both gateways hear each frame, and one answers at SF12. This one does not hear the repetition after 3.1 s,
        so the other one has the only copy, and no order."""
        world = World({FIRST: 380, SECOND: 390})
        options = ("--count", 20, "--gap", 5, "--half-duplex", "--stat", "--repeat", 1, "--repeat-after", 3.1, *self.TWO)
        line = self.good(self.files(world, *options, env={"repeat": 1, "repeat_after_s": 3.1, "half_duplex": 1}))
        self.assertEqual((line["uplinks"], line["not_received"]), (60, 20))
        self.assertEqual((line["RX2"], line["NO_ORDER"], line["COPY"]), (20, 20, 20))

    def test_no_copy_with_an_answer(self):
        """The repetition gets no second answer. The first copy keeps NO_ORDER, the other one is a COPY."""
        world = World({FIRST: 50, SECOND: 60})
        options = ("--count", 20, "--gap", 5, "--repeat", 1, "--repeat-after", 3, *self.TWO)
        line = self.good(self.files(world, *options, env={"repeat": 1, "repeat_after_s": 3}))
        self.assertEqual((line["uplinks"], line["RX1"], line["NO_ORDER"], line["COPY"]), (80, 20, 20, 40))

    def test_wrong_class_of_a_copy(self):
        """The rule of section 13 is calculated again from the log."""
        base = self.run_two(290, 330)
        self.change(base, ".tool.csv", ",COPY,", ",NO_ORDER,")
        self.assertEqual(list(self.differences(base)), ["uplinks"])
        base = self.run_two(290, 330)
        self.change(base, ".gateway.csv", ",RX2,TOO_LATE,NONE,", ",LOST,TOO_LATE,TOO_LATE,")
        self.assertIn("uplinks", self.differences(base))

    def test_wrong_gateway(self):
        """The same tmst and the same answers, but at the other gateway."""
        base = self.run_two(290, 330)
        self.change(base, ".events.txt", f"gateway/{EUI2}/command", f"gateway/{EUI}/command")
        self.assertEqual(list(self.differences(base)), ["events"])
        base = self.run_two(290, 330)
        self.change(base, ".events.txt", f"gateway/{EUI2}/event", f"gateway/{EUI}/event")
        self.assertEqual(self.differences(base).keys(), {"events"})
        base = self.run_two(290, 330)
        self.change(base, ".packets.csv", f",{EUI2}\n", f",{EUI}\n")
        self.assertEqual(list(self.differences(base)), ["packets"])

    def test_missing_copies(self):
        base = self.run_two(290, 330)
        path = base.with_name("a.gateway.csv")
        lines = path.read_text(encoding="ascii").splitlines()
        path.write_text("\n".join(line for line in lines if not line.endswith(EUI2)) + "\n", encoding="ascii")
        self.assertIn("the run has 40 uplinks", self.differences(base)["uplinks"][-1])

    def test_radio_of_each_gateway(self):
        """Each gateway has its own busy radio, and the number of the boundary cases is the sum."""
        world = World({FIRST: 380, SECOND: 385})
        line = self.good(self.files(world, "--count", 40, "--gap", 0.7, "--second-gateway", EUI2, env={"uplinks": 40}))
        self.assertGreater(line["radio_busy"], 10)
        self.assertEqual(line["radio_busy"] + line["sent"], 40)

    def test_settings_of_the_capture(self):
        """The order belongs to the copy of its gateway: the other copy has another counter."""
        base = self.run_two(290, 330)
        packets = validate.check_run(base, PROGRAM)[2]["packets"]
        self.assertEqual(settings.orders_of_capture(packets), {(1.0, 7): 20, (2.0, 12): 20})

    def test_line_of_the_results(self):
        """runs.csv: the same p as in the validation, the copies, and the second round trip."""
        base = self.run_two(290, 330)
        run = plan.complete(dict.fromkeys(plan.FIELDS, "") | {"run": "a", "rx_window": "0", "delay_ms": "290", "second_delay_ms": "330"})
        env = json.loads(base.with_name("a.json").read_text(encoding="ascii"))
        env |= {"date": "", "load_average": "", "commit": "", "modified": False}
        line = validate.check_run(base, PROGRAM)[0]
        tool = validate.read_csv(base.with_name("a.tool.csv"))
        result = campaign.result_line(run, env, line, tool, 1, {"seen_capture": "", "seen_mqtt": ""})
        self.assertEqual(list(result), campaign.FIELDS)
        names = ("RX2", "COPY", "not_received", "p_50_ms", "p2_50_ms", "round_trip_avg_ms", "second_round_trip_avg_ms")
        self.assertEqual([result[name] for name in names], [20, 20, 0, "340.000", "1.000", 580, 660])

    def test_bridge_on_the_gateway(self):
        """The refusal does not cross the link, so p2 has no round trip in it."""
        world = World({FIRST: 0})
        world.P_MS = 970  # the order for RX1 is late
        base = self.files(world, "--count", 20, "--gap", 2.2)
        env = base.with_name("a.json")
        content = json.loads(env.read_text(encoding="ascii"))
        for bridge, p2 in (({}, "-599.000"), ({"bridge": "gateway"}, "1.000")):
            env.write_text(json.dumps(content | {"round_trip_ms": {"avg": 600}} | bridge), encoding="ascii")
            base.with_name("a.gw0.cap").write_bytes(bytes(24))
            self.assertEqual(validate.check_run(base, PROGRAM)[0]["p2_50_ms"], p2)

    def test_two_bridges(self):
        """With the bridge on the gateway, no datagram crosses the link: a second capture must have only its header."""
        base = self.files(World({FIRST: 0}), "--count", 20, "--gap", 2.2, env={"bridge": "gateway"})
        with self.assertRaises(OSError):
            self.differences(base)
        for size, names in ((24, []), (25, ["packets"]), (0, ["packets"])):
            base.with_name("a.gw0.cap").write_bytes(bytes(size))
            self.assertEqual(list(self.differences(base)), names)


class TokensOfTwoGateways(unittest.TestCase):
    """Fact F16 with two gateways: the bridge has one list of tokens for all of them."""

    ROUND_TRIPS = {EUI: 100_000, EUI2: 700_000}

    def packets(self, *lines):
        addresses = {EUI: f"{FIRST}:40000", EUI2: f"{SECOND}:40001"}
        text = "".join(f"   0.{number:06} PULL_DATA {address} > {SERVER}:1700 token=0000 gw={eui}\n"
                       for number, (eui, address) in enumerate(addresses.items()))  # fmt: skip
        for time, kind, eui, more in lines:
            ways = (f"{SERVER}:1700", addresses[eui]) if kind == "PULL_RESP" else (addresses[eui], f"{SERVER}:1700")
            text += f"{time:11.6f} {kind:9} {ways[0]} > {ways[1]} token={more}\n"
        return validate.read_verbose(text)

    def case(self, second_order, round_trips=None):
        packets = self.packets(
            (1.0, "PUSH_DATA", EUI, f"0001 gw={EUI} rxpk=0 addr=00d15000 fcnt=1 tmst=1000"),
            (1.1, "PUSH_DATA", EUI2, f"0001 gw={EUI2} rxpk=0 addr=00d15001 fcnt=2 tmst=1000"),
            (1.5, "PULL_RESP", EUI, "8959 txpk addr=00d15000 tmst=1001000"),
            (1.6, "TX_ACK", EUI, f"8959 gw={EUI} error=NONE"),
            (second_order, "PULL_RESP", EUI2, "8959 txpk addr=00d15001 tmst=1001000"),
        )
        found = {"packets": [], "uplinks": [], "events": [f"uplink with tmst 1000 of {EUI2}: class: event 'RX1', tool 'LOST'"]}
        return validate.token_case(packets, found, 1, self.ROUND_TRIPS if round_trips is None else round_trips)

    def test_same_token(self):
        """The TX_ACK needs 50 ms to the bridge, and the other order needed 350 ms from it: 400 ms together."""
        self.assertEqual(self.case(1.999), "token case (F16): the token 8959 for 00d15000/1 and 00d15001/2")
        self.assertIsNone(self.case(2.001))

    def test_bridge_on_the_gateway(self):
        self.assertIsNone(self.case(1.7, 0))


if __name__ == "__main__":
    unittest.main()
