#!/usr/bin/env python3
"""test_recheck.py - tests of bench/recheck.py: one run with its capture, then the same with each possible error.

Only the standard library is necessary.
Usage: test_recheck.py (from the root of the repository, after make)
"""

import csv
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PROGRAM = ROOT / "bench/recheck.py"
TOOL = ROOT / os.environ.get("DLS_PROGRAM", "build/downlinkscope")
CAPTURE = ROOT / "tests/golden/smoke-d380.pcap"


class Recheck(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.captures, self.data = pathlib.Path(folder.name) / "captures", pathlib.Path(folder.name) / "data"
        (self.captures / "e1").mkdir(parents=True)
        (self.data / "e1/runs").mkdir(parents=True)
        self.publish({"normal": [], "other": ["-m", "32.5", "-R", "5"]})

    def publish(self, runs):
        """A published table for each name, made with these options."""
        with (self.data / "e1/runs.csv").open("w", newline="", encoding="utf-8") as file:
            csv.writer(file).writerows([["run"], *([name] for name in runs)])
        for name, options in runs.items():
            shutil.copy(CAPTURE, self.captures / f"e1/{name}.pcap")
            subprocess.run([TOOL, "-r", CAPTURE, "-o", self.table(name), *options], check=True, stderr=subprocess.DEVNULL)

    def table(self, name):
        return self.data / f"e1/runs/{name}.tool.csv"

    def recheck(self):
        command = [sys.executable, PROGRAM, self.captures, "--data", self.data, "--tool", TOOL]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        return result.returncode, result.stdout, result.stderr

    def test_equal(self):
        """The settings of each run come from its table, so the run with m = 32.5 ms and R = 5 s is equal too."""
        status, text, errors = self.recheck()
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("recheck: 2 of 2 tables are equal to the published ones\n", text)

    def test_one_other_byte(self):
        content = self.table("normal").read_bytes()
        self.table("normal").write_bytes(content.replace(b"1101.160", b"1101.161", 1))
        status, text, errors = self.recheck()
        self.assertEqual((status, errors), (1, "e1/normal: another table than the published one\n"))
        self.assertIn("recheck: 1 of 2 tables", text)

    def test_capture_missing(self):
        (self.captures / "e1/other.pcap").unlink()
        self.assertEqual(self.recheck()[::2], (1, "e1/other: no capture\n"))

    def test_capture_of_another_run(self):
        shutil.copy(ROOT / "tests/golden/gateways.pcap", self.captures / "e1/normal.pcap")
        self.assertEqual(self.recheck()[::2], (1, "e1/normal: another table than the published one\n"))

    def test_not_a_capture(self):
        (self.captures / "e1/normal.pcap").write_text("no capture")
        status, _, errors = self.recheck()
        self.assertEqual(status, 1)
        self.assertRegex(errors, r"\Ae1/normal: downlinkscope ended with [1-9]")

    def test_run_that_is_not_published(self):
        shutil.copy(CAPTURE, self.captures / "e1/hidden.pcap")
        self.assertEqual(self.recheck()[::2], (1, "e1/hidden: a capture without a published run\n"))

    def test_loss_of_the_link(self):
        """The ten uplinks of the capture all have their PUSH_ACK, so the measured loss is 0. Another published table is an error."""
        for folder in (self.captures, self.data):
            shutil.copytree(folder / "e1", folder / "e2")
        for name in ("e2/runs.csv", "e1/runs.csv"):
            text = (self.data / name).read_text(encoding="utf-8").splitlines()
            (self.data / name).write_text("\n".join([text[0] + ",delay_ms,loss_pct", *(row + ",380,10" for row in text[1:])]) + "\n")
        self.assertEqual(self.recheck()[::2], (1, "link-loss.csv: another table than the published one\n"))
        (self.data / "link-loss.csv").write_text("delay_ms,loss_pct,uplinks,round_trips,measured_loss_pct\n380,10,20,20,0.00\n")
        self.assertEqual(self.recheck()[::2], (0, ""))

    def test_no_data(self):
        """An empty folder is not a success."""
        shutil.rmtree(self.data / "e1")
        self.assertEqual(self.recheck()[:2], (1, "recheck: 0 of 0 tables are equal to the published ones\n"))


if __name__ == "__main__":
    unittest.main()
