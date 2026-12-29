#!/usr/bin/env python3
"""test_tcp_link.py - tests of bench/tcp_link.py: the rule of the windows, the table, and the TCP of this computer on a link with losses.

Only the standard library is necessary. The test of the link needs the right to make user namespaces, else it is skipped.
Usage: test_tcp_link.py (from the root of the repository)
"""

import pathlib
import random
import statistics
import subprocess
import sys
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import tcp_link  # noqa: E402

P_US = 30_000


def link_is_possible():
    """The same steps as the program, in another process."""
    code = "import socket, sys; sys.path.insert(0, 'bench'); import tcp_link; pair = socket.socketpair(); tcp_link.enter_namespace(0, pair[0])"
    return subprocess.run([sys.executable, "-B", "-c", code], cwd=ROOT, capture_output=True, check=False).returncode == 0


class Results(unittest.TestCase):
    def test_windows(self):
        """R = 1 s, m = 42.5 ms, k = 0.2 ms, p2 = 0.4 ms: the last moments are 957.3 ms and 1956.9 ms."""
        for arrival_ms, expected in ((511, "rx1"), (957.2, "rx1"), (957.4, "rx2"), (1956.8, "rx2"), (1957.0, "lost"), (None, "lost")):
            arrival = None if arrival_ms is None else arrival_ms / 1000
            self.assertEqual(tcp_link.result_of(arrival, 0.0002, 0.0004), expected, arrival_ms)

    def test_table(self):
        """Two kinds of runs: all in RX1, or one half lost. The range of five runs is wider than the mean, and never outside 0 to 100."""
        good, bad = [0.5] * 4, [0.5, 0.5, None, 3.0]
        line = tcp_link.table_line(100, 5.0, [good, bad] * 50, 0, 0)
        self.assertEqual((line["delay_ms"], line["loss_pct"]), ("100", "5"))
        self.assertEqual([line[f"{name}_pct"] for name in tcp_link.RESULTS], ["75.0", "0.0", "25.0"])
        self.assertEqual((line["lost_low_pct"], line["lost_high_pct"]), ("0.0", "50.0"))
        self.assertEqual((line["rx2_low_pct"], line["rx2_high_pct"]), ("0.0", "0.0"))

    def test_range_is_that_of_five_runs(self):
        """Independent uplinks with a rate of 20 %: 250 of them give 20 % with a standard deviation of 2.5 %."""
        generator = random.Random(1)
        rates = [100 * sum(generator.random() < 0.2 for _ in range(50)) / 50 for _ in range(400)]
        low, high = tcp_link.range_of_campaign(rates, random.Random(2))
        self.assertAlmostEqual(low, 20 - 1.96 * 2.53, delta=1.2)
        self.assertAlmostEqual(high, 20 + 1.96 * 2.53, delta=1.2)


@unittest.skipUnless(link_is_possible(), "this computer does not permit user namespaces or TUN devices")
class Link(unittest.TestCase):
    """Short runs: the uplinks follow each other each 0.5 s."""

    def runs(self, delay_ms, loss_pct, runs, uplinks):
        with (
            mock.patch.object(tcp_link, "GAP_S", 0.5), mock.patch.object(tcp_link, "AFTER_S", 1.5),
            mock.patch.object(tcp_link, "pause_s", lambda _: 0.5),
        ):  # fmt: skip
            return tcp_link.arrivals(delay_ms, loss_pct, runs, uplinks, [[P_US]])[0]

    def test_without_losses(self):
        """Each order needs one round trip and p. The programs need some milliseconds more on a busy computer."""
        found = self.runs(40, 0, 3, 4)
        self.assertEqual([len(run) for run in found], [4, 4, 4])
        for value in (value for run in found for value in run):
            self.assertGreaterEqual(value, 0.110)
            self.assertLess(value, 0.310)

    def test_with_losses(self):
        """TCP waits 200 ms or more before it sends a segment again. With 20 % in each direction, 36 % of the orders are late, and nearly
        all of them arrive."""
        found = [value for run in self.runs(10, 20, 40, 6) for value in run]
        arrived = [value for value in found if value is not None]
        self.assertGreater(len(arrived), 0.8 * len(found))
        late = sum(value > 0.24 for value in arrived)
        self.assertGreater(late, 0.15 * len(found))
        self.assertLess(late, 0.6 * len(found))
        self.assertLess(statistics.median(arrived), 0.24)


if __name__ == "__main__":
    unittest.main()
