#!/usr/bin/env python3
"""test_analyse.py - tests of the analysis of the experiments (analyse.py), without the bench.

Only the standard library is necessary.
Usage: test_analyse.py (from the root of the repository)
"""

import contextlib
import csv
import dataclasses
import io
import json
import pathlib
import random
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import analyse  # noqa: E402
import model  # noqa: E402

DATA = ROOT / "data"


class Calculations(unittest.TestCase):
    def test_wilson(self):
        """Values of the literature: 0 of 10, 5 of 10 and 81 of 263 (Newcombe 1998)."""
        for (count, total), expected in {(0, 10): (0, 27.75), (5, 10): (23.66, 76.34), (81, 263): (25.53, 36.62)}.items():
            for value, reference in zip(analyse.wilson(count, total), expected, strict=True):
                self.assertAlmostEqual(value, reference, places=2)

    def test_decreasing(self):
        self.assertEqual(analyse.decreasing([100, 90, 50, 0]), [100, 90, 50, 0])
        self.assertEqual(analyse.decreasing([100, 40, 60, 0]), [100, 50, 50, 0])
        self.assertEqual(analyse.decreasing([0, 50, 100]), [50, 50, 50])
        # 20 and 60 give 40 with the weight 2. Then 30 and 40 give (30 + 2 * 40) / 3.
        for value in analyse.decreasing([30, 20, 60]):
            self.assertAlmostEqual(value, 110 / 3)

    def test_crossing(self):
        self.assertEqual(analyse.crossing([300, 302, 304], [80, 60, 40]), 303)
        self.assertEqual(analyse.crossing([300, 350], [100, 0]), 325)
        self.assertEqual(analyse.crossing([300, 302, 304], [50, 50, 0]), 302)

    def test_crossing_with_neighbours_in_the_wrong_order(self):
        self.assertEqual(analyse.crossing([300, 302, 304, 306], [100, 40, 60, 0]), 304)

    def test_no_crossing(self):
        self.assertIsNone(analyse.crossing([0, 100, 200], [100, 100, 98]))
        self.assertIsNone(analyse.crossing([0, 100, 200], [10, 5, 0]))


class OnlyRx2(unittest.TestCase):
    """rx_window = 2: the order for RX2 leaves directly, so the delay counts two times and not four."""

    TIMES = model.Times(e=800, p2=1600, k=800, lead_time=42_500, rx1_delay=10**6, rx_window=2)

    def test_limit(self):
        """2 d + 0.8 + 340 + 42.5 + 0.8 < 2000: d below 807.95 ms."""
        self.assertEqual(model.shares([340_000], 807_949, self.TIMES), (0, 1, 0))
        self.assertEqual(model.shares([340_000], 807_950, self.TIMES), (0, 0, 1))
        self.assertEqual(model.shares([340_000], 0, self.TIMES), (0, 1, 0))
        self.assertEqual(model.half_delays_us([340_000], self.TIMES), (0, 807_950))


class OtherTimeOfTheServer(unittest.TestCase):
    TIMES = model.Times(e=800, p2=1600, k=800, lead_time=42_500, rx1_delay=10**6)

    def test_shorter(self):
        """p = 340 - 150 ms. RX1: 2 d + 0.8 + 190 + 42.5 + 0.8 < 1000, d below 382.95 ms.
        RX2: 4 d + 1.6 + 190 + 1.6 + 42.5 + 0.8 < 2000, d below 440.875 ms."""
        times = dataclasses.replace(self.TIMES, p_shift=-150_000)
        self.assertEqual(model.shares([340_000], 382_949, times), (1, 0, 0))
        self.assertEqual(model.shares([340_000], 382_950, times), (0, 1, 0))
        self.assertEqual(model.shares([340_000], 440_874, times), (0, 1, 0))
        self.assertEqual(model.shares([340_000], 440_875, times), (0, 0, 1))
        self.assertEqual(model.half_delays_us([340_000], times), (382_950, 440_875))

    def test_delay_of_the_device_alone(self):
        """R = 5 s only in the device: the server waits 4 s more, and nothing changes for the delay."""
        times = dataclasses.replace(self.TIMES, rx1_delay=5 * 10**6, p_shift=4 * 10**6)
        samples = [330_000, 340_000, 350_000]
        self.assertEqual(model.half_delays_us(samples, times), model.half_delays_us(samples, self.TIMES))
        for delay in range(0, 500_000, 1_000):
            self.assertEqual(model.shares(samples, delay, times), model.shares(samples, delay, self.TIMES))


