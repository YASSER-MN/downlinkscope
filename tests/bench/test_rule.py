#!/usr/bin/env python3
"""test_rule.py - tests of bench/tts/rule.py, with a server whose rule is known, and with the stored traffic.

Only the standard library is necessary.
Usage: test_rule.py (from the root of the repository)
"""

import csv
import pathlib
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "bench/tts"), str(ROOT / "bench")]
sys.dont_write_bytecode = True

import rule  # noqa: E402

PROGRAM = ROOT / "bench/tts/rule.py"
WAIT_S = 0.08


def traffic(factor, constant_ms, delay_ms, seed, *, uplinks=60, tick=0, pairs=False):
    """One run with a server that has this rule. pairs: each second uplink ends 20 ms after the first one, and the gateway keeps it for
    80 ms, as after a PUSH_DATA without an answer. The first one of the pair has the longer time in the server."""
    generator = random.Random(seed)
    way, trip = delay_ms / 1000 + 0.0002, 2 * delay_ms + 0.4
    known, ticks, times = [], [], []
    for index in range(uplinks):
        second = pairs and index % 2 == 1
        captured = known[-1] + 0.02 + WAIT_S if second else 1 + 5.0 * index
        known.append(round(captured, 6))
        ticks.append(round((known[-1] - (WAIT_S if second else 0)) * 1e6) + tick)
        times.append(generator.uniform(404, 506))
    sent = [captured + way + p / 1000 for captured, p in zip(known, times, strict=True)]
    rows = []
    for index, moment in enumerate(sent):
        last = max(other for other in range(uplinks) if known[other] + way <= moment)
        left_ms = (ticks[index] - ticks[last]) / 1000 + 1000 - (moment - known[last] - way) * 1000
        answers = sum(other + trip / 1000 <= moment for other in sent)
        rx1 = left_ms >= (factor * trip + constant_ms if answers >= 5 else 132.5)
        arrival = f"{times[index] + trip:.3f}"
        rows.append({"time_s": f"{known[index]:.6f}", "tmst": str(ticks[index] % 2**32), "datr": "SF7BW125", "complete": "1", "rx1_delay_s": "1",
                     "rx1_arrival_ms": arrival if rx1 else "", "rx2_arrival_ms": "" if rx1 else arrival})  # fmt: skip
    return {"run": f"d{delay_ms}-{seed}", "round_trip_avg_ms": f"{trip:.3f}", "rx2_sf": "9"}, rows


def answer(moment_s, window, arrival_ms):
    """A line of the tool for an uplink that waits nowhere."""
    return {"time_s": f"{moment_s:.6f}", "tmst": str(round(moment_s * 1e6)), "datr": "SF7BW125", "complete": "1", "rx1_delay_s": "1",
            "rx1_arrival_ms": "", "rx2_arrival_ms": "", f"rx{window}_arrival_ms": f"{arrival_ms:.3f}"}  # fmt: skip


class Rule(unittest.TestCase):
    def orders(self, *runs):
        return [order for run in runs for order in rule.orders_of(*run) if not order.first]

    def test_known_rules(self):
        """The factor and the constant come back from the traffic, for three servers. The delays are those where both windows exist."""
        for factor, constant_ms, delays in ((0.5, 32.5, range(460, 581, 20)), (0.7, 10, range(340, 421, 10)), (1, 50, range(220, 281, 10))):
            orders = self.orders(*(traffic(factor, constant_ms, delay, seed) for delay in delays for seed in range(5)))
            low, high = rule.factors(orders)
            self.assertLessEqual(low, factor)
            self.assertGreaterEqual(high, factor)
            self.assertLess(high - low, 0.05, (factor, low, high))
            low, high = rule.constants(orders, factor)
            self.assertLess(low - 2, constant_ms * 1000)  # the times of the traffic have 1 us
            self.assertGreater(high + 2, constant_ms * 1000)
            self.assertLess(high - low, 2000)
            low, high = rule.constants(orders, factor + 0.1)
            self.assertGreater(low, high)  # another factor: no constant agrees

    def test_first_orders(self):
        """Before five round trips, this server takes RX1 also when the rule says RX2."""
        orders = rule.orders_of(*traffic(0.5, 32.5, 600, 1))
        self.assertEqual([order.first for order in orders], [True] * 5 + [False] * 55)
        self.assertEqual([order.rx1 for order in orders], [True] * 5 + [False] * 55)

    def test_counter_returns_to_zero(self):
        """Between the two uplinks of a pair: the first one has 10 ms less than 2^32, and the second one 10 ms more."""
        run, rows = traffic(0.5, 32.5, 500, 1, tick=2**32 - 101_010_000, pairs=True)
        self.assertEqual([int(row["tmst"]) for row in rows[20:22]], [2**32 - 10_000, 10_000])
        self.assertEqual(rule.orders_of(run, rows), rule.orders_of(*traffic(0.5, 32.5, 500, 1, pairs=True)))

    def test_wait_in_the_gateway(self):
        """The uplink that waited makes the clock of the server late, also for the orders of the other uplinks."""
        runs = [traffic(0.5, 32.5, delay, seed, pairs=True) for delay in range(540, 621, 20) for seed in range(4)]
        orders = self.orders(*runs)
        low, high = rule.constants(orders, 0.5)
        self.assertTrue(low - 2 < 32_500 < high + 2, (low, high))
        # Without this fact, no constant agrees: some orders for RX1 have less time than others for RX2.
        alone = [order._replace(left_us=rule.to_us(row["rx1_delay_s"] + "e3") - (rule.to_us(row["rx1_arrival_ms"] or row["rx2_arrival_ms"]) - order.round_trip_us))
                 for run, rows in runs for order, row in zip(rule.orders_of(run, rows), rows, strict=True) if not order.first]  # fmt: skip
        self.assertGreater(*rule.constants(alone, 0.5))

    def test_busy_radio(self):
        """The second of two answers at the same moment goes to RX2. It does not count against the rule, but only with an older answer."""
        for older, factor, busy in (
            ([answer(90.0, 1, 450.4)], "", 1), ([], "", 0),
            ([answer(90.0, 1, 505.4)], "", 0),  # its order leaves the server later
            ([answer(88.95, 2, 450.4)], "9", 1),  # its window RX2 starts 0.1 s before
            ([answer(88.65, 2, 450.4)], "9", 0), ([answer(88.65, 2, 450.4)], "12", 1),  # 0.4 s before: SF9 has ended, SF12 not
        ):  # fmt: skip
            rows = [*(answer(10.0 * index, 1, 450.4) for index in range(1, 9)), *older, answer(90.05, 2, 450.4)]
            line = rule.line_of("e18", rule.orders_of({"run": "one", "round_trip_50_ms": "0.400", "rx2_sf": factor}, rows), 32_600)
            moved = sum(row["rx2_arrival_ms"] != "" for row in older)  # an older answer in RX2 is itself not as the rule
            self.assertEqual([line[name] for name in ("orders", "first", "radio_busy", "other")], [9 + len(older), 5, busy, 1 - busy + moved], (older, factor))

    def test_open_uplink(self):
        """An uplink that is open at the end of the capture does not count, but its clock does."""
        run, rows = traffic(0.5, 32.5, 500, 1)
        rows[-1]["complete"] = "0"
        self.assertEqual(rule.orders_of(run, rows), rule.orders_of(*traffic(0.5, 32.5, 500, 1))[:-1])


