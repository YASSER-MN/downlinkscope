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
import causes  # noqa: E402
import model  # noqa: E402
import plan  # noqa: E402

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

    # --- E11 to E16: artificial campaigns with the published tables ---

    TABLES = ("e11", "e12", "e13", "e14", "e15")

    def tables(self):
        for name in (*self.TABLES, "limits-2"):
            (self.folder / f"prediction-{name}.csv").write_bytes((DATA / f"prediction-{name}.csv").read_bytes())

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

    def bridge(self, limit):
        """limit: of RX2 in ms. The rates fall from 100 to 0 % in 20 ms around it."""
        delays = (0, 200, 300, 400, 600, 780, *range(792, 821, 4))
        rows = []
        for delay in delays:
            good = max(0, min(50, round(50 * (0.5 - (delay - limit) / 20))))
            rows.append(({"delay_ms": delay}, {"RX1": 50} if delay < 307 else {"RX2": good, "LOST": 50 - good}))
        return rows

    def test_bridge_on_the_gateway(self):
        self.points("e13", self.bridge(806.4))
        rx1, in_time = self.run_analysis("e13")
        self.assertEqual((in_time["window"], in_time["as_predicted"], in_time["equation_confirmed"]), ("in_time", "1", "1"))
        self.assertAlmostEqual(float(in_time["limit_ms"]), 806.4, delta=0.5)
        self.assertEqual(rx1["predicted_ms"], "307.2")

    def test_bridge_that_waits(self):
        """TCP waits 40 ms for an acknowledgement: the limit is 20 ms lower."""
        found = self.failures(self.points("e13", self.bridge(786.4)))
        self.assertTrue({("796", "RX2"), ("800", "RX2")} & {line[:2] for line in found})
        in_time = self.run_analysis("e13")[1]
        self.assertEqual((in_time["as_predicted"], in_time["equation_confirmed"]), ("0", "0"))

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

    def test_each_run_has_its_prediction(self):
        """The settings of the lists e11 to e16 are those of the published tables, not one more and not one less."""
        for name in ("e11", "e12", "e13", "e14", "e15", "e16"):
            planned = {analyse.setting(name, plan.complete(run)) for run in analyse.read_csv(ROOT / f"bench/campaigns/{name}.csv")}
            self.assertEqual(planned, set(analyse.predictions(name, DATA)), name)

    def test_limits(self):
        """The file has the same values as the calculation from data/e0. p2 is in predict.sh."""
        p2 = [line for line in (ROOT / "bench/predict.sh").read_text(encoding="utf-8").splitlines() if "P2_MS=" in line]
        lines = analyse.predicted_limits(DATA / "e0/runs", p2[0].split("=")[1])
        with (DATA / "prediction-limits.csv").open(encoding="ascii") as handle:
            self.assertEqual(lines, list(csv.DictReader(handle)))
        lines = analyse.predicted_limits(DATA / "e0/runs", p2[0].split("=")[1], bridge_on_gateway=True)
        with (DATA / "prediction-limits-2.csv").open(encoding="ascii") as handle:
            self.assertEqual(lines, list(csv.DictReader(handle)))

    def test_e0(self):
        """Only the time of the server: no loss, and delays where each order is in time."""
        environments = [json.loads(path.read_text(encoding="utf-8")) for path in sorted((DATA / "e0/runs").glob("*.json"))]
        self.assertEqual({env["loss_pct"] for env in environments}, {0})
        self.assertLessEqual(max(env["delay_ms"] for env in environments), 200)


if __name__ == "__main__":
    unittest.main()