class Campaign(unittest.TestCase):
    """A campaign from the model, with a time p of 340 ms +- 10 ms: the true limits are known."""

    TIMES = model.Times(e=800, p2=1600, k=800, lead_time=42_500, rx1_delay=10**6)
    P = 340_000

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.generator = random.Random(1)

    def samples(self, count, median=P):
        return [round(self.generator.gauss(median, 10_000)) for _ in range(count)]

    def write(self, name, rows):
        path = self.folder / name
        path.parent.mkdir(exist_ok=True)
        with path.open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)

    def run_analysis(self, name):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            sys.argv = ["analyse.py", name, "--data", str(self.folder)]
            self.assertEqual(analyse.main(), 0)
        return list(csv.DictReader(io.StringIO(out.getvalue())))

    def campaign(self, shift=0, lead_time=42_500):
        """e1 with 5 runs of 50 uplinks for each delay. shift: the server is slower than in e0.
        lead_time: another gateway than in the equation."""
        gateway = dataclasses.replace(self.TIMES, lead_time=lead_time)
        runs = [self.samples(50, self.P + round(self.generator.gauss(0, 3_000))) for _ in range(60)]
        limits = [model.half_delays_us(run, self.TIMES) for run in [[p for run in runs for p in run], *runs]]
        self.write("prediction-limits.csv", [
            {"experiment": "e1", "window": window, "predicted_ms": limits[0][index] / 1000,
             "low_ms": min(limit[index] for limit in limits[1:]) / 1000,
             "high_ms": max(limit[index] for limit in limits[1:]) / 1000,
             "p_ms": model.median([p for run in runs for p in run]) / 1000, "per_ms": ("-0.50", "-0.25")[index]}
            for index, window in enumerate(("RX1", "in_time"))
        ])  # fmt: skip
        delays = sorted({*range(0, 1001, 50), *range(290, 321, 2), *range(392, 413, 2)})
        names = ["delay_ms", *(f"{window}{part}_pct" for window in ("rx1", "rx2") for part in ("", "_low", "_high")), "lost_pct"]
        lines = [[delay, *model.prediction(runs, delay * 1000, self.TIMES)] for delay in delays]
        self.write("prediction-e1.csv", [dict(zip(names, line, strict=True)) for line in lines])
        rows = []
        for delay in delays:
            for number in range(5):
                samples = self.samples(50, self.P + shift + round(self.generator.gauss(0, 3_000)))
                counts = model.shares(samples, delay * 1000, gateway)
                rows.append({"run": f"d{delay}-{number}", "delay_ms": delay, "uplinks": 50, "radio_busy": 0,
                             "p_50_ms": model.median(samples) / 1000,
                             **dict(zip(("RX1", "RX2", "LOST"), counts, strict=True)), "NO_ORDER": 0})  # fmt: skip
        self.write("e1/runs.csv", rows)

    def test_correct_prediction(self):
        self.campaign()
        rx1, in_time = self.run_analysis("e1")
        # (1000 - 42.5 - 0.8 - 0.8 - 340) / 2 and (2000 - 42.5 - 0.8 - 1.6 - 340 - 1.6) / 4
        self.assertAlmostEqual(float(rx1["limit_ms"]), 307.95, delta=2)
        self.assertAlmostEqual(float(in_time["limit_ms"]), 403.375, delta=1)
        for line in (rx1, in_time):
            self.assertLess(float(line["limit_low_ms"]), float(line["limit_ms"]))
            self.assertLess(float(line["limit_ms"]), float(line["limit_high_ms"]))
            self.assertEqual((line["as_predicted"], line["equation_confirmed"]), ("1", "1"))
        with (self.folder / "e1/points.csv").open(encoding="ascii") as handle:
            points = [row for row in csv.DictReader(handle) if row["runs_as_predicted"]]
        self.assertEqual({row["quantity"] for row in points}, {"RX1", "RX2"})
        good = sum(int(row["runs_as_predicted"]) for row in points)
        self.assertGreater(good / sum(int(row["runs"]) for row in points), 0.97)

    def test_wrong_prediction(self):
        """The server is 30 ms slower: the prediction is wrong, and the equation is right."""
        self.campaign(shift=30_000)
        for line, difference in zip(self.run_analysis("e1"), (-15, -7.5), strict=True):
            self.assertEqual((line["as_predicted"], line["equation_confirmed"]), ("0", "1"))
            self.assertAlmostEqual(float(line["difference_ms"]), difference, delta=2)
            self.assertAlmostEqual(float(line["p_ms"]), 370, delta=2)

    def test_wrong_equation(self):
        """The gateway needs 10 ms more than the equation says."""
        self.campaign(lead_time=52_500)
        for line, difference in zip(self.run_analysis("e1"), (-5, -2.5), strict=True):
            self.assertEqual(line["equation_confirmed"], "0")
            self.assertAlmostEqual(float(line["equation_difference_ms"]), difference, delta=1.5)

    def test_loss(self):
        rows = [{"run": f"a{number}", "delay_ms": 380, "loss_pct": 10, "uplinks": 50, "radio_busy": 0,
                 "RX1": 0, "RX2": 33, "LOST": 8, "NO_ORDER": 9} for number in range(5)]  # fmt: skip
        self.write("e2/runs.csv", rows)
        lines = {row["quantity"]: row for row in self.run_analysis("e2")}
        self.assertEqual([lines[name]["predicted_pct"] for name in analyse.CLASSES], ["0.0", "65.6", "15.4", "19.0"])
        self.assertEqual({row["runs_as_predicted"] for row in lines.values()}, {"5"})
        self.assertEqual(lines["RX2"]["mean_pct"], "66.0")

    def test_loss_that_is_not_as_predicted(self):
        rows = [{"run": "a", "delay_ms": 100, "loss_pct": 10, "uplinks": 250, "radio_busy": 0,
                 "RX1": 170, "RX2": 0, "LOST": 0, "NO_ORDER": 80}]  # fmt: skip
        self.write("e2/runs.csv", rows)
        self.assertEqual({row["quantity"]: row["runs_as_predicted"] for row in self.run_analysis("e2")},
                         {"RX1": "0", "RX2": "1", "LOST": "1", "NO_ORDER": "0"})  # fmt: skip

    def test_load(self):
        self.write("prediction-load.csv", [{"rx_window": 0, "rx2_sf": 12, "devices": 50, "delay_ms": 380, "accepted_pct": 80,
                                            "transmitted_pct": 25, "low_pct": 24, "high_pct": 26, "on_air_pct": 71}])  # fmt: skip
        rows = [{"run": f"a{busy}", "delay_ms": 380, "devices": 50, "uplinks": 100, "radio_busy": busy,
                 "RX1": 0, "RX2": 80, "LOST": 20, "NO_ORDER": 0} for busy in (54, 55, 56)]  # fmt: skip
        self.write("e3/runs.csv", rows)
        accepted, sent = self.run_analysis("e3")
        self.assertEqual((accepted["mean_pct"], sent["mean_pct"], sent["sd_pct"]), ("80.0", "25.0", "1.0"))
        self.assertEqual((accepted["runs_as_predicted"], sent["runs_as_predicted"]), ("", "3"))


