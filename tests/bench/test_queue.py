#!/usr/bin/env python3
"""test_queue.py - tests of the original queue of the gateway (semtech_queue.py), of refsim.py and of load.py.

'make test' builds build/libgateway.so first. Only the standard library is necessary.
Usage: test_queue.py (from the root of the repository)
"""

import argparse
import contextlib
import csv
import hashlib
import json
import os
import pathlib
import random
import re
import socket
import sys
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import load  # noqa: E402
import refsim  # noqa: E402
from semtech_queue import SemtechQueue  # noqa: E402

SEMTECH = ROOT / "third_party/semtech"
SF7, SF12, ACK = 7, 12, 12
START = 500_000


@contextlib.contextmanager
def quiet():
    """The original code writes each refusal on the standard output of the process."""
    sys.stdout.flush()
    saved = os.dup(1)
    with open(os.devnull, "w", encoding="ascii") as nothing:
        os.dup2(nothing.fileno(), 1)
    try:
        yield
    finally:
        os.dup2(saved, 1)
        os.close(saved)


class Original(unittest.TestCase):
    def test_files_are_not_changed(self):
        text = (SEMTECH / "VERSION").read_text(encoding="ascii")
        sums = dict(re.findall(r"^([0-9a-f]{64})  (\S+)$", text, re.MULTILINE))
        sums = {name: digest for digest, name in sums.items()}
        files = {path.name for path in SEMTECH.iterdir()} - {"VERSION"}
        self.assertEqual(files, set(sums))
        for name, digest in sums.items():
            self.assertEqual(hashlib.sha256((SEMTECH / name).read_bytes()).hexdigest(), digest, name)


class Queue(unittest.TestCase):
    def setUp(self):
        self.enterContext(quiet())

    def answer(self, now, lead):
        return SemtechQueue().order(now, now + lead, SF7, ACK)

    def test_lead_time(self):
        """m = 42.5 ms: requirement B2 of the specification, also when the counter returns to 0."""
        for now in (0, 2**31, 2**32 - 20_000, 2**32 - 1):
            self.assertEqual(self.answer(now, 42_500), "TOO_LATE")
            self.assertEqual(self.answer(now, 42_501), "NONE")

    def test_order_in_the_past(self):
        """The difference is unsigned: an order that is over looks like one that is far away."""
        self.assertEqual(self.answer(START, 512_000_000), "NONE")
        self.assertEqual(self.answer(START, 512_000_001), "TOO_EARLY")
        self.assertEqual(self.answer(START, -1), "TOO_EARLY")
        self.assertEqual(self.answer(START, 0), "TOO_LATE")

    def test_older_gateway(self):
        """packet_forwarder has 30 ms and not 40 ms in its sum: the same queue, 10 ms earlier."""
        for lead, expected in ((32_500, "TOO_LATE"), (32_501, "NONE")):
            self.assertEqual(SemtechQueue().order(START - 10_000, START + lead, SF7, ACK), expected)

    def test_collision(self):
        """Two acknowledgements at SF7 need more than 83.5 ms: 41 ms on air, 1.5 ms, 1 ms and 40 ms."""
        for gap, expected in ((83_500, "COLLISION_PACKET"), (83_501, "NONE")):
            for second in (START + gap, START - gap):
                queue = SemtechQueue()
                self.assertEqual(queue.order(0, START, SF7, ACK), "NONE")
                self.assertEqual(queue.order(0, second, SF7, ACK), expected, second)

    def test_collision_at_sf12(self):
        """The queue counts the time on air in whole milliseconds: 1155 and not 1155.072."""
        for gap, expected in ((1_197_500, "COLLISION_PACKET"), (1_197_501, "NONE")):
            queue = SemtechQueue()
            self.assertEqual(queue.order(0, START, SF12, ACK), "NONE")
            self.assertEqual(queue.order(0, START + gap, SF7, ACK), expected)

    def test_full_queue(self):
        queue = SemtechQueue()
        answers = [queue.order(0, START + number * 200_000, SF7, ACK) for number in range(33)]
        self.assertEqual(answers, ["NONE"] * 32 + ["COLLISION_PACKET"])

    def test_take(self):
        """The gateway takes an order less than 40 ms before its start, and one time."""
        queue = SemtechQueue()
        queue.order(0, START, SF7, ACK)
        self.assertIsNone(queue.take(START - 40_000))
        self.assertEqual(queue.take(START - 39_999), START)
        self.assertIsNone(queue.take(START - 39_999))

    def test_take_too_late(self):
        """An order that nobody took before its start is lost."""
        queue = SemtechQueue()
        queue.order(0, START, SF7, ACK)
        self.assertIsNone(queue.take(START + 1))
        self.assertIsNone(queue.take(START - 1_000))

    def test_look_that_drops_an_order(self):
        """Fact F15: a look that drops an order does not see the first one that stays. The next look takes it."""
        queue = SemtechQueue()
        for start in (1_100_000, 1_200_000):
            self.assertEqual(queue.order(1_000_000, start, SF7, ACK), "NONE")
        self.assertIsNone(queue.take(1_165_000))
        self.assertEqual(queue.take(1_175_000), 1_200_000)

    def test_across_the_wrap(self):
        """The counter returns to 0 between the two orders, or between the look and the start."""
        for gap, expected in ((83_500, "COLLISION_PACKET"), (83_501, "NONE")):
            queue = SemtechQueue()
            self.assertEqual(queue.order(2**32 - 200_000, 2**32 - 50_000, SF7, ACK), "NONE")
            self.assertEqual(queue.order(2**32 - 200_000, 2**32 - 50_000 + gap, SF7, ACK), expected)
        queue = SemtechQueue()
        queue.order(2**32 - 100_000, 10_000, SF7, ACK)
        self.assertIsNone(queue.take(2**32 - 30_000))
        self.assertEqual(queue.take(2**32 - 29_999), 10_000)

    def test_without_crc(self):
        """13 bytes at SF7: 46.336 ms with a CRC and 41.216 ms without, 46 and 41 in the queue."""
        for crc, limit in ((True, 88_500), (False, 83_500)):
            for gap, expected in ((limit, "COLLISION_PACKET"), (limit + 1, "NONE")):
                queue = SemtechQueue()
                self.assertEqual(queue.order(0, START, SF7, 13, crc), "NONE")
                self.assertEqual(queue.order(0, START + gap, SF7, 13, crc), expected, (crc, gap))

    def test_take_in_the_order_of_the_starts(self):
        queue = SemtechQueue()
        for start in (START + 200_000, START):
            queue.order(0, start, SF7, ACK)
        self.assertEqual(queue.take(START - 30_000), START)
        self.assertEqual(queue.take(START + 170_000), START + 200_000)


