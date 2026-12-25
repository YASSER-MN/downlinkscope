#!/usr/bin/env python3
"""test_queue.py - tests of the original queue of the gateway (semtech_queue.py) and of load.py.

'make test' builds build/libgateway.so first. Only the standard library is necessary.
Usage: test_queue.py (from the root of the repository)
"""

import contextlib
import hashlib
import os
import pathlib
import re
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import load  # noqa: E402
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
