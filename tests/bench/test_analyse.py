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
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import analyse  # noqa: E402
import causes  # noqa: E402
import model  # noqa: E402
import plan  # noqa: E402
import second_machine  # noqa: E402

DATA = ROOT / "data"
VENV = ROOT / "bench/.venv/bin/python"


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
        self.assertEqual(analyse.crossing([300, 302, 304], [80, 60, 40]), (303, 302, 304))
        self.assertEqual(analyse.crossing([300, 350], [100, 0]), (325, 300, 350))
        self.assertEqual(analyse.crossing([300, 302, 304], [50, 50, 0]), (302, 302, 304))

    def test_crossing_with_neighbours_in_the_wrong_order(self):
        self.assertEqual(analyse.crossing([300, 302, 304, 306], [100, 40, 60, 0]), (304, 304, 306))

    def test_no_crossing(self):
        self.assertIsNone(analyse.crossing([0, 100, 200], [100, 100, 98]))
        self.assertIsNone(analyse.crossing([0, 100, 200], [10, 5, 0]))


class Interval(unittest.TestCase):
    """How often does the interval of a limit contain the true limit? Simulated campaigns with the delays of e1, e20 and
    e21. Each of their runs has the times p of one stored run, chosen at random, so the true limit is known."""

    CAMPAIGNS = 200

    def shares(self, folder: str, p2: str | None, window: str, delays: list[float]) -> list[list[float]]:
        """The rate of each stored run at each delay."""
        measured = model.measured_runs([DATA / folder / "runs"], "")
        values = [model.one_value(name, p2 if name == "p2" else None, getattr(measured, name)) for name in ("e", "p2", "k")]
        times = model.Times(*values, lead_time=42_500, rx1_delay=10**6)
        parts = 1 if window == "RX1" else 2
        return [[100 * sum(model.shares(run, round(1000 * delay), times)[:parts]) / len(run) for run in measured.p] for delay in delays]

    def coverage(self, name: str, folder: str, p2: str | None, window: str, low: float, high: float) -> tuple[float, float]:
        """Percent of the campaigns whose interval contains the true limit: the draws of the runs alone, then with the two
        measured delays around the limit."""
        delays = sorted({float(run["delay_ms"]) for run in analyse.read_csv(DATA / name / "runs.csv") if low <= float(run["delay_ms"]) <= high})
        rates = self.shares(folder, p2, window, delays)
        truth = analyse.crossing(delays, [sum(values) / len(values) for values in rates])[0]
        generator, alone, together = random.Random(1), 0, 0
        for _ in range(self.CAMPAIGNS):
            groups = {delay: [{"RX1": rate, "uplinks": 100} for rate in generator.choices(values, k=5)] for delay, values in zip(delays, rates, strict=True)}
            _, first, last, *steps = analyse.limit(groups, ("RX1",))
            alone += first <= truth <= last
            together += min(first, *steps) <= truth <= max(last, *steps)
        return 100 * alone / self.CAMPAIGNS, 100 * together / self.CAMPAIGNS

    def test_coverage(self):
        """data/README.md: 81 to 90 % with the draws alone, and 91 to 100 % with the two delays."""
        with unittest.mock.patch.object(analyse, "DRAWS", 200):
            for name, folder, p2 in (("e1", "e0", "1.60"), ("e20", "e20", None), ("e21", "e21", None)):
                for window, low, high in (("RX1", 280, 350), ("in_time", 380, 430)):
                    alone, together = self.coverage(name, folder, p2, window, low, high)
                    self.assertTrue(80 <= alone < 91, (name, window, alone))
                    self.assertGreaterEqual(together, 91, (name, window))

    def test_each_limit_contains_the_equation(self):
        """The statement of data/README.md, with the stored tables."""
        for table in sorted(DATA.glob("e*/limits.csv")):
            for line in analyse.read_csv(table) if table.parent.name != "e17" else []:
                values = [float(line[name]) for name in analyse.LIMIT_COLUMNS[1:]]
                self.assertTrue(min(values) <= float(line["equation_ms"]) <= max(values), (table.parent.name, line["window"]))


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
        self.write("e1/runs.csv", self.runs(delays, 5, shift, gateway))

    def runs(self, delays, repetitions, shift, gateway):
        rows = []
        for delay in delays:
            for number in range(repetitions):
                samples = self.samples(50, self.P + shift + round(self.generator.gauss(0, 3_000)))
                counts = model.shares(samples, delay * 1000, gateway)
                rows.append({"run": f"d{delay}-{number}", "delay_ms": delay, "uplinks": 50, "radio_busy": 0,
                             "p_50_ms": model.median(samples) / 1000,
                             **dict(zip(("RX1", "RX2", "LOST"), counts, strict=True)), "NO_ORDER": 0})  # fmt: skip
        return rows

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

    def second(self, shift, lead_time=42_500, delays=None):
        """e6: the exit code, and the lines of data/e6/limits.csv, after e1 on the first machine."""
        self.campaign()
        self.run_analysis("e1")
        gateway = dataclasses.replace(self.TIMES, lead_time=lead_time)
        self.write("e6/runs.csv", self.runs(delays or plan.CAMPAIGNS["e6"]["delay_ms"], 3, shift, gateway))
        errors = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(errors):
            sys.argv = ["second_machine.py", "--data", str(self.folder)]
            code = second_machine.main()
        path = self.folder / "e6/limits.csv"
        return code, analyse.read_csv(path) if path.exists() else [], errors.getvalue()

    def test_second_machine(self):
        """Its server is 30 ms slower. The equation gives its limits, and the line of the first machine does not change."""
        code, lines, _ = self.second(shift=30_000)
        self.assertEqual([(line["machine"], line["window"]) for line in lines],
                         [("first", "RX1"), ("first", "in_time"), ("second", "RX1"), ("second", "in_time")])  # fmt: skip
        first = analyse.read_csv(self.folder / "e1/limits.csv")
        self.assertEqual([line["limit_ms"] for line in lines[:2]], [line["limit_ms"] for line in first])
        # (1000 - 42.5 - 0.8 - 0.8 - 370) / 2 and (2000 - 42.5 - 0.8 - 1.6 - 370 - 1.6) / 4
        self.assertAlmostEqual(float(lines[2]["limit_ms"]), 292.95, delta=3)
        self.assertAlmostEqual(float(lines[3]["limit_ms"]), 395.875, delta=2)
        self.assertAlmostEqual(float(lines[2]["p_ms"]), 370, delta=2)
        self.assertEqual((code, [line["equation_confirmed"] for line in lines]), (0, ["1"] * 4))

    def test_second_machine_with_another_gateway(self):
        """20 ms more than the equation says: a result, and no error."""
        code, lines, _ = self.second(shift=0, lead_time=62_500)
        self.assertEqual((code, [line["equation_confirmed"] for line in lines]), (0, ["1", "1", "0", "0"]))

    def test_second_machine_without_a_limit(self):
        code, lines, errors = self.second(shift=0, delays=[0, 100, 200])
        self.assertEqual((code, lines), (2, []))
        self.assertIn("RX1 does not cross 50 %", errors)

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

    def test_loss_with_the_bridge_on_the_gateway(self):
        """e22: the five runs together, and an uplink without an order is lost too. One run far from the others changes nothing."""
        table = "".join(f",{name}{part}_pct" for name in ("rx1", "rx2", "lost") for part in ("", "_low", "_high"))
        (self.folder / "prediction-e22.csv").write_text(f"delay_ms,loss_pct{table}\n380,10,0,0,0,76,70,82,24,18,30\n", encoding="ascii")
        for lost, expected in (((20, 20, 20, 20, 38), "5"), ((16, 16, 16, 16, 16), "0")):
            rows = [{"run": f"a{number}", "delay_ms": 380, "loss_pct": 10, "uplinks": 50, "radio_busy": 0, "RX1": 0,
                     "RX2": 50 - count // 2, "LOST": count // 2 - 1, "NO_ORDER": 1} for number, count in enumerate(lost)]  # fmt: skip
            self.write("e22/runs.csv", rows)
            lines = {row["quantity"]: row for row in self.run_analysis("e22")}
            self.assertEqual(list(lines), ["RX1", "RX2", "LOST"])
            self.assertEqual([line["runs_as_predicted"] for line in lines.values()], ["5", expected, expected])
            self.assertEqual(lines["LOST"]["mean_pct"], f"{sum(lost) / 5:.1f}")

    # --- E11 to E16: artificial campaigns with the published tables ---

    TABLES = ("e11", "e12", "e13", "e14", "e15")

    def tables(self):
        for folder in analyse.SETS:
            (self.folder / folder).mkdir(exist_ok=True)
            for name in (*self.TABLES, "limits-2"):
                (self.folder / folder / f"prediction-{name}.csv").write_bytes((DATA / folder / f"prediction-{name}.csv").read_bytes())

    def points(self, name, rows, **changes):
        """The rows of a campaign of five runs with these numbers, and the results: {(setting, quantity): line}.
        rows: {setting: classes}. The uplinks of one run are 50 if nothing else is given."""
        self.tables()
        runs = []
        for number, (values, classes) in enumerate(rows):
            empty = dict.fromkeys(("RX1", "RX2", "LOST", "NO_ORDER", "COPY", "not_received", "radio_busy"), 0)
            for repetition in range(5):
                runs.append({"run": f"a{number}-{repetition}", "uplinks": 50, "p_50_ms": 341.5} | changes | values | empty | classes)
        self.write(f"{name}/runs.csv", runs)
        self.output = io.StringIO()
        with contextlib.redirect_stderr(self.output):
            self.run_analysis_of(name)
        with (self.folder / name / "points.csv").open(encoding="ascii") as handle:
            return list(csv.DictReader(handle))

    def run_analysis_of(self, name):
        sys.argv = ["analyse.py", name, "--data", str(self.folder)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(analyse.main(), 0)

    def failures(self, lines):
        """The rates that are not as predicted. The program must also say each one."""
        found = [line for line in lines if line["runs_as_predicted"] not in ("", line["runs"])]
        said = [line for line in self.output.getvalue().splitlines() if line.startswith("not as predicted: ")]
        self.assertEqual(len(said), len(found), self.output.getvalue())
        return [(*list(line.values())[: list(line).index("quantity")], line["quantity"], line["runs_as_predicted"]) for line in found]

    PAIRS = [(50, 150, "slow", "RX1"), (50, 260, "slow", "RX1"), (290, 400, "slow", "RX2"), (290, 455, "slow", "LOST"),
             (290, 500, "slow", "RX1"), (290, "", "alone", "RX1"), (290, 470, "random", ""), (290, 470, "priority", "")]  # fmt: skip

    def pairs(self, **changed):
        """changed: the class of 290 ; 500, or the numbers of the random line."""
        rows = []
        for fast, slow, choice, name in self.PAIRS:
            signal, priority = {"slow": ("-1,8", ""), "priority": ("", "100,1")}.get(choice, ("", ""))
            classes = {name: 50} if name else {"RX1": 25, "LOST": 25} if choice == "random" else {"RX1": 49, "LOST": 1}
            classes = changed.get(f"{choice}{slow}", classes)
            rows.append(({"delay_ms": fast, "second_delay_ms": slow, "signal": signal, "priority": priority}, classes | {"COPY": 50 if slow else 0}))
        return rows

    def test_two_gateways(self):
        lines = self.points("e11", self.pairs())
        self.assertEqual(self.failures(lines), [])
        self.assertEqual(list(lines[0])[:4], ["delay_ms", "second_delay_ms", "choice", "quantity"])
        self.assertEqual({(line["delay_ms"], line["second_delay_ms"], line["choice"]) for line in lines},
                         {(str(fast), str(slow), choice) for fast, slow, choice, _ in self.PAIRS})  # fmt: skip
        self.assertEqual({line["quantity"] for line in lines}, {"RX1", "RX2", "LOST"})
        self.assertEqual({(line["runs"], line["uplinks"]) for line in lines}, {("5", "250")})

    def test_server_that_keeps_a_late_copy(self):
        """LOST at 290 ; 500: section 14 says that this shows a wrong fact."""
        found = self.failures(self.points("e11", self.pairs(slow500={"LOST": 50})))
        self.assertEqual(found, [("290", "500", "slow", "RX1", "0"), ("290", "500", "slow", "LOST", "0")])
        self.assertIn("not as predicted: delay_ms 290, second_delay_ms 500, choice slow, LOST: 100.0 %, "
                      "predicted 0.0 % (0.0 to 0.0), 0 of 5 runs", self.output.getvalue())  # fmt: skip

    def test_choice_that_is_not_random(self):
        """All five runs together: 60 % is not possible by chance, and a single run of 60 % is."""
        found = self.failures(self.points("e11", self.pairs(random470={"RX1": 30, "LOST": 20})))
        self.assertEqual({line[3:] for line in found}, {("RX1", "0"), ("LOST", "0")})
        self.points("e11", self.pairs())
        runs = analyse.read_csv(self.folder / "e11/runs.csv")
        for run, number in zip([run for run in runs if run["second_delay_ms"] == "470" and not run["priority"]], (30, 20, 28, 22, 25), strict=True):
            run |= {"RX1": number, "LOST": 50 - number}
        self.write("e11/runs.csv", runs)
        self.output = io.StringIO()
        with contextlib.redirect_stderr(self.output):
            self.run_analysis_of("e11")
        lines = analyse.read_csv(self.folder / "e11/points.csv")
        self.assertEqual(self.failures(lines), [])

    def test_two_directions(self):
        """Only the sum counts. Wrong fact: the direction to the server counts two times."""
        rows = [({"delay_ms": up, "delay_down_ms": 610 - up}, {"RX1": 33, "RX2": 17}) for up in (100, 305, 510)]
        lines = self.points("e12", rows)
        self.assertEqual(self.failures(lines), [])
        self.assertEqual({(line["delay_up_ms"], line["delay_down_ms"]) for line in lines}, {("100", "510"), ("305", "305"), ("510", "100")})
        rows[2] = (rows[2][0], {"LOST": 50})
        self.assertEqual({line[:3] for line in self.failures(self.points("e12", rows))}, {("510", "100", name) for name in ("RX1", "RX2", "LOST")})

    def bridge(self, limit, near=range(792, 821, 4)):
        """limit: of RX2 in ms. The rates fall from 100 to 0 % in 20 ms around it."""
        delays = (0, 200, 300, 400, 600, 780, *near)
        rows = []
        for delay in delays:
            good = max(0, min(50, round(50 * (0.5 - (delay - limit) / 20))))
            rows.append(({"delay_ms": delay}, {"RX1": 50} if delay < 307 else {"RX2": good, "LOST": 50 - good}))
        return rows

    def test_bridge_on_the_gateway(self):
        """One limit: between 300 and 400 ms there is no run, so the limit of RX1 (307 ms) is not measured."""
        self.points("e13", self.bridge(806.4))
        (in_time,) = self.run_analysis("e13")
        self.assertEqual((in_time["window"], in_time["as_predicted"], in_time["equation_confirmed"]), ("in_time", "1", "1"))
        self.assertAlmostEqual(float(in_time["limit_ms"]), 806.4, delta=0.5)

    def test_bridge_that_waits(self):
        """TCP waits 40 ms for an acknowledgement: the limit is 20 ms lower."""
        found = self.failures(self.points("e13", self.bridge(786.4)))
        self.assertTrue({("796", "RX2"), ("800", "RX2")} & {line[:2] for line in found})
        (in_time,) = self.run_analysis("e13")
        self.assertEqual((in_time["as_predicted"], in_time["equation_confirmed"]), ("0", "0"))

    def test_faster_server(self):
        """p is 315 ms: the second set, also in the line of the limit. 311 ms: the third one. With 341 ms, most of the delays near the
        limit have no published prediction in the first set: the columns stay empty, and the limit is compared with the first set."""
        for p, limit, predicted, known in ((315.4, 820.7, "820.7", 16), (310.8, 823.0, "823.0", 16), (341.5, 806.4, "806.4", 8)):
            lines = self.points("e13", self.bridge(limit, range(802, 830, 3)), p_50_ms=p)
            self.assertEqual(sum(line["predicted_pct"] != "" for line in lines if line["quantity"] == "RX2"), known)
            self.assertEqual({line["runs_as_predicted"] for line in lines if line["predicted_pct"] == ""} - {""}, set())
            (in_time,) = self.run_analysis("e13")
            self.assertEqual((in_time["predicted_ms"], in_time["as_predicted"], in_time["equation_confirmed"]), (predicted, "1", "1"))

    def test_random_delay(self):
        good = {(300, 40): {"RX1": 30, "RX2": 20}, (343, 40): {"RX1": 5, "RX2": 45}, (400, 40): {"RX2": 28, "LOST": 22}, (343, ""): {"RX2": 50}}
        rows = [({"delay_ms": delay, "jitter_ms": jitter}, classes) for (delay, jitter), classes in good.items()]
        lines = self.points("e14", rows)
        self.assertEqual(self.failures(lines), [])
        self.assertEqual({(line["delay_ms"], line["jitter_ms"]) for line in lines}, {("300", "40"), ("343", "40"), ("400", "40"), ("343", "0")})
        rows[1] = (rows[1][0], {"RX2": 50})  # as if the delay was constant
        self.assertEqual({line[:3] for line in self.failures(self.points("e14", rows))}, {("343", "40", "RX1"), ("343", "40", "RX2")})

    def test_deaf_gateway(self):
        """The rates are parts of all the uplinks that the devices sent, also of those that the gateway did not hear."""
        setting = {"delay_ms": 380, "devices": 50, "rx2_sf": 12, "rx_window": 0, "uplinks": 750}
        good = {"RX2": 285, "LOST": 72, "not_received": 393, "radio_busy": 155}
        lines = self.points("e15", [(setting, good)])
        self.assertEqual(self.failures(lines), [])
        self.assertEqual([(line["quantity"], line["mean_pct"]) for line in lines],
                         [("not_received", "52.4"), ("accepted", "38.0"), ("transmitted", "17.3")])  # fmt: skip
        hears = {"RX2": 593, "LOST": 157, "radio_busy": 409}  # like E3: the gateway hears each uplink
        self.assertEqual({line[-2] for line in self.failures(self.points("e15", [(setting, hears)]))}, {"not_received", "accepted", "transmitted"})

    def repeated(self, second="NO_ORDER"):
        """e16: 20 frames in each run, each one two times. The class of the second one comes from the file of the tool."""
        rows = []
        for delay, first in ((100, "RX1"), (500, "LOST")):
            for repetition in (1, 2):
                name = f"d{delay}-{repetition}"
                rows.append({"run": name, "delay_ms": delay, "uplinks": 20, "RX1": 0, "RX2": 0, "LOST": 0, "NO_ORDER": 0, "COPY": 0, "radio_busy": 0})
                lines = [{"dev_addr": f"0000000{number % 8}", "f_cnt": number // 8, "class": first} for number in range(20)]
                lines += [line | {"class": second} for line in lines]
                self.write(f"e16/runs/{name}.tool.csv", lines)
        self.write("e16/runs.csv", rows)

    def e16(self, second):
        (self.folder / "e16/runs").mkdir(parents=True, exist_ok=True)
        self.repeated(second)
        self.output = io.StringIO()
        with contextlib.redirect_stderr(self.output):
            self.run_analysis_of("e16")
        return analyse.read_csv(self.folder / "e16/points.csv")

    def test_repeated_frame(self):
        lines = self.e16("NO_ORDER")
        self.assertEqual(self.failures(lines), [])
        self.assertEqual([(line["delay_ms"], line["quantity"], line["mean_pct"], line["uplinks"]) for line in lines], [
            ("100", "first_RX1", "100.0", "40"), ("100", "first_LOST", "0.0", "40"), ("100", "repeated_NO_ORDER", "100.0", "40"),
            ("500", "first_RX1", "0.0", "40"), ("500", "first_LOST", "100.0", "40"), ("500", "repeated_NO_ORDER", "100.0", "40"),
        ])  # fmt: skip

    def test_order_for_a_repeated_frame(self):
        found = self.failures(self.e16("RX1"))
        self.assertEqual(found, [("100", "repeated_NO_ORDER", "0"), ("500", "repeated_NO_ORDER", "0")])

    def test_missing_repetition(self):
        """A file without the second frames is an error, not a good result."""
        (self.folder / "e16/runs").mkdir(parents=True)
        self.repeated()
        path = self.folder / "e16/runs/d100-1.tool.csv"
        path.write_text("".join(path.read_text(encoding="ascii").splitlines(keepends=True)[:21]), encoding="ascii")
        sys.argv = ["analyse.py", "e16", "--data", str(self.folder)]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(analyse.main(), 2)

    def test_causes_of_two_gateways(self):
        """causes.py works with the new settings, and a copy is not an uplink."""
        self.points("e11", self.pairs())
        with (self.folder / "e11/runs.csv").open(encoding="ascii") as handle:
            names = [row["run"] for row in csv.DictReader(handle)]
        columns = ("confirmed", "complete", "rx1_arrival_ms", "rx1_answer", "rx1_margin_ms", "rx2_arrival_ms", "rx2_answer", "rx2_margin_ms", "radio_busy")
        row = dict(zip(columns, ("1", "1", "900", "NONE", "57.5", "", "", "", "0"), strict=True))
        (self.folder / "e11/runs").mkdir()
        for name in names:
            self.write(f"e11/runs/{name}.tool.csv", [row | {"class": "RX1"}, row | {"class": "COPY", "rx1_arrival_ms": "", "rx1_answer": ""}])
        lines = causes.causes(self.folder / "e11")
        self.assertEqual({(line["runs"], line["uplinks"], line["rx1_NONE"], line["no_order"]) for line in lines}, {(5, 5, 5, 0)})
        self.assertEqual([(line["delay_ms"], line["second_delay_ms"], line["choice"]) for line in lines][:3],
                         [("50", "150", "slow"), ("50", "260", "slow"), ("290", "", "alone")])  # fmt: skip

    def test_load(self):
        self.write("prediction-load.csv", [{"rx_window": 0, "rx2_sf": 12, "devices": 50, "delay_ms": 380, "accepted_pct": 80,
                                            "transmitted_pct": 25, "low_pct": 24, "high_pct": 26, "on_air_pct": 71}])  # fmt: skip
        rows = [{"run": f"a{busy}", "delay_ms": 380, "devices": 50, "uplinks": 100, "radio_busy": busy,
                 "RX1": 0, "RX2": 80, "LOST": 20, "NO_ORDER": 0} for busy in (54, 55, 56)]  # fmt: skip
        self.write("e3/runs.csv", rows)
        accepted, sent = self.run_analysis("e3")
        self.assertEqual((accepted["mean_pct"], sent["mean_pct"], sent["sd_pct"]), ("80.0", "25.0", "1.0"))
        self.assertEqual((accepted["runs_as_predicted"], sent["runs_as_predicted"]), ("", "3"))


class SecondModel(unittest.TestCase):
    """E17, by hand. p = 458 ms, R = 1 s, m = 42.5 ms, e = 0.8 ms, k = 0.7 ms.
    Gateway, RX1: 2 d + 0.8 + 458 + 0.7 + 42.5 < 1000, d below 249 ms. RX2: d below 749 ms.
    Server, RX1: 1000 - 458 >= d + 0.4 + 32.5, d up to 509.1 ms. RX2: up to 1509.1 ms."""

    TIMES = model.Times(e=800, p2=0, k=700, lead_time=42_500, rx1_delay=10**6)

    def test_rule(self):
        """Results: RX1, RX2, LOST, NO_ORDER, and LOST although RX2 was possible."""
        for delay, expected in {
            0: (1, 0, 0, 0, 0), 248_999: (1, 0, 0, 0, 0), 249_000: (0, 0, 1, 0, 1), 509_100: (0, 0, 1, 0, 1), 509_101: (0, 1, 0, 0, 0),
            748_999: (0, 1, 0, 0, 0), 749_000: (0, 0, 1, 0, 0), 1_509_100: (0, 0, 1, 0, 0), 1_509_101: (0, 0, 0, 1, 0),
        }.items():  # fmt: skip
            self.assertEqual(model.second_shares([458_000], delay, self.TIMES), expected, delay)

    def test_longer_delay_of_the_window(self):
        """R = 5 s: the zone starts at 2249 ms, 2 s later. RX2 is possible up to 2749 ms, and the server keeps RX1."""
        times = dataclasses.replace(self.TIMES, rx1_delay=5 * 10**6)
        for delay, expected in {2_248_999: (1, 0, 0, 0, 0), 2_249_000: (0, 0, 1, 0, 1), 2_749_000: (0, 0, 1, 0, 0)}.items():
            self.assertEqual(model.second_shares([458_000], delay, times), expected, delay)

    def test_complete_round_trip(self):
        """E19. The server, RX1: 1000 - 458 >= 2 d + 0.8 + 32.5, d up to 254.35 ms. RX2: up to 754.35 ms. The gateway does
        not change, so 5 ms are left where the server is wrong."""
        times = dataclasses.replace(self.TIMES, full_rtt=True)
        for delay, expected in {
            0: (1, 0, 0, 0, 0), 248_999: (1, 0, 0, 0, 0), 249_000: (0, 0, 1, 0, 1), 254_350: (0, 0, 1, 0, 1), 254_351: (0, 1, 0, 0, 0),
            748_999: (0, 1, 0, 0, 0), 749_000: (0, 0, 1, 0, 0), 754_350: (0, 0, 1, 0, 0), 754_351: (0, 0, 0, 1, 0),
        }.items():  # fmt: skip
            self.assertEqual(model.second_shares([458_000], delay, times), expected, delay)

    def test_limits(self):
        self.assertEqual(model.second_limits_us([458_000], self.TIMES), (249_000, 509_101, 749_000))
        self.assertEqual(model.second_limits_us([457_000, 458_000, 470_000], self.TIMES), (249_000, 509_101, 749_000))

    def test_together(self):
        """Many values of p, and the same results as one by one."""
        samples = [random.Random(number).randint(300_000, 700_000) for number in range(200)]
        for delay in range(0, 1_600_000, 25_000):
            single = [model.second_shares([p], delay, self.TIMES) for p in samples]
            self.assertEqual(model.second_shares(sorted(samples), delay, self.TIMES), tuple(map(sum, zip(*single, strict=True))))


class SecondAnalysis(unittest.TestCase):
    """E17 with a simulated server. It chooses the window with one half of the round trip, or with all of it (the older
    version of the server). The simulation does not use the code of the model."""

    DELAYS = sorted({*range(0, 1001, 50), 225, 275, 475, 525, 575, 725, 775})

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.random = random.Random(17)

    def write(self, name, rows):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)

    def uplink(self, number, delay, p, half):
        """One line of the tool. All in ms. Until the 6th uplink, the server takes RX1 without a test."""
        way = 2 * delay + 0.8
        known = way / 2 if half else way
        window = next((name for name, start in (("rx1", 1000), ("rx2", 2000)) if number < 5 or start - p >= known + 32.5), None)
        row = {"confirmed": 1, "complete": 1, "class": "NO_ORDER", "radio_busy": 0}
        row |= {f"{name}_{part}": "" for name in ("rx1", "rx2") for part in ("arrival_ms", "margin_ms", "answer")}
        if window is None:
            return row
        start = {"rx1": 1000, "rx2": 2000}[window]
        margin = start - way - p - 42.5
        accepted = margin > 0.7
        answer = "NONE" if accepted else "TOO_LATE" if margin > -42.5 else "TOO_EARLY"
        row |= {f"{window}_arrival_ms": f"{way + p:.3f}", f"{window}_margin_ms": f"{margin:.3f}", f"{window}_answer": answer}
        return row | {"class": window.upper() if accepted else "LOST"}

    def campaign(self, name, delays, repetitions, half=True, shift=0.0):
        """p from 408 to 509 ms, as in the other environment."""
        rows = []
        for delay in delays:
            for repetition in range(1, repetitions + 1):
                run = f"d{delay}-{repetition:02}"
                values = [self.random.uniform(408, 509) + shift for _ in range(55)]
                tool = [self.uplink(number, delay, p, half) for number, p in enumerate(values)]
                self.write(f"{name}/runs/{run}.tool.csv", tool)
                env = {"delay_ms": delay, "round_trip_ms": {"avg": 2 * delay + 0.8}, "server": "tts"}
                (self.folder / name / f"runs/{run}.json").write_text(json.dumps(env), encoding="ascii")
                counts = {key: sum(row["class"] == key for row in tool) for key in analyse.CLASSES}
                rows.append({"run": run, "delay_ms": delay, "uplinks": 55, "radio_busy": 0, "p_50_ms": f"{sorted(values)[27]:.3f}"} | counts)
        self.write(f"{name}/runs.csv", rows)

    def program(self, name, *arguments):
        """The exit code, the standard output and the error output."""
        command = [sys.executable, "-B", ROOT / "bench" / name, *arguments]
        result = subprocess.run(command, check=False, capture_output=True, text=True, cwd=ROOT)
        return result.returncode, result.stdout, result.stderr

    def predict(self):
        self.campaign("e0-tts", (0, 100), 3)
        options = (self.folder / "e0-tts/runs", "--server", "tts", "--e", "0.8", "--k", "0.7")
        delays = ("0:1000:50", *(f"{delay}:{delay}:1" for delay in (225, 275, 475, 525, 575, 725, 775)))
        for program, arguments, name in (
            ("model.py", (*options, "--delays", *delays), "prediction-e17.csv"),
            ("analyse.py", ("--limits", *options), "prediction-limits-3.csv"),
        ):
            code, text, errors = self.program(program, *arguments)
            self.assertEqual(code, 0, errors)
            (self.folder / name).write_text(text, encoding="ascii")

    def analysis(self, **changes):
        """{(delay, quantity): line} and {window: line}"""
        self.predict()
        self.campaign("e17", self.DELAYS, 5, **changes)
        code, _, self.errors = self.program("analyse.py", "e17", "--data", self.folder)
        self.assertEqual(code, 0, self.errors)
        points = {(int(row["delay_ms"]), row["quantity"]): row for row in analyse.read_csv(self.folder / "e17/points.csv")}
        return points, {row["window"]: row for row in analyse.read_csv(self.folder / "e17/limits.csv")}

    def test_prediction(self):
        """The table of the other environment, which has nearly the same values of p: RX1, RX2 and LOST in %."""
        self.predict()
        rows = {int(row["delay_ms"]): row for row in analyse.read_csv(self.folder / "prediction-e17.csv")}
        self.assertEqual(sorted(rows), self.DELAYS)
        table = {225: (97, 0, 3, 3), 250: (48, 0, 52, 52), 475: (0, 17, 83, 83), 500: (0, 42, 58, 58), 525: (0, 65, 35, 35),
                 550: (0, 91, 9, 9), 725: (0, 97, 3, 0), 750: (0, 48, 52, 0)}  # fmt: skip
        table |= {delay: (100, 0, 0, 0) for delay in range(0, 201, 50)} | {delay: (0, 0, 100, 100) for delay in (275, *range(300, 451, 50))}
        table |= {delay: (0, 100, 0, 0) for delay in (575, 600, 650, 700)} | {delay: (0, 0, 100, 0) for delay in (775, *range(800, 1001, 50))}
        for delay, expected in table.items():
            for name, value in zip(("rx1", "rx2", "lost", "lost_rx2_possible"), expected, strict=True):
                self.assertAlmostEqual(float(rows[delay][f"{name}_pct"]), value, delta=6 if 0 < value < 100 else 0, msg=(delay, name))
            for name in ("rx1", "rx2", "lost", "no_order"):
                low, middle, high = (float(rows[delay][f"{name}{end}_pct"]) for end in ("_low", "", "_high"))
                self.assertTrue(low <= middle <= high, (delay, name))
            self.assertEqual(rows[delay]["no_order_high_pct"], "0.0")
        self.assertGreater(float(rows[250]["rx1_high_pct"]) - float(rows[250]["rx1_low_pct"]), 12)  # chance, and p that moves
        limits = {row["window"]: row for row in analyse.read_csv(self.folder / "prediction-limits-3.csv")}
        for name, value in {"RX1_end": 249, "RX2_start": 508, "RX2_end": 749}.items():
            self.assertAlmostEqual(float(limits[name]["predicted_ms"]), value, delta=5)
            self.assertLess(float(limits[name]["low_ms"]), float(limits[name]["predicted_ms"]))
            self.assertLess(float(limits[name]["predicted_ms"]), float(limits[name]["high_ms"]))
        self.assertEqual([limits[name]["per_ms"] for name in limits], ["-0.50", "-1.00", "-0.50"])

    def test_same_rule(self):
        points, limits = self.analysis()
        self.assertEqual({(line["runs"], line["uplinks"]) for line in points.values()}, {("5", "250")})  # not the first 5 of each run
        checked = [line for line in points.values() if line["runs_as_predicted"]]
        self.assertEqual({line["quantity"] for line in checked}, set(analyse.CLASSES))
        self.assertGreater(sum(line["runs_as_predicted"] == "5" for line in checked) / len(checked), 0.97)
        for delay in (300, 350, 400, 450):
            for name in ("LOST", "lost_rx2_possible"):
                self.assertEqual(points[delay, name]["mean_pct"], "100.0")
        self.assertEqual((points[650, "RX2"]["mean_pct"], points[800, "lost_rx2_possible"]["mean_pct"]), ("100.0", "0.0"))
        for name, value in {"RX1_end": 249, "RX2_start": 508, "RX2_end": 749}.items():
            self.assertAlmostEqual(float(limits[name]["limit_ms"]), value, delta=8)
            self.assertEqual(limits[name]["as_predicted"], "1", limits[name])

    def test_older_rule(self):
        """With the complete round trip, the server takes RX2 from 254 ms, and nothing is lost from 300 to 700 ms."""
        points, limits = self.analysis(half=False)
        for delay in range(300, 701, 50):
            self.assertEqual((points[delay, "RX2"]["mean_pct"], points[delay, "LOST"]["mean_pct"]), ("100.0", "0.0"))
        for delay in (300, 350, 400, 450):
            self.assertEqual((points[delay, "RX2"]["runs_as_predicted"], points[delay, "LOST"]["runs_as_predicted"]), ("0", "0"))
            self.assertIn(f"not as predicted: delay_ms {delay}, LOST: 0.0 %, predicted 100.0 % (100.0 to 100.0), 0 of 5 runs", self.errors)
        self.assertAlmostEqual(float(limits["RX2_start"]["limit_ms"]), 254, delta=8)
        self.assertEqual([limits[name]["as_predicted"] for name in ("RX1_end", "RX2_start", "RX2_end")], ["1", "0", "1"])

    def test_changed_server(self):
        """E19: the prediction with the complete round trip, and the two variants. There is no table of limits."""
        self.predict()
        options = ("--server", "tts", "--full-rtt", "--e", "0.8", "--k", "0.7", "--delays", "0:1000:50", "225:225:1", "275:275:1")
        code, text, errors = self.program("model.py", self.folder / "e0-tts/runs", *options)
        self.assertEqual(code, 0, errors)
        (self.folder / "prediction-e19.csv").write_text(text, encoding="ascii")
        rows = {int(row["delay_ms"]): row for row in analyse.read_csv(self.folder / "prediction-e19.csv")}
        for delay in range(300, 701, 50):
            self.assertEqual((rows[delay]["rx2_pct"], rows[delay]["lost_pct"]), ("100.0", "0.0"))
        # From p = 408 to 509 ms, equally distributed. RX1 below 456 ms, RX2 above 466.7 ms.
        for name, value in {"rx1": 47.5, "rx2": 42, "lost": 10.5}.items():
            self.assertAlmostEqual(float(rows[250][f"{name}_pct"]), value, delta=6)
        self.assertEqual((rows[800]["no_order_pct"], rows[800]["lost_pct"]), ("100.0", "0.0"))
        for half, lost in ((False, "0.0"), (True, "100.0")):
            self.campaign("e19", (200, 250, 300, 350, 400, 450, 500, 600, 700), 5, half=half)
            code, _, errors = self.program("analyse.py", "e19", "--data", self.folder)
            self.assertEqual(code, 0, errors)
            self.assertFalse((self.folder / "e19/limits.csv").exists())
            points = {(int(row["delay_ms"]), row["quantity"]): row for row in analyse.read_csv(self.folder / "e19/points.csv")}
            for delay in (300, 350, 400, 450):
                self.assertEqual((points[delay, "LOST"]["mean_pct"], points[delay, "LOST"]["uplinks"]), (lost, "250"))
                self.assertEqual(points[delay, "LOST"]["runs_as_predicted"], "0" if half else "5")

    @unittest.skipUnless(VENV.exists(), "no Python environment of the bench")
    def test_figure(self):
        """First E1 above E17. With E19, the official version above the changed one."""
        if subprocess.run([VENV, "-c", "import matplotlib"], capture_output=True, check=False).returncode != 0:
            self.skipTest("no matplotlib")
        self.analysis()
        shutil.copy(DATA / "prediction-e1.csv", self.folder)
        shutil.copytree(DATA / "e1", self.folder / "e1", ignore=shutil.ignore_patterns("runs"))
        command = [VENV, "-B", ROOT / "bench/figures.py", "servers", "--data", self.folder, "--output", self.folder / "figures"]
        subprocess.run(command, check=True, capture_output=True)
        before = (self.folder / "figures/servers.svg").read_text(encoding="utf-8")
        delays = [text for delay in self.DELAYS for text in [f"{delay}:{delay}:1"]]
        options = ("--server", "tts", "--full-rtt", "--e", "0.8", "--k", "0.7", "--delays", *delays)
        (self.folder / "prediction-e19.csv").write_text(self.program("model.py", self.folder / "e0-tts/runs", *options)[1], encoding="ascii")
        self.campaign("e19", (200, 250, 300, 350, 400, 450, 500, 600, 700), 5, half=False)
        self.assertEqual(self.program("analyse.py", "e19", "--data", self.folder)[0], 0)
        subprocess.run(command, check=True, capture_output=True)
        after = (self.folder / "figures/servers.svg").read_text(encoding="utf-8")
        self.assertTrue("<svg" in before and "<svg" in after)
        self.assertNotEqual(before, after)

    def test_changed_server_needs_its_option(self):
        """The rule belongs to the second server."""
        self.assertEqual(self.program("model.py", DATA / "e0/runs", "--p2", "1.6", "--full-rtt")[0], 2)

    def test_slower_server(self):
        """p is 30 ms longer: the prediction is wrong, and the equation with this p is right."""
        _, limits = self.analysis(shift=30)
        for name, difference in {"RX1_end": -15, "RX2_start": -30, "RX2_end": -15}.items():
            self.assertEqual(limits[name]["as_predicted"], "0")
            self.assertAlmostEqual(float(limits[name]["difference_ms"]), difference, delta=8)
            self.assertAlmostEqual(float(limits[name]["equation_difference_ms"]), 0, delta=8)

    def test_errors(self):
        """A file with other uplinks, runs of the other server, and options that this server does not have."""
        self.predict()
        self.campaign("e17", self.DELAYS, 5)
        path = self.folder / "e17/runs/d300-01.tool.csv"
        path.write_text("".join(path.read_text(encoding="ascii").splitlines(keepends=True)[:-1]), encoding="ascii")
        self.assertEqual(self.program("analyse.py", "e17", "--data", self.folder)[0], 2)
        runs = self.folder / "e0-tts/runs"
        for folder, options in ((DATA / "e0/runs", ("--server", "tts")), (runs, ()), (runs, ("--server", "tts", "--jitter", "40"))):
            code, text, _ = self.program("model.py", folder, "--e", "0.8", "--k", "0.7", *options)
            self.assertEqual((code, text), (2, ""), options)

    def test_causes(self):
        """causes.py has all the uplinks, also the first ones of each run."""
        self.campaign("e17", (350, 650), 2)
        lines = causes.causes(self.folder / "e17")
        self.assertEqual([(line["delay_ms"], line["uplinks"], line["rx1_NONE"], line["rx2_NONE"]) for line in lines], [("350", 110, 0, 0), ("650", 110, 0, 100)])

    def test_published_delays(self):
        """predict.sh makes a line for each delay of the list e17, and no other line."""
        text = (ROOT / "bench/predict.sh").read_text(encoding="utf-8")
        delays = {1000 * run["delay_ms"] for run in plan.plan(plan.CAMPAIGNS["e17"])}
        self.assertEqual(model.delays_us(text.split("delays=(")[1].split(")")[0].split()), sorted(delays))

    def test_published_delays_of_e19(self):
        """The same delays as e17, so that the figure has two complete curves. The list e19 has nine of them."""
        text = (ROOT / "bench/predict.sh").read_text(encoding="utf-8")
        lines = {name: next(line for line in text.splitlines() if f"prediction-{name}.csv" in line).split() for name in ("e17", "e19")}
        self.assertEqual([part for part in lines["e19"] if part != "--full-rtt"][:-1], lines["e17"][:-1])
        self.assertIn("--full-rtt", lines["e19"])
        self.assertIn('"${delays[@]}"', lines["e19"])
        self.assertLess({run["delay_ms"] for run in plan.plan(plan.CAMPAIGNS["e19"])}, {run["delay_ms"] for run in plan.plan(plan.CAMPAIGNS["e17"])})

    @unittest.skipUnless((DATA / "e0-tts/runs").exists(), "no campaign e0-tts")
    def test_texts_of_the_specification(self):
        """The values of section 15, and the tables of the sections 15 and 17: each delay of the files, rounded to 1 %."""
        text = (ROOT / "docs/spec/SPEC.md").read_text(encoding="utf-8")
        sections = {number: text.split(f"\n## {number}. ")[1].split("\n## ")[0].replace("**", "") for number in (15, 17)}
        measured = model.measured_runs([DATA / "e0-tts/runs"], server="tts")
        together = sorted(p for run in measured.p for p in run)
        first = " ".join(sections[15].split())
        self.assertIn(f"goes from {together[0] / 1000:.0f} to {together[-1] / 1000:.0f} ms, median {model.median(together) / 1000:.1f} ms", first)
        self.assertIn(f"These are {len(together)} values", first)
        self.assertIn(f"`e` is {model.median(measured.e) / 1000:.2f} ms and `k` is {model.median(measured.k) / 1000:.2f} ms", first)
        for number, name, columns in ((15, "e17", ("rx1", "rx2", "lost", "lost_rx2_possible")), (17, "e19", ("rx1", "rx2", "lost"))):
            lines = {}
            for cells in (line.strip("| ").split(" | ") for line in sections[number].splitlines() if line[:3].strip("| ").isdigit() and "%" in line):
                low, high = (int(value) for value in (cells[0].removesuffix(" ms").split(" to ") * 2)[:2])
                lines |= {(low, high): [int(cell.split(" %")[0]) for cell in cells[1:len(columns) + 1]]}
            compared = 0
            for row in analyse.read_csv(DATA / f"prediction-{name}.csv"):
                for (low, high), values in lines.items():
                    if low <= float(row["delay_ms"]) <= high:
                        self.assertEqual([round(float(row[f"{column}_pct"])) for column in columns], values, (name, row["delay_ms"]))
                        compared += 1
            self.assertEqual(compared, {"e17": 28, "e19": 14}[name])
        self.assertIn("| 250 ms | 53 % (45 to 62) | 37 % (28 to 46) | 9 % (6 to 15) | 47 % |", sections[17])
        for line in analyse.read_csv(DATA / "prediction-limits-3.csv"):
            self.assertIn(f"| {line['predicted_ms']} ms | {line['low_ms']} to {line['high_ms']} ms |", sections[15])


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
        for name in ("e1", "e2", "e3", "e4", "e5", "e7", "e8", "e9", "e10", "e22"):
            self.assertTrue(analyse.predictions(name, DATA), name)

    def test_each_run_has_its_prediction(self):
        """The settings of the lists are those of the published tables, not one more and not one less. e5, e7 and e9 to
        e15: of the two later sets, but the second one has another sum of the two directions of e12."""
        for folder, names in (("", ("e4", "e16", "e22")), ("p-315", (*analyse.FASTER_EXPERIMENTS, "e20")), ("p-311", (*analyse.FASTER_EXPERIMENTS, "e21"))):
            for name in names:
                planned = {analyse.setting(name, plan.complete(run)) for run in analyse.read_csv(ROOT / f"bench/campaigns/{name}.csv")}
                check = self.assertNotEqual if (folder, name) == ("p-315", "e12") else self.assertEqual
                check(planned, set(analyse.predictions(name, DATA / folder)), (folder, name))

    def test_limits(self):
        """The file has the same values as the calculation from data/e0. p2 is in predict.sh."""
        p2 = [line for line in (ROOT / "bench/predict.sh").read_text(encoding="utf-8").splitlines() if "P2_MS=" in line]
        lines = analyse.predicted_limits(DATA / "e0/runs", p2[0].split("=")[1])
        with (DATA / "prediction-limits.csv").open(encoding="ascii") as handle:
            self.assertEqual(lines, list(csv.DictReader(handle)))
        lines = analyse.predicted_limits(DATA / "e0/runs", p2[0].split("=")[1], bridge_on_gateway=True)
        with (DATA / "prediction-limits-2.csv").open(encoding="ascii") as handle:
            self.assertEqual(lines, list(csv.DictReader(handle)))

    def test_limits_of_the_faster_server(self):
        """The first 119 runs of e4, also when e4 has more runs, and the runs of e6 for the second computer. The interval has at least
        the tolerance of the equation."""
        moment = "2026-12-27T06:00:00Z"
        script = (ROOT / "bench/predict.sh").read_text(encoding="utf-8")
        self.assertIn(f"RUNS=(data/e4/runs --until {moment})", script)
        self.assertIn("RUNS=(data/e6/runs)\n", script)
        self.assertEqual(len(model.measured_runs([DATA / "e4/runs"], moment).p), 119)
        for folder, again, source, until, values in (
            ("p-315", "e20", "e4", moment, ("315.4", "4315.4", "165.4")), ("p-311", "e21", "e6", "", ("310.8", "4310.8", "160.8")),
        ):  # fmt: skip
            for name, bridge in (("prediction-limits.csv", False), ("prediction-limits-2.csv", True)):
                lines = [line | ({"experiment": again} if line["experiment"] == "e1" else {})
                         for line in analyse.predicted_limits(DATA / source / "runs", None, bridge, until) if line["experiment"] != "e4"]  # fmt: skip
                self.assertEqual(lines, analyse.read_csv(DATA / folder / name))
                for line in lines:
                    tolerance = analyse.TOLERANCE_MS[line["per_ms"]]
                    self.assertLessEqual(float(line["low_ms"]), float(line["predicted_ms"]) - tolerance + 0.05)
                    self.assertGreaterEqual(float(line["high_ms"]), float(line["predicted_ms"]) + tolerance - 0.05)
                    self.assertIn(line["p_ms"], values)

    def test_moment(self):
        for wrong in ("2026-12-27", "2026-12-27T06:00:00", "tomorrow"):
            with self.assertRaises(ValueError):
                model.measured_runs([DATA / "e0/runs"], wrong)
        with self.assertRaises(ValueError):  # no run is older
            model.measured_runs([DATA / "e0/runs"], "2026-12-01T00:00:00Z")

    def test_set(self):
        """The set whose p is nearer to that of the campaign. The change of e9 and e10 does not count."""
        runs = lambda *values: [{"p_50_ms": str(value)} for value in values]
        for name, p, folder in (
            ("e5", 315, "p-315"), ("e5", 341, ""), ("e5", 328, "p-315"), ("e5", 329, ""), ("e9", 4316, "p-315"), ("e9", 4340, ""),
            ("e20", 315, "p-315"), ("e20", 341, "p-315"), ("e10", 165, "p-315"), ("e10", 192, ""), ("e13", 310, "p-311"), ("e14", 315, "p-315"), ("e1", 315, ""), ("e4", 315, ""), ("e3", 315, ""),
            ("e5", 313, "p-311"), ("e5", 314, "p-315"), ("e9", 4311, "p-311"), ("e10", 161, "p-311"), ("e21", 311, "p-311"), ("e21", 341, "p-311"), ("e1", 311, ""), ("e3", 311, ""),
        ):  # fmt: skip
            self.assertEqual(analyse.published(name, runs(p, p, 9999), DATA), DATA / folder, (name, p))
        self.assertEqual(analyse.published("e5", [{"p_50_ms": ""}, {}], DATA), DATA)

    def test_set_of_each_campaign(self):
        """A choice by the measured p is not a choice after the result: for each stored campaign, it gives the last set that was on
        GitHub for its computer before its first run. The times are those of the pushes."""
        pushes = (("", "laptop", "2026-12-25T01:13:44Z"), ("p-315", "laptop", "2026-12-27T18:27:12Z"), ("p-311", "server", "2026-12-27T23:43:27Z"))
        for name in ("e1", "e4", *analyse.FASTER_EXPERIMENTS, *analyse.AGAIN):
            runs = analyse.read_csv(DATA / name / "runs.csv")
            first = min(run["date"] for run in runs)
            kernels = {json.loads(path.read_text(encoding="utf-8"))["kernel"] for path in (DATA / name / "runs").glob("*.json")}
            self.assertEqual(len(kernels), 1, name)
            computer = "laptop" if "WSL2" in kernels.pop() else "server"
            before = [folder for folder, place, push in pushes if place == computer and push < first]
            self.assertEqual(analyse.published(name, runs, DATA), DATA / before[-1], name)

    @staticmethod
    def cell(row, name):
        value, low, high = (row[f"{name}{end}_pct"] for end in ("", "_low", "_high"))
        whole = [bound if 0 < float(bound) < 1 or bound == "1.2" else f"{float(bound):.0f}" for bound in (low, high)]
        return f"{value} %" + ("" if low == high == value else f" ({whole[0]} to {whole[1]})")

    def test_tables_of_section_20(self):
        """The same for the second computer. Most of the settings of e11 have one class with 100.0 %, and the text says that they are
        the same classes as in section 19."""
        section = " ".join((ROOT / "docs/spec/SPEC.md").read_text(encoding="utf-8").split("\n## 20. ")[1].split("\n## 21. ")[0].split())
        expect, cell, folder = (lambda line: self.assertIn(line, section)), self.cell, DATA / "p-311"
        old = {(line["experiment"], line["window"]): f"{line['predicted_ms']} ms " for name in ("prediction-limits.csv", "prediction-limits-2.csv")
               for line in analyse.read_csv(DATA / "p-315" / name)}  # fmt: skip
        for name in ("prediction-limits.csv", "prediction-limits-2.csv"):
            for line in analyse.read_csv(folder / name):
                key = (line["experiment"], line["window"])
                if key != ("e13", "RX1"):  # not measured
                    window = "RX2" if key[0] == "e7" else line["window"].replace("in_time", "RX1 or RX2")
                    expect(f"| {window} | {line['predicted_ms']} ms | {line['low_ms']} to {line['high_ms']} ms | {old.get(key, '')}|")
        highest = lambda row: max(("rx1", "rx2", "lost"), key=lambda name: float(row[f"{name}_pct"]))
        before = {tuple(row[column] for column in ("delay_ms", "second_delay_ms", "choice")): row for row in analyse.read_csv(DATA / "p-315/prediction-e11.csv")}
        same = 0
        for row in analyse.read_csv(folder / "prediction-e11.csv"):
            if row["choice"] in ("slow", "alone"):
                name = highest(row)
                self.assertEqual((row[f"{name}_low_pct"], name), ("100.0", highest(before[row["delay_ms"], row["second_delay_ms"], row["choice"]])))
                same += row["choice"] == "slow"
            else:
                expect(f"{cell(row, 'rx1').replace('% (', '% in RX1 (')} and {cell(row, 'lost').replace('% (', '% LOST (')}.")
        expect(f"The results of the {same} settings of section 19")
        for row in analyse.read_csv(folder / "prediction-e12.csv"):
            expect(f"{row['delay_up_ms']} ; {row['delay_down_ms']}")
            expect(f"Each one gives {cell(row, 'rx1').replace('% (', '% in RX1 (')} and {cell(row, 'rx2').replace('% (', '% in RX2 (')}.")
        for row in analyse.read_csv(folder / "prediction-e14.csv"):
            setting = f"{row['delay_ms']} ms, {row['jitter_ms']} ms" if row["jitter_ms"] != "0" else f"{row['delay_ms']} ms, constant"
            expect(f"| {setting} | {' | '.join(cell(row, name) for name in ('rx1', 'rx2', 'lost'))} |")
        for row in analyse.read_csv(folder / "prediction-e15.csv"):
            expect(f"| SF{row['rx2_sf']} | {row['devices']} | {row['delay_ms']} ms | {' | '.join(cell(row, name) for name in ('not_received', 'accepted', 'transmitted'))} |")
        rates = {int(row["delay_ms"]): row for row in analyse.read_csv(folder / "prediction-e13.csv")}
        self.assertEqual({cell(row, "rx1") for delay, row in rates.items() if delay <= 300} | {cell(row, "rx2") for delay, row in rates.items() if 400 <= delay <= 814}, {"100.0 %"})
        expect(f"At 823 ms: {cell(rates[823], 'rx2').replace('% (', '% in RX2 (')}")

    def test_tables_of_section_19(self):
        """Each number of the text is in the files: the value with one decimal, then the range, if it is not one value."""
        text = (ROOT / "docs/spec/SPEC.md").read_text(encoding="utf-8")
        section = " ".join(text.split("\n## 19. ")[1].split("\n## 20. ")[0].split())
        cell = self.cell

        def expect(line):
            self.assertIn(line, section.replace("**", ""))

        folder = DATA / "p-315"
        old = {(line["experiment"].replace("e1", "e20") if line["experiment"] == "e1" else line["experiment"], line["window"]): line["predicted_ms"] for name in ("prediction-limits.csv", "prediction-limits-2.csv")
               for line in analyse.read_csv(DATA / name)}  # fmt: skip
        for name in ("prediction-limits.csv", "prediction-limits-2.csv"):
            for line in analyse.read_csv(folder / name):
                key = (line["experiment"], line["window"])
                if key != ("e13", "RX1"):  # not measured
                    window = "RX2" if key[0] == "e7" else line["window"].replace("in_time", "RX1 or RX2")
                    expect(f"| {window} | {line['predicted_ms']} ms | {line['low_ms']} to {line['high_ms']} ms | {old[key]} ms |")
        for row in analyse.read_csv(folder / "prediction-e11.csv"):
            if row["choice"] == "slow" and row["second_delay_ms"] not in ("150", "240", "260", "455", "480"):
                expect(f"| {row['delay_ms']} ; {row['second_delay_ms']} | {' | '.join(cell(row, name) for name in ('rx1', 'rx2', 'lost'))} |")
            else:  # two or three settings in one line, or a longer text for the setting
                expect(f" | {' | '.join(cell(row, name) for name in ('rx1', 'rx2', 'lost'))} |")
        for row in analyse.read_csv(folder / "prediction-e12.csv"):
            expect(f"{row['delay_up_ms']} ; {row['delay_down_ms']}")
            expect(f"Each one gives {cell(row, 'rx1').replace('% (', '% in RX1 (')} and {cell(row, 'rx2').replace('% (', '% in RX2 (')}.")
        for row in analyse.read_csv(folder / "prediction-e14.csv"):
            setting = f"{row['delay_ms']} ms, {row['jitter_ms']} ms" if row["jitter_ms"] != "0" else f"{row['delay_ms']} ms, constant"
            expect(f"| {setting} | {' | '.join(cell(row, name) for name in ('rx1', 'rx2', 'lost'))} |")
        for row in analyse.read_csv(folder / "prediction-e15.csv"):
            values = " | ".join(cell(row, name) for name in ("not_received", "accepted", "transmitted"))
            expect(f"| SF{row['rx2_sf']} | {row['devices']} | {row['delay_ms']} ms | {values} |")
        rates = {row["delay_ms"]: row for row in analyse.read_csv(folder / "prediction-e13.csv")}
        expect(f"At 300 ms: {cell(rates['300'], 'rx1').replace('% (', '% in RX1 (')}.")
        self.assertEqual([cell(rates[delay], "rx2") for delay in ("400", "600")], ["100.0 %"] * 2)
        expect(f"At 400 and 600 ms: 100.0 % in RX2. At 780 ms: {cell(rates['780'], 'rx2').replace('% (', '% in RX2 (')}.")

    def test_values_of_section_19(self):
        measured = model.measured_runs([DATA / "e4/runs"], "2026-12-27T06:00:00Z")
        together, medians = sorted(p for run in measured.p for p in run), [model.median(run) for run in measured.p]
        section = " ".join((ROOT / "docs/spec/SPEC.md").read_text(encoding="utf-8").split("\n## 19. ")[1].split())
        _, low, middle, high, _ = (f"{value / 1000:.1f}" for value in model.five_numbers(together))
        for text in (
            f"| `p` | median {middle} ms, 5 %: {low} ms, 95 %: {high} ms ({len(together)} uplinks) |",
            f"| `p`, median of one run | {min(medians) / 1000:.1f} to {max(medians) / 1000:.1f} ms |",
            f"| `e` | {model.median(measured.e) / 1000:.2f} ms |", f"| `k` | {model.median(measured.k) / 1000:.2f} ms |",
            f"| `p2` | {model.median(measured.p2) / 1000:.2f} ms ({len(measured.p2)} orders for RX2) |",
            f"`-d` gives the same round trip for the three settings, {642 + model.median(measured.e) / 1000:.1f} ms.",
        ):  # fmt: skip
            self.assertIn(text, section)

    def test_e0(self):
        """Only the time of the server: no loss, and delays where each order is in time."""
        environments = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((DATA / "e0/runs").glob("*.json"))]
        self.assertEqual({env["loss_pct"] for env in environments}, {0})
        self.assertLessEqual(max(env["delay_ms"] for env in environments), 200)


if __name__ == "__main__":
    unittest.main()