class Radio(unittest.TestCase):
    """refsim.Radio with a simulated clock: no socket, no waiting."""

    def setUp(self):
        self.enterContext(quiet())
        self.radio = refsim.Radio(42_500)

    def order(self, now, start, datr="SF7BW125", radio=None, **changes):
        """The answer, the lead and the line of the log."""
        row = {"radio": "", "radio_busy": 0}
        txpk = {"tmst": start % 2**32, "modu": "LORA", "datr": datr, "codr": "4/5", "size": ACK} | changes
        return *(radio or self.radio).order(now, txpk, row), row

    def test_sent(self):
        """The look at 460 ms is exactly 40 ms before the start: too early. The one at 470 ms takes it."""
        answer, lead, row = self.order(100_000, START)
        self.assertEqual((answer, lead), ("NONE", 400_000))
        self.assertEqual(self.radio.next_look(), 110_000)
        self.radio.looks(469_999)
        self.assertEqual(row["radio"], "")
        self.radio.looks(470_000)
        self.assertEqual(row, {"radio": "SENT", "radio_busy": 0})
        self.assertIsNone(self.radio.next_look())

    def test_emitting(self):
        """An order at SF12 ends at 1655.072 ms. The look is 30 ms before the next start."""
        for start, expected in ((1_680_000, "EMITTING"), (1_690_000, "SENT")):
            radio = refsim.Radio(42_500)
            first = self.order(100_000, START, "SF12BW125", radio)[2]
            radio.looks(START)
            answer, _, second = self.order(600_000, start, radio=radio)
            self.assertEqual(answer, "NONE")
            radio.looks(start)
            self.assertEqual((first["radio"], second["radio"]), ("SENT", expected))
            self.assertEqual(second["radio_busy"], int(expected == "EMITTING"))

    def test_end_of_the_frame(self):
        """At the end of the last frame, the radio is free: 500 + 41.216 ms, looks at 540 and 550 ms."""
        for start, expected in ((579_999, "EMITTING"), (580_000, "SENT")):
            radio = refsim.Radio(42_500)
            self.order(100_000, START, radio=radio)
            radio.looks(470_000)
            row = self.order(480_000, start, radio=radio)[2]
            radio.looks(start)
            self.assertEqual(row["radio"], expected)

    def test_overwritten(self):
        """The first order is with the radio since 470 ms and starts at 500 ms. The look at 490 ms gives another one."""
        first = self.order(100_000, START)[2]
        self.radio.looks(470_000)
        answer, _, second = self.order(471_000, 520_000)
        self.assertEqual(answer, "NONE")
        self.radio.looks(490_000)
        self.assertEqual((first["radio"], second["radio"]), ("OVERWRITTEN", "SENT"))
        self.assertEqual((first["radio_busy"], second["radio_busy"]), (0, 0))

    def test_missed(self):
        """Only an error of this program: a look that did not take place."""
        for min_lead in (42_500, 32_500):
            radio = refsim.Radio(min_lead)
            row = self.order(100_000, START, radio=radio)[2]
            radio.look(START + 20_000)
            self.assertEqual(row, {"radio": "MISSED", "radio_busy": 0})
            self.assertIsNone(radio.next_look())

    def test_slow_program(self):
        """The looks use their planned time. Two orders are handled after a pause of 2 s: same result."""
        row = self.order(100_000, START)[2]
        later = self.order(2_100_000, 2_500_000)[2]
        self.assertEqual(row["radio"], "SENT")
        self.radio.looks(9_000_000)
        self.assertEqual(later["radio"], "SENT")

    def test_limits(self):
        """42.5 ms, also across the wrap of the counter."""
        for now in (0, 2**32 - 20_000, 2**32 - 1, 5 * 2**32 + 7):
            for lead, expected in ((42_500, "TOO_LATE"), (42_501, "NONE"), (0, "TOO_LATE"), (-1, "TOO_EARLY")):
                radio = refsim.Radio(42_500)
                answer, found, row = self.order(now, now + lead, radio=radio)
                self.assertEqual((answer, found), (expected, lead))
                radio.looks(now + 60_000)
                self.assertEqual(row["radio"], "SENT" if expected == "NONE" else "")

    def test_older_gateway(self):
        """packet_forwarder: 32.5 ms, and an order whose start is over is TOO_EARLY."""
        for lead, expected in ((-10_001, "TOO_EARLY"), (-10_000, "TOO_EARLY"), (-1, "TOO_EARLY"), (0, "TOO_LATE"),
                               (32_500, "TOO_LATE"), (32_501, "NONE"), (400_000, "NONE")):  # fmt: skip
            for now in (100_000, 2**32 - 5_000):
                radio = refsim.Radio(32_500)
                self.assertEqual(self.order(now, now + lead, radio=radio)[0], expected, (lead, now))

    def test_older_gateway_takes_later(self):
        """It takes an order less than 30 ms before the start, and not less than 40 ms."""
        radio = refsim.Radio(32_500)
        row = self.order(100_000, START, radio=radio)[2]
        radio.looks(470_000)
        self.assertEqual(row["radio"], "")
        radio.looks(480_000)
        self.assertEqual(row["radio"], "SENT")

    def test_collision_and_full_queue(self):
        """The old rule has no equivalent, so it is not compared. A full queue comes before each other test."""
        self.assertEqual(self.order(0, START)[0], "NONE")
        self.assertEqual(self.order(0, START + 83_500)[0], "COLLISION_PACKET")
        radio = refsim.Radio(42_500)
        answers = [self.order(0, START + number * 200_000, radio=radio)[0] for number in range(33)]
        self.assertEqual(answers, ["NONE"] * 32 + ["COLLISION_PACKET"])
        self.assertEqual(self.order(0, -1, radio=radio)[0], "COLLISION_PACKET")

    def test_queue_and_rule_differ(self):
        class Wrong:
            def order(self, *_):
                return "TOO_LATE"

        for start in (START, -1):
            with self.assertRaisesRegex(ValueError, "TOO_LATE"):
                self.order(0, start, radio=refsim.Radio(42_500, Wrong()))

    def test_other_packets(self):
        """The adapter of the queue knows only LoRa with 125 kHz and 4/5."""
        for change in ({"datr": "SF7BW250"}, {"codr": "4/6"}, {"modu": "FSK", "datr": 50000}, {"datr": "SF13BW125"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.order(0, START, **change)


class Gateway(unittest.TestCase):
    """refsim.Gateway with a local socket in the place of the server."""

    def setUp(self):
        self.enterContext(quiet())
        self.server = self.enterContext(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        self.server.bind(("127.0.0.1", 0))
        self.server.settimeout(5)

    def gateway(self, rx1_delay):
        gateway = refsim.Gateway(argparse.Namespace(
            gateway_eui="d15c000000000001", min_lead_us=42_500, rx1_delay=rx1_delay,
            server="127.0.0.1", port=self.server.getsockname()[1],
        ))  # fmt: skip
        self.addCleanup(gateway.sock.close)
        return gateway

    def test_window_and_answer(self):
        """The window comes from the delay R. TX_ACK has no text for an accepted order, and JSON for a refusal."""
        for rx1_delay in (1, 5, 15):
            for after, sent_ago_s, expected in (
                (rx1_delay, 0, ("RX1", "NONE", "")), (rx1_delay + 1, 0, ("RX2", "", "NONE")),
                (rx1_delay, rx1_delay + 1, ("LOST", "TOO_EARLY", "")), (rx1_delay + 2, 0, ("NO_ORDER", "", "")),
            ):  # fmt: skip
                with self.subTest(rx1_delay=rx1_delay, after=after, sent_ago_s=sent_ago_s):
                    gateway = self.gateway(rx1_delay)
                    tmst = (refsim.clock_us() - sent_ago_s * 10**6) % 2**32
                    row = dict.fromkeys(refsim.FIELDS, "") | {"result": "NO_ORDER"}
                    gateway.uplinks[tmst] = row
                    txpk = {"tmst": (tmst + after * 10**6) % 2**32, "modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "size": ACK}
                    gateway.order(b"\x12\x34", json.dumps({"txpk": txpk}).encode())
                    self.assertEqual((row["result"], row["error_rx1"], row["error_rx2"]), expected)
                    data = self.server.recv(1000)
                    self.assertEqual(data[:12], bytes.fromhex("02123405d15c000000000001"))
                    text = b'{"txpk_ack": {"error": "TOO_EARLY"}}' if expected[0] == "LOST" else b""
                    self.assertEqual(data[12:], text)


class Times(unittest.TestCase):
    """refsim.uplink_times: one uplink of each device in each period."""

    def times(self, devices=8, duration=300, period=20, seed=3):
        return refsim.uplink_times(devices, duration, period, random.Random(seed))

    def test_one_in_each_period(self):
        for period in (20, 11):
            times = self.times(duration=15 * period, period=period)
            self.assertEqual(times, sorted(times))
            for device in range(8):
                own = [time for time, number in times if number == device]
                self.assertEqual([time // (period * 10**6) for time in own], list(range(15)))
                self.assertGreaterEqual(min(b - a for a, b in zip(own, own[1:], strict=False)), 10 * 10**6 - 1)

    def test_seed(self):
        self.assertEqual(self.times(), self.times())
        self.assertNotEqual(self.times(), self.times(seed=4))

    def test_same_as_the_prediction(self):
        """The prediction of E3 comes from load.py: the bench must send in the same way."""
        self.assertEqual([time for time, _ in self.times(50)], sorted(load.uplink_times(50, random.Random(3))))

    def test_wrong_values(self):
        for duration, period in ((300, 10), (310, 20), (0, 20)):
            with self.subTest(duration=duration, period=period), self.assertRaises(ValueError):
                self.times(duration=duration, period=period)


class Load(unittest.TestCase):
    """Without the bench: p = 340 ms for each uplink."""

    TIMES = load.Times(p=[340_000], e=800, p2=1_600, k=800)

    def setUp(self):
        self.enterContext(quiet())

    def mean(self, column, *setting):
        results = [load.simulate(load.Setting(*setting), self.TIMES, seed) for seed in range(10)]
        return sum(result[column] for result in results) / len(results)

    def test_one_device(self):
        for setting in ((0, 12, 1, 100), (0, 12, 1, 380), (1, 12, 1, 100), (2, 12, 1, 700)):
            self.assertEqual(load.simulate(load.Setting(*setting), self.TIMES, 1)[:2], (100, 100), setting)

    def test_pairs(self):
        """At 100 ms, the simulation of the same moments gives exactly what the bench measured with ten devices, in the three
        campaigns. In the published table, no difference is larger than half a point."""
        measured = load.measured_runs([ROOT / "data/e6/runs"], "")
        values = {name: load.one_value(name, None, getattr(measured, name)) for name in ("e", "p2", "k")}
        lines = load.pairs(ROOT / "data", load.Times(p=[p for run in measured.p for p in run], **values), 1)
        near = [line for line in lines if (line["devices"], line["delay_ms"]) == (10, 100)]
        self.assertEqual((len(lines), len(near), {line["difference_points"] for line in near}), (48, 12, {"0.00"}))
        with (ROOT / "data/load-pairs.csv").open(newline="", encoding="ascii") as handle:
            published = list(csv.DictReader(handle))
        self.assertEqual(len(published), len(lines))
        self.assertLess(max(abs(float(line["difference_points"])) for line in published), 0.5)

    def test_link_too_slow(self):
        for setting in ((0, 12, 1, 410), (1, 12, 1, 310), (2, 12, 1, 810)):
            self.assertEqual(load.simulate(load.Setting(*setting), self.TIMES, 1), (0, 0, 0), setting)

    def test_one_radio(self):
        """At 380 ms, each order goes to RX2: one frame of 1.155 s, or nothing. Near 1 / (1 + N T / 20 s)."""
        for devices in (10, 50):
            expected = 100 / (1 + devices * 1.155072 / 20)
            self.assertAlmostEqual(self.mean(1, 0, 12, devices, 380), expected, delta=2)

    def test_only_rx1(self):
        """An order in the queue blocks 83.5 ms for the next one."""
        self.assertAlmostEqual(self.mean(1, 1, 12, 50, 100), 100 / (1 + 50 * 0.0835 / 20), delta=2)

    def test_deaf_gateway(self):
        """At 380 ms, each order goes to RX2. An uplink of 56.6 ms is not received if one part of it is on the air during
        a frame of the gateway: the part of the time is the number of frames in a second, times the sum of the two times.
        Only the frames to the other devices count: the uplinks of one device are 10 s apart or more."""
        for devices, factor, frame in ((10, 12, 1.155072), (50, 12, 1.155072), (50, 9, 0.144384)):
            setting = (0, factor, devices, 380, True)
            lost, sent = self.mean(3, *setting), self.mean(1, *setting)
            expected = sent * (devices - 1) / 20 * (frame + load.lora_airtime_us(7, 125, load.UPLINK_BYTES, True, 1) / 1e6)
            self.assertAlmostEqual(lost, expected, delta=2)
            self.assertLessEqual(self.mean(0, *setting), 100 - lost)

    def test_deaf_gateway_with_one_device(self):
        self.assertEqual(load.simulate(load.Setting(0, 12, 1, 380, True), self.TIMES, 1)[3], 0)

    def test_deaf_gateway_same_as_the_bench(self):
        """The size of a frame, and the two limits of an overlap, are those of refsim.py."""
        with unittest.mock.patch.object(refsim, "cmac", return_value=bytes(16)):  # the test needs only the length
            self.assertEqual(len(refsim.uplink_frame({"dev_addr": "01020304", "nwk_s_key": "00" * 16}, 0)), load.UPLINK_BYTES)
        for start, end, expected in ((0, 100, False), (0, 101, True), (150, 160, True), (199, 300, True), (200, 300, False)):
            radio = refsim.Radio(42_500)
            radio.frame = (start, end, {})
            self.assertEqual((radio.transmits(100, 200), load.overlaps((start, end, 0), 100, 200)), (expected, expected))

    def test_same_seed(self):
        setting = load.Setting(0, 12, 50, 100)
        self.assertEqual(load.simulate(setting, self.TIMES, 7), load.simulate(setting, self.TIMES, 7))
        self.assertNotEqual(load.simulate(setting, self.TIMES, 7), load.simulate(setting, self.TIMES, 8))

    def test_uplink_times(self):
        times = load.uplink_times(1, load.random.Random(3))
        self.assertEqual([int(time / 1e6 / load.PERIOD_S) for time in times], list(range(15)))
        self.assertGreaterEqual(min(b - a for a, b in zip(times, times[1:], strict=False)), 10 * 10**6)


if __name__ == "__main__":
    unittest.main()
