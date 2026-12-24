#!/usr/bin/env python3
"""test_bench.py - tests of the Python tools of the bench, without the bench.

Only the standard library is necessary: the CI has no package of bench/.venv.
Usage: test_bench.py (from the root of the repository)
"""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import airtime  # noqa: E402


class Airtime(unittest.TestCase):
    """The table comes from the original function of Semtech (loragw_aux.c)."""

    def test_lora_table(self):
        rows = [
            ("SF7BW125", 12, 1, 41216), ("SF7BW125", 13, 1, 46336), ("SF7BW125", 13, 0, 41216),
            ("SF7BW125", 31, 1, 71936), ("SF9BW125", 12, 1, 144384), ("SF10BW125", 51, 1, 616448),
            ("SF11BW125", 12, 1, 577536), ("SF11BW125", 16, 1, 659456), ("SF12BW125", 12, 1, 1155072),
            ("SF12BW125", 31, 1, 1810432), ("SF12BW500", 255, 1, 2254848), ("SF6BW125", 12, 1, 24192),
            ("SF6BW125", 13, 1, 24192), ("SF5BW500", 0, 0, 1424),
        ]  # fmt: skip
        for datr, size, crc, expected in rows:
            with self.subTest(datr=datr, size=size, crc=crc):
                txpk = {"datr": datr, "size": size, "codr": "4/5"} | ({} if crc else {"ncrc": True})
                self.assertEqual(airtime.airtime_us(txpk), expected)

    def test_coding_rates(self):
        for codr, expected in (("4/5", 41216), ("4/6", 45312), ("4/7", 49408), ("4/8", 53504), ("OFF", 41216)):
            self.assertEqual(airtime.airtime_us({"datr": "SF7BW125", "size": 12, "codr": codr}), expected)

    def test_fsk(self):
        self.assertEqual(airtime.airtime_us({"modu": "FSK", "datr": 50000, "size": 12}), 3680)
        self.assertEqual(airtime.airtime_us({"modu": "FSK", "datr": 50000, "size": 12, "ncrc": True}), 3360)


if __name__ == "__main__":
    unittest.main()