class Program(unittest.TestCase):
    """The complete program, with synthetic runs of the three experiments, then with the stored ones."""

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))

    def store(self, name, runs):
        (self.folder / name / "runs").mkdir(parents=True)
        tables = {"runs.csv": [run for run, _ in runs]} | {f"runs/{run['run']}.tool.csv": rows for run, rows in runs}
        for file, lines in tables.items():
            with (self.folder / name / file).open("w", newline="", encoding="ascii") as handle:
                writer = csv.DictWriter(handle, lines[0], lineterminator="\n")
                writer.writeheader()
                writer.writerows(lines)

    def program(self, data):
        return subprocess.run([sys.executable, "-B", PROGRAM, "--data", data], check=False, capture_output=True, text=True)

    def table(self):
        return {line["experiment"]: line for line in rule.read_csv(self.folder / "rule.csv")}

    def test_three_experiments(self):
        self.store("e17", [traffic(0.5, 32.5, delay, seed) for delay in (100, 460, 480, 500, 520, 540, 900) for seed in range(10)])  # a narrow range
        self.store("e18", [traffic(0.5, 32.5, delay, 9, pairs=True) for delay in (0, 250, 600)])
        self.store("e19", [traffic(1, 32.5, delay, seed) for delay in (200, 250, 300) for seed in range(4)])
        result = self.program(self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        for name, line in self.table().items():
            self.assertEqual((line["other"], line["radio_busy"]), ("0", "0"), name)
            self.assertEqual(int(line["orders"]) - int(line["first"]), int(line["as_the_rule"]))
            self.assertTrue(float(line["constant_low_ms"]) - 0.01 <= 32.5 <= float(line["constant_high_ms"]) + 0.01, line)
        self.assertEqual({line["constant_ms"] for line in self.table().values()}, {self.table()["e17"]["constant_ms"]})

    def test_wrong_rule(self):
        """If the changed server still counts one half, its orders do not follow the rule with the factor 1."""
        self.store("e17", [traffic(0.5, 32.5, delay, 1) for delay in (460, 500, 540)])
        self.store("e18", [traffic(0.5, 32.5, 250, 9)])
        self.store("e19", [traffic(0.5, 32.5, 300, 1)])
        self.assertEqual(self.program(self.folder).returncode, 0)
        self.assertEqual((self.table()["e19"]["as_the_rule"], self.table()["e19"]["other"]), ("0", "55"))

    def test_errors(self):
        result = self.program(self.folder)
        self.assertEqual((result.returncode, "rule.py: error: FileNotFoundError" in result.stderr), (2, True))
        self.store("e17", [traffic(0.5, 32.5, 500, 1)])
        (self.folder / "e17/runs/d500-1.tool.csv").write_text("time_s,tmst\n1.0\n", encoding="ascii")
        result = self.program(self.folder)
        self.assertEqual((result.returncode, "wrong number of columns" in result.stderr), (2, True))
        self.assertFalse((self.folder / "rule.csv").exists())

    def test_stored_table(self):
        """data/rule.csv again. Each order of the three experiments has its explanation: the rule, or a busy radio."""
        for name in rule.FACTORS:
            shutil.copytree(ROOT / "data" / name, self.folder / name)
        self.assertEqual(self.program(self.folder).returncode, 0)
        self.assertEqual((self.folder / "rule.csv").read_bytes(), (ROOT / "data/rule.csv").read_bytes())
        self.assertEqual({line["other"] for line in self.table().values()}, {"0"})
        self.assertEqual([line["radio_busy"] for line in self.table().values()], ["0", "0", "7"])


if __name__ == "__main__":
    unittest.main()