class Loss(unittest.TestCase):
    def test_prediction(self):
        table = analyse.predictions("e2", DATA)
        self.assertEqual(set(table), {(delay, loss) for delay in (100, 380) for loss in (0, 1, 5, 10)})
        for setting, expected in {(100, 1): (98.01, 0, 0, 1.99), (380, 1): (0, 96.0596, 1.9504, 1.99)}.items():
            for name, value in zip(analyse.CLASSES, expected, strict=True):
                for part in table[setting][name]:
                    self.assertAlmostEqual(part, value, places=3)


@unittest.skipUnless((DATA / "prediction-limits.csv").exists(), "no published prediction")
class Published(unittest.TestCase):
    def test_in_time(self):
        """The interval of RX1 or RX2 together: near the limit of RX1, RX2 still gets each order."""
        e1, e4 = analyse.predictions("e1", DATA), analyse.predictions("e4", DATA)
        self.assertGreater(e1[(306,)]["RX1"][0], 0)
        self.assertGreater(e1[(306,)]["RX2"][0], 0)
        self.assertEqual(e1[(306,)]["in_time"], (100, 100, 100))
        self.assertEqual(e1[(402,)]["in_time"], e1[(402,)]["RX2"])
        self.assertEqual(e4[(2305,)]["in_time"], e4[(2305,)]["RX1"])
        self.assertLess(e4[(2305,)]["in_time"][0], 100)

    def test_each_experiment_has_its_prediction(self):
        for name in ("e1", "e2", "e3", "e4", "e5", "e7", "e8", "e9", "e10"):
            self.assertTrue(analyse.predictions(name, DATA), name)

    def test_limits(self):
        """The file has the same values as the calculation from data/e0. p2 is in predict.sh."""
        p2 = [line for line in (ROOT / "bench/predict.sh").read_text(encoding="utf-8").splitlines() if "P2_MS=" in line]
        lines = analyse.predicted_limits(DATA / "e0/runs", p2[0].split("=")[1])
        with (DATA / "prediction-limits.csv").open(encoding="ascii") as handle:
            self.assertEqual(lines, list(csv.DictReader(handle)))

    def test_e0(self):
        """Only the time of the server: no loss, and delays where each order is in time."""
        environments = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((DATA / "e0/runs").glob("*.json"))]
        self.assertEqual({env["loss_pct"] for env in environments}, {0})
        self.assertLessEqual(max(env["delay_ms"] for env in environments), 200)


if __name__ == "__main__":
    unittest.main()
