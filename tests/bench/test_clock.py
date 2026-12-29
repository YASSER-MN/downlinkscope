#!/usr/bin/env python3
"""Tests of bench/clock.py: a clock that jumps, a clock with a wrong speed, and the two files."""

import csv
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
import clock  # noqa: E402
from clock import Clocks  # noqa: E402

START = Clocks(day=1_800_000_000.0, timers=5_000.0, processor=5_000.0)


class Change(unittest.TestCase):
    def test_good_clock(self):
        step, speed = clock.change(START, Clocks(START.day + 15, 5_015.0, 5_015.0))
        self.assertAlmostEqual(step, 0, places=6)
        self.assertAlmostEqual(speed, 0, places=1)

    def test_jump(self):
        """A time service sets the clock of the day 2.5 s back. The timers do not change."""
        step, speed = clock.change(START, Clocks(START.day + 15 - 2.5, 5_015.0, 5_015.0))
        self.assertAlmostEqual(step, -2.5, places=6)
        self.assertAlmostEqual(speed, 0, places=1)

    def test_wrong_speed(self):
        """A time service makes the two clocks 500 millionths faster: no jump, but each delay is wrong."""
        passed = 15 * (1 + 500e-6)
        step, speed = clock.change(START, Clocks(START.day + passed, 5_000 + passed, 5_015.0))
        self.assertAlmostEqual(step, 0, places=6)
        self.assertAlmostEqual(speed, 500, places=1)

    def test_too_short(self):
        """Below one second, the speed has no meaning."""
        self.assertEqual(clock.change(START, Clocks(START.day + 0.5, 5_000.6, 5_000.5))[1], 0)


class Program(unittest.TestCase):
    def test_two_files(self):
        """Three lines or more in each file, one head, also after a second start. A stop signal ends the program and its loop."""
        with tempfile.TemporaryDirectory() as name:
            files = [pathlib.Path(name) / "clock.csv", pathlib.Path(name) / "speed.csv"]
            for awake in ([], ["--awake"]):
                program = subprocess.Popen([sys.executable, ROOT / "bench/clock.py", *files, "--interval", "0.05", *awake])
                time.sleep(1)
                program.send_signal(signal.SIGTERM)
                self.assertEqual(program.wait(timeout=10), 0)
            times, speeds = ([*csv.DictReader(path.read_text(encoding="ascii").splitlines())] for path in files)
            self.assertGreaterEqual(len(times), 3)
            self.assertEqual(len(times), len(speeds))
            self.assertEqual(list(times[0]), ["time", "step_s", "speed_ppm"])
            self.assertTrue(all(abs(float(row["step_s"])) < 0.5 for row in times))
            self.assertTrue(all(0 < float(row["shortest_us"]) <= float(row["first_us"]) for row in speeds))
            self.assertEqual({row["loop"] for row in speeds}, {"0", "1"})


if __name__ == "__main__":
    unittest.main()
