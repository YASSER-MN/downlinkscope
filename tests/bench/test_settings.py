#!/usr/bin/env python3
"""test_settings.py - tests of the settings of the server and of the lists of runs, without the bench.

Only the standard library is necessary.
Usage: test_settings.py (from the root of the repository)
"""

import contextlib
import csv
import io
import json
import os
import pathlib
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import analyse  # noqa: E402
import campaign  # noqa: E402
import plan  # noqa: E402
import secondary  # noqa: E402
import settings  # noqa: E402
import steps  # noqa: E402
import tcp_link  # noqa: E402
import validate  # noqa: E402

PROGRAM = ROOT / os.environ.get("DLS_PROGRAM", "build/downlinkscope")
VENV = ROOT / "bench/.venv/bin/python"
DEFAULTS = settings.DEFAULTS
RUN = {"rx1_delay_s": "1", "region_delay_s": "1", "dedup_ms": "200", "rx2_sf": "12", "rx_window": "0",
       "fcnt_check": "", "priority": ""}  # fmt: skip
# The columns that came with several gateways. They are empty in a run without them.
NEW = ("second_delay_ms", "signal", "priority", "delay_down_ms", "jitter_ms", "bridge", "half_duplex", "stat", "repeat",
       "repeat_after_s", "fcnt_check", "server")  # fmt: skip


class Commands(unittest.TestCase):
    def files(self, **changes):
        """The variables of the only command."""
        ((variables, command),) = settings.commands(DEFAULTS | changes, DEFAULTS)
        self.assertEqual(command, ["bench/bench.sh", "up"])
        return variables

    def test_no_change(self):
        self.assertEqual(settings.commands(DEFAULTS, DEFAULTS), [])
        needed = DEFAULTS | {"rx_window": "2"}
        self.assertEqual(settings.commands(needed, needed), [])

    def test_each_value_of_the_files(self):
        """Compose gets all the variables each time: a missing one would put its default value back."""
        normal = {"DLS_REGION_RX1_DELAY": "1", "DLS_DEDUP_DELAY": "200ms", "DLS_RX_WINDOW": "0"}
        self.assertEqual(self.files(region_delay_s="5"), normal | {"DLS_REGION_RX1_DELAY": "5"})
        self.assertEqual(self.files(dedup_ms="50"), normal | {"DLS_DEDUP_DELAY": "50ms"})
        for window in "12":
            self.assertEqual(self.files(rx_window=window), normal | {"DLS_RX_WINDOW": window})

    def test_each_value_of_the_devices(self):
        """All the devices: ChirpStack copies the profile into the session only at the activation."""
        for changes, delay, rate in (({"rx1_delay_s": "5"}, "5", "0"), ({"rx2_sf": "9"}, "1", "3")):
            ((variables, command),) = settings.commands(DEFAULTS | changes, DEFAULTS)
            self.assertEqual(variables, {})
            self.assertEqual(command[1:], ["bench/provision.py", "--update", "--devices", "50", "--rx1-delay", delay,
                                           "--rx2-dr", rate])  # fmt: skip

    def test_check_of_the_counter(self):
        """An update of the devices in both directions, always with an activation: it sets the counters to 0."""
        normal = ["bench/provision.py", "--update", "--devices", "50", "--rx1-delay", "1", "--rx2-dr", "0"]
        checked = DEFAULTS | {"fcnt_check": "1"}
        for needed, last, expected in ((checked, DEFAULTS, [*normal, "--fcnt-check"]), (DEFAULTS, checked, normal)):
            ((variables, command),) = settings.commands(needed, last)
            self.assertEqual((variables, command[1:]), ({}, expected))

    def test_priority(self):
        """One command for each gateway, without a change of the devices. No value: the run has one gateway, and the
        priority has no effect, so nothing changes, also if the last settings are not known."""
        needed = DEFAULTS | {"priority": "100,1"}
        steps = settings.commands(needed, DEFAULTS)
        self.assertEqual([command[1:] for _, command in steps], [
            ["bench/provision.py", "--devices", "0", "--gateway-eui", "d15c000000000001", "--priority", "100"],
            ["bench/provision.py", "--devices", "0", "--gateway-eui", "d15c000000000002", "--priority", "1"],
        ])  # fmt: skip
        self.assertEqual(settings.commands(DEFAULTS, needed), [])
        self.assertEqual(settings.commands(needed, needed), [])
        self.assertEqual(settings.commands(needed, None)[2:], steps)

    def test_not_known(self):
        """Everything, and the server first: provision.py needs it."""
        for last in (None, {}):
            steps = settings.commands(DEFAULTS, last)
            self.assertEqual([command[0] for _, command in steps], ["bench/bench.sh", "bench/.venv/bin/python"])

    def test_files_of_the_server(self):
        """Each variable has the old value as its default, and one file of ChirpStack uses it."""
        folder = ROOT / "bench/chirpstack"
        compose = (folder / "docker-compose.yml").read_text(encoding="utf-8")
        files = [(folder / f"configuration/chirpstack/{name}.toml").read_text(encoding="utf-8")
                 for name in ("region_eu868", "chirpstack")]  # fmt: skip
        for name, (variable, form) in settings.IN_FILES.items():
            self.assertIn(f"- {variable}=${{{variable}:-{form.format(DEFAULTS[name])}}}\n", compose)
        self.assertRegex(files[0], r"\n +rx_window=\$DLS_RX_WINDOW\n")
        self.assertRegex(files[0], r"\n +rx1_delay=\$DLS_REGION_RX1_DELAY\n")
        self.assertRegex(files[1], r'\n +deduplication_delay="\$DLS_DEDUP_DELAY"\n')


class Server(unittest.TestCase):
    WARM = "bench/run.sh"

    def setUp(self):
        self.path = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "results/server.json"
        self.done = []
        self.fail = None
        self.server = self.new()

    def new(self):
        return settings.Server(self.path, self.execute)

    def execute(self, step):
        self.done.append(step[1][0] if step[1][0] != "bench/.venv/bin/python" else "provision")
        if self.done[-1] == self.fail:
            raise subprocess.CalledProcessError(1, step[1])

    def take(self):
        done, self.done = self.done, []
        return done

    def test_uplinks_that_do_not_count(self):
        """After each change, and one time at the start of a campaign: the server can be new, so the note is not used."""
        everything = ["bench/bench.sh", "provision", self.WARM]
        self.server.apply(DEFAULTS)
        self.take()
        self.server.prepare(RUN)
        self.assertEqual(self.take(), everything)
        self.server.prepare(RUN)
        self.assertEqual(self.take(), [])
        self.server.prepare(RUN | {"rx_window": "2"})
        self.assertEqual(self.take(), ["bench/bench.sh", self.WARM])
        self.server.prepare(RUN | {"rx_window": "2", "rx1_delay_s": "5"})
        self.assertEqual(self.take(), ["provision", self.WARM])
        self.server = self.new()
        self.server.prepare(RUN | {"rx_window": "2", "rx1_delay_s": "5"})
        self.assertEqual(self.take(), everything)

    def test_counters(self):
        """With the check, each attempt needs counters that the server did not see. An activation starts again at 0."""
        checked = RUN | {"fcnt_check": "1", "uplinks": "20", "devices": "8"}
        steps = []
        self.server = settings.Server(self.path, lambda step: steps.append(step[1]))
        self.assertEqual([self.server.prepare(checked) for _ in range(3)], [100, 200, 300])
        warm_ups = [command for command in steps if command[0] == self.WARM]
        self.assertEqual(warm_ups, [["bench/run.sh", "warm-up", "1", "0"]])
        self.assertEqual(self.server.prepare(checked | {"dedup_ms": "50"}), 500)  # no activation: the warm-up is the 4th one
        self.assertEqual(steps[-1], ["bench/run.sh", "warm-up", "1", "400"])
        self.assertEqual(self.server.prepare(checked | {"rx2_sf": "9"}), 100)
        self.server.restore()
        self.assertNotIn("--fcnt-check", steps[-1])
        self.assertIn("--update", steps[-1])
        self.assertEqual(self.server.last(), DEFAULTS)

    def test_counters_without_the_check(self):
        self.assertEqual([self.server.prepare(RUN) for _ in range(3)], [0, 0, 0])

    def test_too_many_uplinks_for_the_counters(self):
        with self.assertRaisesRegex(ValueError, "counters"):
            self.server.prepare(RUN | {"fcnt_check": "1", "uplinks": "801", "devices": "8"})

    def test_weights_of_two_gateways(self):
        """A run with two gateways and no priority needs equal weights, also after a run with other ones. The program that
        sets the priority also creates the second gateway."""
        steps = []
        self.server = settings.Server(self.path, lambda step: steps.append(step[1]))
        weights = []
        for changes in ({}, {"second_delay_ms": "350"}, {"second_delay_ms": "350", "priority": "100,1"}, {}, {"second_delay_ms": "400"},
                        {"second_delay_ms": "350"}):  # fmt: skip
            steps.clear()
            self.server.prepare(RUN | changes)
            weights.append([command[-1] for command in steps if "--priority" in command])
        self.assertEqual(weights, [[], ["1", "1"], ["100", "1"], [], ["1", "1"], []])

    def test_bridge_of_the_container_forgets_the_gateway(self):
        """This bridge keeps a gateway for 60 s without PULL_DATA, and it looks each 60 s: 120 s at the most. During this
        time it also gets the orders. So the campaign waits before the first run with the bridge on the gateway."""
        near, far = RUN | {"bridge": "gateway"}, RUN | {"bridge": ""}
        steps = []
        self.server = settings.Server(self.path, lambda step: steps.append(step[1]))
        waits = []
        for run in (near, near, far, far, near, near | {"rx1_delay_s": "5"}, near | {"rx1_delay_s": "5"}):
            steps.clear()
            self.server.prepare(run)
            waits.append([command for command in steps[-1:] if command[0] == "sleep"])
        wait = [["sleep", "125"]]
        self.assertEqual(waits, [wait, [], [], [], wait, wait, []])

    def test_defaults_at_the_end(self):
        self.server.prepare(RUN | {"rx_window": "2"})
        self.take()
        self.server.restore()
        self.assertEqual(self.take(), ["bench/bench.sh"])
        self.server.restore()
        self.assertEqual(self.take(), [])
        self.assertEqual(self.server.last(), DEFAULTS)

    def test_command_that_fails(self):
        """The settings are then not known, and the next attempt applies all of them."""
        self.server.apply(DEFAULTS)
        self.take()
        self.fail = "provision"
        with self.assertRaises(subprocess.CalledProcessError):
            self.server.prepare(RUN | {"rx1_delay_s": "5"})
        self.assertIsNone(self.server.last())
        self.take()
        self.fail = None
        self.server.prepare(RUN)
        self.assertEqual(self.take(), ["bench/bench.sh", "provision", self.WARM])

    def test_wrong_file(self):
        self.path.parent.mkdir()
        for text in ("", "[]", "{}", '{"rx_window": "0"}'):
            self.path.write_text(text, encoding="ascii")
            self.assertIsNone(self.server.last())


class Seen(unittest.TestCase):
    """The settings in a real run: 380 ms, R = 1 s, each order for RX1 refused, RX2 at SF12."""

    BOTH = ((1, 7), (2, 12))

    @classmethod
    def setUpClass(cls):
        command = [PROGRAM, "-v", "-r", ROOT / "tests/golden/smoke-d380.pcap"]
        cls.text = subprocess.run(command, check=True, capture_output=True, text=True).stdout

    def wrong(self, text=None, server=(BOTH,), p="341.000", **changes):
        """The first words of each reason."""
        found = settings.wrong_settings(RUN | changes, validate.read_verbose(text or self.text), list(server), p)
        return [re.match(r"setting: ([a-zA-Z0-9 ]+)", reason)[1] for reason in found]

    def without(self, *parts):
        return "\n".join(line for line in self.text.splitlines() if not all(part in line for part in parts))

    def test_good(self):
        self.assertEqual(self.wrong(), [])
        self.assertEqual(settings.seen(validate.read_verbose(self.text), [self.BOTH] * 10),
                         {"seen_capture": "10 x 1 s SF7; 10 x 2 s SF12", "seen_mqtt": "10 x 1 s SF7 + 2 s SF12"})  # fmt: skip

    def test_wrong_delay_of_the_device(self):
        both = ((5, 7), (6, 12))
        self.assertEqual(self.wrong(rx1_delay_s="5", region_delay_s="5"), ["orders of the capture", "orders of the server"])
        self.assertEqual(self.wrong(server=[both]), ["orders of the server"])

    def test_wrong_data_rate(self):
        """At a small delay, no order goes to RX2: only the orders of the server show the data rate."""
        self.assertEqual(self.wrong(rx2_sf="9"), ["orders of the capture", "orders of the server"])
        self.assertEqual(self.wrong(self.without("PULL_RESP", "SF12"), rx2_sf="9"), ["orders of the server"])
        self.assertEqual(self.wrong(self.text.replace("SF12BW125", "SF9BW125")), ["orders of the capture"])

    def test_wrong_window(self):
        rx1, rx2 = self.without("PULL_RESP", "SF12"), self.without("PULL_RESP", "SF7")
        self.assertEqual(self.wrong(rx1, [((1, 7),)], rx_window="1"), [])
        self.assertEqual(self.wrong(rx2, [((2, 12),)], rx_window="2"), [])
        self.assertEqual(self.wrong(rx1, rx_window="1"), ["orders of the server"])
        self.assertEqual(self.wrong(rx2, rx_window="1"), ["orders of the capture", "orders of the server"])
        self.assertEqual(self.wrong(rx1, rx_window="2"), ["orders of the capture", "orders of the server"])
        self.assertEqual(self.wrong(rx2, [((2, 12),)]), ["orders for RX2 alone", "orders of the server"])

    def test_order_for_rx2_alone(self):
        """With both windows, the bridge sends an order for RX2 only after a refused order for RX1."""
        lines = self.text.splitlines()
        first = next(number for number, line in enumerate(lines) if "PULL_RESP" in line and "SF7" in line)
        self.assertEqual(self.wrong("\n".join(lines[:first] + lines[first + 1 :])), ["orders for RX2 alone"])

    def test_one_wrong_order(self):
        """The setting changed during the run."""
        self.assertEqual(self.wrong(server=[self.BOTH] * 9 + [((1, 7),)]), ["orders of the server"])

    def test_no_order(self):
        self.assertEqual(self.wrong(self.without("PULL_RESP"), [], ""),
                         ["orders of the capture", "orders of the server", "median of p"])  # fmt: skip

    def test_time_of_the_server(self):
        """p shows the waiting times: 300 to 400 ms, 4 s more (E9), 150 ms less (E10)."""
        for changes, low, high in (({}, 300, 400), ({"dedup_ms": "50"}, 150, 250)):
            for p, is_good in ((low - 1, False), (low, True), (high, True), (high + 1, False)):
                self.assertEqual(self.wrong(p=str(p), **changes), [] if is_good else ["median of p"], (changes, p))
        self.assertEqual(settings.p_range_ms(RUN | {"rx1_delay_s": "5"}), (4300, 4400))
        self.assertEqual(settings.p_range_ms(RUN | {"rx1_delay_s": "5", "region_delay_s": "5"}), (300, 400))

    def test_time_with_repairs_of_tcp(self):
        """A good run of E22: more than half of its orders waited for a repair of TCP, so its median of p was 512 ms."""
        result = {"p_5_ms": "313.100", "p_50_ms": "512.563"}
        cases = (({"bridge": "gateway", "loss_pct": "10"}, []), ({"bridge": "gateway", "loss_pct": "0"}, ["median of p"]),
                 ({"bridge": "", "loss_pct": "10"}, ["median of p"]))  # fmt: skip
        for changes, expected in cases:
            self.assertEqual(self.wrong(p=campaign.server_time(RUN | changes, result)), expected, changes)

    def test_time_with_random_delays(self):
        """p then contains the difference of two delays from their mean. A good run with p = 315 ms is not refused because
        the median of its few values is a little below 300 ms, but a wrong deduplication delay (150 ms less) is."""
        for uplinks, low, high in ((50, 269, 431), (10, 232, 468)):
            run = RUN | {"jitter_ms": "40", "uplinks": str(uplinks)}
            self.assertEqual(settings.p_range_ms(run), (low, high))
        generator = random.Random(1)
        medians = [
            statistics.median(315 + generator.gauss(0, 40) + generator.gauss(0, 40) for _ in range(50)) for _ in range(2000)
        ]
        self.assertGreater(sum(value < 300 for value in medians), 80)  # the older limit refused 7 % of the good runs
        self.assertEqual([value for value in medians if not 269 <= value <= 431], [])
        self.assertGreater(269, 341 - 150)

    def test_orders_of_the_server(self):
        """The bytes that ChirpStack wrote for the three uplinks of data/token."""
        text = (ROOT / "data/token/events.txt").read_text(encoding="ascii")
        self.assertEqual(validate.read_commands(text), [self.BOTH] * 3)


def prediction_set(name):
    """e5, e7 and e9 to e15 are measured on the second computer, with the third set (section 20 of the specification)."""
    return analyse.AGAIN.get(name, "p-311" if name in analyse.FASTER_EXPERIMENTS else "")


def prediction_file(name):
    return ROOT / "data" / prediction_set(name) / f"prediction-{name}.csv"


def published(name, column="delay_ms"):
    return [float(row[column]) for row in validate.read_csv(prediction_file(name))]


class Lists(unittest.TestCase):
    COUNTS = {"e1": 230, "e2": 40, "e3": 30, "e4": 170, "e5": 115, "e7": 125, "e8": 30, "e9": 100, "e10": 115, "e20": 80, "e21": 80,
              "e22": 45}  # fmt: skip

    def runs(self, name):
        return plan.plan(plan.CAMPAIGNS[name])

    def values(self, name, *columns):
        return {tuple(run[column] for column in columns) for run in self.runs(name)}

    def test_numbers(self):
        self.assertEqual({name: len(self.runs(name)) for name in self.COUNTS}, self.COUNTS)

    def test_published_delays(self):
        """e1 is a part of its prediction, which has steps of 1 ms near the second limit."""
        for name in ("e4", "e5", "e7", "e9", "e10", "e20", "e21"):
            self.assertEqual(sorted(delay for (delay,) in self.values(name, "delay_ms")), published(name), name)
        self.assertLessEqual({delay for (delay,) in self.values("e1", "delay_ms")}, set(published("e1")))

    def test_published_load(self):
        """Each line of the prediction is in e3 or in e8, one time."""
        columns = ("rx_window", "rx2_sf", "devices", "delay_ms")
        rows = validate.read_csv(ROOT / "data/prediction-load.csv")
        predicted = [tuple(int(row[column]) for column in columns) for row in rows]
        self.assertEqual(sorted([*self.values("e3", *columns), *self.values("e8", *columns)]), sorted(predicted))
        self.assertEqual({setting[:2] for setting in self.values("e3", *columns)}, {(0, 12)})

    def test_published_losses(self):
        """e22: the settings of its prediction, and the bridge on the gateway in each run."""
        rows = validate.read_csv(ROOT / "data/prediction-e22.csv")
        self.assertEqual(self.values("e22", "delay_ms", "loss_pct"), {(int(row["delay_ms"]), int(row["loss_pct"])) for row in rows})
        for name in ("e22", "pilot7"):
            self.assertEqual(self.values(name, "bridge"), {("gateway",)})
        self.assertLessEqual(self.values("pilot7", "delay_ms", "loss_pct"), self.values("e22", "delay_ms", "loss_pct"))

    def test_settings(self):
        """The settings of the server and of the gateway, one form for each campaign, but e8 has two."""
        columns = ("rx1_delay_s", "region_delay_s", "dedup_ms", "rx2_sf", "rx_window", "lead_time_ms")
        normal = (1, 1, 200, 12, 0, 42.5)
        expected = {name: {normal} for name in ("e0", "e1", "e2", "e3", "e20", "e21", "e22", "pilot")} | {
            "e4": {(5, 5, 200, 12, 0, 42.5)}, "e5": {(1, 1, 200, 12, 0, 32.5)}, "e7": {(1, 1, 200, 12, 2, 42.5)},
            "e8": {(1, 1, 200, 12, 1, 42.5), (1, 1, 200, 9, 0, 42.5)}, "e9": {(5, 1, 200, 12, 0, 42.5)},
            "e10": {(1, 1, 50, 12, 0, 42.5)},
        }  # fmt: skip
        self.assertEqual({name: self.values(name, *columns) for name in expected}, expected)

    def test_traffic(self):
        for name in ("e1", "e2", "e4", "e5", "e7", "e9", "e10", "e20", "e21", "e22"):
            self.assertEqual(self.values(name, "devices", "uplinks", "gap_s", "duration_s"), {(8, 50, 2.2, "")}, name)
        self.assertEqual(self.values("e3", "devices", "uplinks", "duration_s"), {(1, 15, 300), (10, 150, 300), (50, 750, 300)})
        self.assertEqual(self.values("e2", "delay_ms", "loss_pct"), {(d, q) for d in (100, 380) for q in (0, 1, 5, 10)})

    def test_old_names(self):
        """A new column changes the name only if its value is not the default one."""
        self.assertIn("d292-l0-R1-n8-01", {run["run"] for run in self.runs("e1")})
        self.assertIn("d2300-l0-R5-n8-r5-01", {run["run"] for run in self.runs("e4")})
        for name in plan.CAMPAIGNS:
            for run in self.runs(name):
                self.assertRegex(run["run"], r"^d\d[0-9a-zA-Z-]*-\d\d$")

    def test_complete(self):
        old = {"run": "a", "rx1_delay_s": "1"}
        extra = {"region_delay_s": "1", "dedup_ms": "200", "rx2_sf": "12", "rx_window": "0", "lead_time_ms": "42.5",
                 "duration_s": "", **dict.fromkeys(NEW, "")}  # fmt: skip
        self.assertEqual(plan.complete(old), old | extra)
        self.assertEqual(plan.complete(old | {"rx_window": "2"}), old | extra | {"rx_window": "2"})


class Times(unittest.TestCase):
    """The end of a run: after the last uplink, the gateway waits until each order arrived."""

    LONGEST_P_MS = 800  # e0, e1 and data/validation: 760 ms

    def drain(self, rx1_delay, delay, *others):
        command = ["bash", ROOT / "bench/run.sh", "drain", *map(str, (rx1_delay, delay, *others))]
        return float(subprocess.run(command, check=True, capture_output=True, text=True).stdout)

    def test_each_list(self):
        """The order for RX2 arrives 4 d + p after its uplink. e4 at 2400 ms: 9.94 s."""
        cases = set()
        for content in plan.CAMPAIGNS.values():
            cases |= {(run["rx1_delay_s"], run["region_delay_s"], run["delay_ms"]) for run in plan.plan(content)}
        largest = {}  # the largest delay decides
        for rx1_delay, region_delay, delay in cases:
            largest[rx1_delay, region_delay] = max(delay, largest.get((rx1_delay, region_delay), 0))
        self.assertEqual(largest[5, 5], 2400)
        for (rx1_delay, region_delay), delay in largest.items():
            last_order = 4 * delay / 1000 + self.LONGEST_P_MS / 1000 + max(0, rx1_delay - region_delay)
            for time in (last_order, rx1_delay + 1):
                self.assertGreaterEqual(self.drain(rx1_delay, delay), time + 0.5, (rx1_delay, delay))


    def test_other_links(self):
        """The order for RX2 crosses the link four times: the slowest gateway, or the sum of the two directions. With random
        delays, the sum of four of them has a standard deviation of 2 J, and the reserve is four times this value."""
        self.assertEqual(self.drain(1, 100), self.drain(1, 100, "", "", ""))
        for others, slowest in ((("", 500, ""), 4 * 500), (("", 50, ""), 4 * 100), ((510, "", ""), 2 * 610), ((0, "", ""), 2 * 100)):
            self.assertAlmostEqual(self.drain(1, 100, *others), 1 + 1 + slowest / 1000 + 1, 6, others)
        self.assertAlmostEqual(self.drain(1, 400, "", "", 40) - self.drain(1, 400), 8 * 0.040, 6)

    def pause(self, delay, loss):
        command = ["bash", ROOT / "bench/run.sh", "pause", str(delay), str(loss)]
        return float(subprocess.run(command, check=True, capture_output=True, text=True).stdout)

    def test_pause(self):
        """Without losses, the runs of e13 stay the same. With losses, it is the time that the prediction of e22 has."""
        self.assertEqual([self.pause(delay, 0) for delay in (0, 100, 600)], [1, 1.6, 4.6])
        for delay, loss in self.lossy_settings():
            self.assertAlmostEqual(self.pause(delay, loss), tcp_link.pause_s(delay / 1000), 6, (delay, loss))

    def lossy_settings(self):
        return {(run["delay_ms"], run["loss_pct"]) for run in plan.plan(plan.CAMPAIGNS["e22"])}

    def test_language_with_a_decimal_comma(self):
        """In French, awk writes 3,4 and reads 2.2 as 2. Then a capture is too short and the pauses are wrong."""
        folder = self.enterContext(tempfile.TemporaryDirectory())
        french = os.environ | {"LC_ALL": "fr_FR.utf8"}
        if "fr_FR.utf8" not in subprocess.run(["locale", "-a"], check=True, capture_output=True, text=True).stdout.split():
            if shutil.which("localedef"):  # it makes the language, if its description is installed
                subprocess.run(["localedef", "-i", "fr_FR", "-f", "UTF-8", f"{folder}/fr_FR.utf8"], check=False, capture_output=True)
            french["LOCPATH"] = folder
        if subprocess.run(["awk", "BEGIN { print 1.5 }"], check=True, capture_output=True, text=True, env=french).stdout != "1,5\n":
            self.skipTest("this computer has no French, or its awk always writes a point")
        texts = [subprocess.run(["bash", ROOT / "bench/run.sh", "drain", "1", "100"], check=True, capture_output=True, text=True, env=env).stdout
                 for env in (os.environ | {"LC_ALL": "C"}, french)]  # fmt: skip
        self.assertEqual(texts, ["3.4\n", "3.4\n"])


class Columns(unittest.TestCase):
    def test_p_from_the_other_window(self):
        """With only RX2, p comes from the order for RX2, and the column p_window says it."""
        row = {"rx1_arrival_ms": "", "rx1_margin_ms": "", "rx2_arrival_ms": "1341.000", "rx2_margin_ms": "616.500"}
        env = {"round_trip_ms": {"min": 1000, "avg": 1000, "max": 1000}, "date": "x", "load_average": "", "commit": "",
               "modified": False}  # fmt: skip
        line = dict.fromkeys((*campaign.CLASSES, *campaign.RADIO, *campaign.LEADS), 0)
        for window, expected in (("2", ("341.000", "2")), ("0", ("", "1"))):
            run = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | {"rx_window": window}
            result = campaign.result_line(run, env, line, [row], 1, {"seen_capture": "", "seen_mqtt": ""})
            self.assertEqual((result["p_50_ms"], str(result["p_window"])), expected)
            self.assertEqual(list(result), campaign.FIELDS)


@unittest.skipUnless(VENV.exists(), "no Python environment of the bench")
class Provision(unittest.TestCase):
    def test_update(self):
        """The profile gets the two values, and the request has the number of the existing profile."""
        with tempfile.TemporaryDirectory() as folder:
            command = [VENV, "-B", ROOT / "bench/provision.py", "--dry-run", "--update", "--rx1-delay", "5", "--rx2-dr", "3",
                       "--devices", "2", "--devices-file", pathlib.Path(folder) / "devices.csv"]  # fmt: skip
            text = subprocess.run(command, check=True, capture_output=True, text=True).stdout
        part = text.split("--- UpdateDeviceProfileRequest\n")[1].split("\n---")[0]
        for expected in ('id: "<profile-id>"', "abp_rx1_delay: 5", "abp_rx2_dr: 3", 'name: "dls-abp-class-a"'):
            self.assertIn(expected, part)
        self.assertNotIn("CreateDeviceProfileRequest", text)

    # A channel that has no server: it writes each request, and knows some objects.
    CHANNEL = """
import json, sys
sys.path.insert(0, "bench")
import grpc, provision
from chirpstack_api import api
from google.protobuf.json_format import MessageToDict

known = json.loads(sys.argv.pop(1))

class NotFound(grpc.RpcError):
    def code(self):
        return grpc.StatusCode.NOT_FOUND

class Channel:
    def __enter__(self):
        return self
    def __exit__(self, *_):
        return None
    def unary_unary(self, path, request_serializer, response_deserializer, **_):
        name = path.removeprefix("/api.")
        def call(request, metadata):
            fields = MessageToDict(request, preserving_proto_field_name=True)
            print("request", json.dumps([name, fields]))
            if name == "GatewayService/Get":
                if request.gateway_id not in known:
                    raise NotFound
                return api.GetGatewayResponse(gateway=api.Gateway(gateway_id=request.gateway_id, name="old name",
                                                                  stats_interval=30, downlink_priority=known[request.gateway_id]))
            response = response_deserializer(b"")
            if name.endswith("/List"):
                names = {"ApplicationService": "downlinkscope", "DeviceProfileService": "dls-abp-class-a"}
                response.result.add(id="1", name=names.get(name.split("/")[0], "ChirpStack"))
            return response
        return call

provision.grpc.insecure_channel = lambda server: Channel()
sys.exit(provision.main())
"""

    def requests(self, known, *options):
        """The requests that change something: (method, content)."""
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            (folder / "key").write_text("x", encoding="ascii")
            command = [VENV, "-B", "-c", self.CHANNEL, json.dumps(known), *options, "--api-key-file", folder / "key",
                       "--devices-file", folder / "devices.csv"]  # fmt: skip
            text = subprocess.run(command, check=True, capture_output=True, text=True, cwd=ROOT).stdout
            self.has_table = (folder / "devices.csv").exists()
        lines = [json.loads(line.removeprefix("request ")) for line in text.splitlines() if line.startswith("request ")]
        return [(name, content) for name, content in lines if name.split("/")[1] not in ("Get", "List")]

    FIRST, SECOND = "d15c000000000001", "d15c000000000002"

    def test_check_of_the_counter(self):
        """The update of each device comes before its activation, which copies the value into the session."""
        for options, skip in ((("--fcnt-check",), None), ((), True)):
            found = self.requests({self.FIRST: 0}, "--update", "--devices", "2", *options)
            self.assertEqual([name for name, _ in found],
                             ["DeviceProfileService/Update", *["DeviceService/Update", "DeviceService/Activate"] * 2])  # fmt: skip
            for _, content in found[1::2]:
                self.assertEqual(content["device"].get("skip_fcnt_check"), skip)
            self.assertEqual(found[1][1]["device"]["dev_eui"], found[2][1]["device_activation"]["dev_eui"])

    def test_without_update(self):
        """As before: the devices that exist get only their activation."""
        found = self.requests({self.FIRST: 0}, "--devices", "2")
        self.assertEqual([name for name, _ in found], ["DeviceService/Activate"] * 2)

    def test_priority(self):
        """A gateway that exists keeps its other values. Without devices, the table and the counters do not change."""
        found = self.requests({self.FIRST: 0}, "--devices", "0", "--priority", "100")
        ((name, content),) = found
        self.assertEqual(name, "GatewayService/Update")
        self.assertEqual(content["gateway"], {"gateway_id": self.FIRST, "name": "old name", "stats_interval": 30, "downlink_priority": 100})
        self.assertFalse(self.has_table)
        self.assertEqual(self.requests({self.FIRST: 100}, "--devices", "0", "--priority", "100"), [])

    def test_second_gateway(self):
        ((name, content),) = self.requests({self.FIRST: 0}, "--devices", "0", "--gateway-eui", self.SECOND, "--priority", "1")
        self.assertEqual((name, content["gateway"]["gateway_id"]), ("GatewayService/Create", self.SECOND))
        self.assertEqual((content["gateway"]["downlink_priority"], content["gateway"]["stats_interval"]), (1, 30))
        self.assertNotEqual(content["gateway"]["name"], "dls-gateway")


class Environment(unittest.TestCase):
    def test_settings_of_a_run(self):
        """run.sh gets the settings as one JSON text, for the file of the environment."""
        run = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | {"rx_window": "2"}
        content = json.loads(campaign.settings_text(run))
        self.assertEqual((content["rx_window"], content["devices"], content["duration_s"]), (2, 1, None))
        # The same text as before the columns of several gateways, also in the order of its names.
        self.assertEqual(list(content), ["devices", "rx1_delay_s", "region_delay_s", "dedup_ms", "rx2_sf", "rx_window",
                                         "lead_time_ms", "duration_s", "seed"])  # fmt: skip

    def test_optional_settings(self):
        new = {"second_delay_ms": "350", "signal": "-1,8", "priority": "100,1", "delay_down_ms": "0", "jitter_ms": "40",
               "bridge": "gateway", "half_duplex": "1", "stat": "1", "repeat": "1", "repeat_after_s": "3.5", "fcnt_check": "1",
               "server": "tts"}  # fmt: skip
        self.assertEqual(sorted(new), sorted(NEW))
        run = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | new | {"first_f_cnt": 300}
        content = json.loads(campaign.settings_text(run))
        self.assertEqual({name: content[name] for name in (*NEW, "first_f_cnt")}, {
            "second_delay_ms": 350, "signal": "-1,8", "priority": "100,1", "delay_down_ms": 0, "jitter_ms": 40,
            "bridge": "gateway", "half_duplex": 1, "stat": 1, "repeat": 1, "repeat_after_s": 3.5, "fcnt_check": 1,
            "first_f_cnt": 300, "server": "tts",
        })  # fmt: skip

    def options(self, **settings_of_run):
        """What run.sh gives to the network, to the network after the measurement of the round trip, and to the gateway."""
        run = plan.complete(dict.fromkeys(plan.FIELDS[:8], "1")) | settings_of_run
        command = ["bash", ROOT / "bench/run.sh", "options", campaign.settings_text(run)]
        lines = subprocess.run(command, check=True, capture_output=True, text=True).stdout.splitlines()
        return [line.split()[1:] for line in lines]

    def test_options(self):
        self.assertEqual(self.options(), [[], [], []])
        self.assertEqual(self.options(second_delay_ms="350", signal="-1,8", priority="100,1"),
                         [["--second-delay", "350"], [], ["--second-gateway", "d15c000000000002", "--signal=-1,8"]])  # fmt: skip
        self.assertEqual(self.options(delay_down_ms="0"), [["--delay-down", "0"], [], []])
        self.assertEqual(self.options(jitter_ms="40"), [[], ["--jitter", "40"], []])
        self.assertEqual(self.options(half_duplex="1", stat="1", duration_s="300"), [[], [], ["--half-duplex", "--stat"]])
        self.assertEqual(self.options(repeat="1", repeat_after_s="3.5", fcnt_check="1", first_f_cnt=300),
                         [[], [], ["--repeat", "1", "--repeat-after", "3.5", "--first-fcnt", "300"]])  # fmt: skip

    def test_bridge_on_the_gateway(self):
        """The gateway then sends to its own address. Another place, or a second gateway, is an error."""
        self.assertEqual(self.options(bridge="gateway"), [[], [], ["--server", "10.10.1.2"]])
        for changes in ({"bridge": "moon"}, {"bridge": "gateway", "second_delay_ms": "100"}):
            with self.assertRaises(subprocess.CalledProcessError) as error:
                self.options(**changes)
            self.assertIn("bridge", error.exception.stderr)

    def test_names(self):
        self.assertEqual([plan.name_part(value) for value in (32.5, 5, "-1,8", "100,1")], ["32", "5", "m1x8", "100x1"])


class CompareSteps(unittest.TestCase):
    """Two runs of 6 uplinks. The capture and the log of the server have different clocks."""

    P_MS = (330.0, 341.5, 336.25, 352.0, 345.0, 338.5)
    REST_MS = (205.0, 209.0, 207.0, 212.0, 210.0, 206.0)  # p minus the four steps
    GAPS_S = (0.0, 2.201, 4.402, 6.604, 8.804, 11.006)

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "runs").mkdir()
        runs, lines = ["run,date,round_trip_avg_ms"], []
        for name, minute in (("a", 0), ("b", 2)):
            runs.append(f"{name},2026-12-24T21:{minute:02}:00Z,200.500")
            rows = ["time_s,rx1_arrival_ms"]
            for gap, p, rest in zip(self.GAPS_S, self.P_MS, self.REST_MS, strict=True):
                rows.append(f"{gap + 0.5:.6f},{p + 200.5:.3f}")
                lines.append(f"2026-12-24T21:{minute:02}:{gap + 14.3:09.6f}Z,8.000,100.000,{p - rest - 108.1:.3f},0.100")
            (self.folder / f"runs/{name}.tool.csv").write_text("\n".join(rows) + "\n", encoding="ascii")
        self.write("runs.csv", runs)
        self.lines = ["time_utc,a_b_ms,b_c_ms,c_d_ms,d_e_ms", *lines]
        self.write("steps.csv", self.lines)

    def write(self, name, lines):
        (self.folder / name).write_text("\n".join(lines) + "\n", encoding="ascii")

    def test_each_uplink_with_its_line(self):
        pairs = steps.compare(self.folder)
        expected = [(round(p * 1000), round((p - rest) * 1000)) for p, rest in zip(self.P_MS, self.REST_MS, strict=True)]
        self.assertEqual(pairs, expected * 2)

    def test_output(self):
        command = [sys.executable, "-B", ROOT / "bench/steps.py", "--compare", self.folder]
        text = subprocess.run(command, check=True, capture_output=True, text=True).stdout
        self.assertIn("12 uplinks, correlation 0.98", text)
        self.assertIn("p minus the four steps in ms: 5 % 205.000, 50 % 207.000, 95 % 212.000", text)

    def test_missing_line(self):
        """The other uplinks keep their lines, and the number shows the missing one."""
        self.write("steps.csv", self.lines[:3] + self.lines[4:])
        self.assertEqual(len(steps.compare(self.folder)), 11)

    def test_wrong_folder(self):
        for name in ("steps.csv", "runs.csv"):
            self.setUp()
            (self.folder / name).unlink()
            command = [sys.executable, "-B", ROOT / "bench/steps.py", "--compare", self.folder]
            self.assertEqual(subprocess.run(command, capture_output=True, check=False).returncode, 2)


def synthetic_runs(name):
    """Runs with the rates of the published prediction: the figures need no measurement."""
    published_rows = {row["delay_ms"]: row for row in validate.read_csv(prediction_file(name))} \
        if name in ("e1", "e4", "e7", "e9", "e10", "e20", "e21") else {}  # fmt: skip
    load = validate.read_csv(ROOT / "data/prediction-load.csv")
    losses = {(int(row["delay_ms"]), int(row["loss_pct"])): row for row in validate.read_csv(ROOT / "data/prediction-e22.csv")}
    for run in plan.plan(plan.CAMPAIGNS[name]):
        uplinks = run["uplinks"]
        if published_rows:
            row = published_rows[str(run["delay_ms"])]
            rx1, rx2 = float(row["rx1_pct"]) / 100, float(row["rx2_pct"]) / 100
            sent = rx1 + rx2
        elif name == "e2":
            arrive = 1 - run["loss_pct"] / 100
            rx1, rx2 = (arrive**2, 0) if run["delay_ms"] == 100 else (0, arrive**4)
            sent = rx1 + rx2
        elif name == "e22":
            row = losses[run["delay_ms"], run["loss_pct"]]
            rx1, rx2 = float(row["rx1_pct"]) / 100, float(row["rx2_pct"]) / 100
            sent = rx1 + rx2
        else:
            columns = ("rx_window", "rx2_sf", "devices", "delay_ms")
            row = next(row for row in load if all(int(row[column]) == run[column] for column in columns))
            rx1, rx2, sent = float(row["accepted_pct"]) / 100, 0, float(row["transmitted_pct"]) / 100
        counts = {"RX1": round(uplinks * rx1), "RX2": round(uplinks * rx2), "NO_ORDER": 0}
        counts["LOST"] = uplinks - sum(counts.values())
        busy = counts["RX1"] + counts["RX2"] - round(uplinks * sent)
        p = analyse.SETS[prediction_set(name)] + analyse.DELAY_EXPERIMENTS.get(name, (0, 0, 0, 0))[3]
        yield dict.fromkeys(campaign.FIELDS, "") | run | counts | {"radio_busy": busy, "p_50_ms": f"{p:.3f}"}


@unittest.skipUnless(VENV.exists(), "no Python environment of the bench")
class Figures(unittest.TestCase):
    """From runs that have the predicted rates, with the real program of the analysis."""

    WITHOUT_DATA = ["causes", "gateways", "servers", "rhythm", "rule"]  # causes.csv of e1, the experiments e11 and e17, the raw files of e1, rule.csv
    NEEDS = {"delay": ("e1", "e7"), "limits": ("e1", "e7", "e4"), "loss": ("e2", "e22"), "load": ("e3", "e8"),
             "settings": ("e1", "e9", "e10", "e7", "e4")}  # fmt: skip

    def setUp(self):
        if subprocess.run([VENV, "-c", "import matplotlib"], capture_output=True, check=False).returncode != 0:
            self.skipTest("no matplotlib")
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (*(ROOT / "data").glob("prediction-*.csv"), *(ROOT / "data").glob("p-*/prediction-*.csv")):
            (self.folder / path.relative_to(ROOT / "data")).parent.mkdir(exist_ok=True)
            (self.folder / path.relative_to(ROOT / "data")).write_bytes(path.read_bytes())

    def add(self, *names):
        for name in names:
            (self.folder / name).mkdir()
            with (self.folder / name / "runs.csv").open("w", newline="", encoding="ascii") as handle:
                writer = csv.DictWriter(handle, campaign.FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(synthetic_runs(name))
            command = [sys.executable, "-B", ROOT / "bench/analyse.py", name, "--data", self.folder]
            subprocess.run(command, check=True, capture_output=True)

    def draw(self, output, *names):
        """names: also options."""
        command = [VENV, "-B", ROOT / "bench/figures.py", *names, "--data", self.folder, "--output", self.folder / output]
        return subprocess.run(command, check=False, capture_output=True, text=True)

    def test_each_figure(self):
        """Two times: equal data give equal files, so that 'git diff' shows a real change. The text of a PDF is not compressed, and
        its letters are those of matplotlib, so the file does not depend on the computer. A PNG only with its option."""
        self.add(*sorted({name for names in self.NEEDS.values() for name in names}))
        for output in ("one", "two"):
            result = self.draw(output)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual([line.split(":")[1].strip() for line in result.stderr.splitlines()], self.WITHOUT_DATA)
        for figure in self.NEEDS:
            for form, start in (("pdf", b"%PDF"), ("svg", b"<?xm")):
                content = (self.folder / f"one/{figure}.{form}").read_bytes()
                self.assertEqual(content[:4], start)
                self.assertEqual(content, (self.folder / f"two/{figure}.{form}").read_bytes(), (figure, form))
            fonts = set(re.findall(rb"/BaseFont /[A-Z]{6}\+([\w-]+)", (self.folder / f"one/{figure}.pdf").read_bytes()))
            self.assertTrue(fonts and all(font.startswith(b"DejaVuSans") for font in fonts), fonts)
            self.assertNotIn(b"/FlateDecode", (self.folder / f"one/{figure}.pdf").read_bytes())

    def test_two_servers(self):
        """The figure of the limits has E1 and E20 together. A later campaign changes it, and it can be drawn with and without E20."""
        self.add("e1", "e7", "e4")
        self.assertEqual(self.draw("one", "limits").returncode, 0)
        self.add("e20")
        self.assertEqual(self.draw("two", "limits").returncode, 0)
        self.assertNotEqual(*((self.folder / name / "limits.svg").read_bytes() for name in ("one", "two")))

    def test_default_setting(self):
        """The figure of the settings takes the limits of e21, which has the same computer as the others, then those of e20, then e1."""
        self.add("e21", "e20", "e9", "e10", "e7", "e4")
        pictures = []
        for name in ("e21", "e20"):
            self.assertEqual(self.draw(name, "settings").returncode, 0)
            pictures.append((self.folder / name / "settings.svg").read_bytes())
            shutil.rmtree(self.folder / name)
        self.assertNotEqual(*pictures)
        self.assertEqual(self.draw("two", "settings").returncode, 1)  # now it looks for e1

    def test_missing_campaigns(self):
        """Without a name, a figure without its data is only a message. With its name, it is an error."""
        self.add("e2", "e22")
        result = self.draw("all")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(sorted(path.name for path in (self.folder / "all").iterdir()), ["loss.pdf", "loss.svg"])
        self.assertEqual(self.draw("all", "loss", "--png").returncode, 0)
        self.assertEqual((self.folder / "all/loss.png").read_bytes()[:4], b"\x89PNG")
        self.assertEqual(len(result.stderr.splitlines()), 9)
        self.assertEqual(self.draw("one", "load").returncode, 1)
        self.assertEqual(self.draw("one", "other").returncode, 2)


class Causes(unittest.TestCase):
    """bench/causes.py: which answer the gateway gave to the orders, for each setting."""

    ANSWERS = ("NONE", "TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "OTHER", "NO_TX_ACK")

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "e2"
        (self.folder / "runs").mkdir(parents=True)

    def causes(self, folder):
        command = [sys.executable, "-B", ROOT / "bench/causes.py", folder]
        subprocess.run(command, check=True, capture_output=True)
        return validate.read_csv(folder / "causes.csv")

    def store(self, rows, delay="360", loss="10"):
        """One run with these lines of the tool."""
        with (self.folder / "runs/a.tool.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        text = f"run,delay_ms,loss_pct,uplinks\na,{delay},{loss},{len(rows)}\n"
        (self.folder / "runs.csv").write_text(text, encoding="ascii")

    def test_text_of_the_tool(self):
        """One run with losses: the numbers of the option -s, which come from the C program."""
        text = (ROOT / "data/validation/d360-l10.summary.txt").read_text(encoding="ascii")
        self.store(validate.read_csv(ROOT / "data/validation/d360-l10.tool.csv"))
        (line,) = self.causes(self.folder)
        for answer, name in (("NONE", "NONE"), ("TOO_LATE", "TOO_LATE"), ("TOO_EARLY", "TOO_EARLY"),
                             ("COLLISION_PACKET", "COLLISION_PACKET"), ("NO_TX_ACK", "no TX_ACK")):  # fmt: skip
            expected = int(re.search(rf"^  {name} +(\d+)$", text, re.MULTILINE)[1])
            self.assertEqual(int(line[f"rx1_{answer}"]) + int(line[f"rx2_{answer}"]), expected, answer)
        self.assertEqual(line["no_order"], re.search(r"NO_ORDER +(\d+)", text)[1])
        self.assertEqual(line["radio_busy"], re.search(r"busy radio: (\d+)", text)[1])
        for window in ("rx1", "rx2"):
            orders, *numbers = re.search(rf"^  {window.upper()} +(\d+ .*\.\d+)$", text, re.MULTILINE)[1].split()
            self.assertEqual(sum(int(line[f"{window}_{answer}"]) for answer in self.ANSWERS), int(orders))
            self.assertEqual([line[f"{window}_margin_{part}_ms"] for part in (5, 50, 95)], numbers[1:4])

    def test_stored_experiment(self):
        """E1: each accepted order is a class of points.csv, and no order is forgotten."""
        with tempfile.TemporaryDirectory() as folder:
            target = pathlib.Path(folder) / "e1"
            shutil.copytree(ROOT / "data/e1", target)
            lines = {line["delay_ms"]: line for line in self.causes(target)}
        rates = {(row["delay_ms"], row["quantity"]): float(row["mean_pct"]) for row in validate.read_csv(ROOT / "data/e1/points.csv")}
        self.assertEqual(set(lines), {delay for delay, _ in rates})
        for delay, line in lines.items():
            uplinks, rx1, rx2 = int(line["uplinks"]), int(line["rx1_NONE"]), int(line["rx2_NONE"])
            for count, quantity in ((rx1, "RX1"), (rx2, "RX2"), (rx1 + rx2, "in_time")):
                self.assertAlmostEqual(100 * count / uplinks, rates[delay, quantity], delta=0.051, msg=(delay, quantity))
            self.assertEqual(sum(int(line[f"rx1_{answer}"]) for answer in self.ANSWERS) + int(line["no_order"]), uplinks)
            self.assertEqual(sum(int(line[f"rx2_{answer}"]) for answer in self.ANSWERS), uplinks - rx1)

    def test_other_answers(self):
        """An accepted order with a warning, another text, no answer, and no order for RX2."""
        rows = validate.read_csv(ROOT / "data/validation/d0-l0.tool.csv")[:4]
        for row, answer in zip(rows, ("warn:TX_POWER", "GPS_UNLOCKED", "NO_TX_ACK", "NONE"), strict=True):
            row["rx1_answer"] = answer
        rows.append(rows[-1] | {"confirmed": "0"})
        self.store(rows)
        (line,) = self.causes(self.folder)
        self.assertEqual([line[f"rx1_{answer}"] for answer in self.ANSWERS], ["2", "0", "0", "0", "1", "1"])
        self.assertEqual((line["delay_ms"], line["loss_pct"], line["runs"], line["uplinks"]), ("360", "10", "1", "4"))
        self.assertEqual([line[f"rx2_margin_{part}_ms"] for part in (5, 50, 95)], [""] * 3)


class Secondary(unittest.TestCase):
    """bench/secondary.py, on runs where the limit of each uplink and the need of the gateway are known."""

    NEED_MS = 43.2
    DELAYS = (304, 306, 308, 310, 400, 402, 404, 406)

    def setUp(self):
        self.folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.folder / "runs").mkdir()

    def uplink(self, left1, left2, need):
        """One line of the tool. left1, left2: time from the arrival of the order to the start of RX1 and of RX2."""
        answers = ["NONE" if left >= need else "TOO_LATE" if left >= 0 else "TOO_EARLY" for left in (left1, left2)]
        row = {"confirmed": "1", "complete": "1", "class": "LOST", "m_ms": "42.500", "rx1_delay_s": "1"}
        row |= {"rx1_arrival_ms": f"{1000 - left1:.3f}", "rx1_answer": answers[0], "rx2_arrival_ms": "", "rx2_answer": ""}
        if answers[0] == "NONE":
            return row | {"class": "RX1"}
        row |= {"rx2_arrival_ms": f"{2000 - left2:.3f}", "rx2_answer": answers[1]}
        return row | {"class": "RX2"} if answers[1] == "NONE" else row

    def store(self, need=NEED_MS, lead_time="42.500"):
        """3 repetitions. The limits of their uplinks have the medians 306.25, 307.25, 308.25 and 401.125, 403.125, 405.125."""
        lines = []
        for repetition in (1, 2, 3):
            for delay in self.DELAYS:
                rows = []
                for step in range(-5, 6):
                    limit1, limit2 = 305.25 + repetition + step * 0.5, 399.125 + 2 * repetition + step * 0.25
                    rows.append(self.uplink(need + 2 * (limit1 - delay), need + 4 * (limit2 - delay), need))
                # One uplink that is never in time and one that is always in time: the median does not change.
                nothing = dict.fromkeys(("rx1_arrival_ms", "rx1_answer", "rx2_arrival_ms", "rx2_answer"), "")
                rows += [rows[0] | nothing | {"class": "NO_ORDER"}, self.uplink(500, 0, need)]
                # These two do not count: they would change the time that the gateway needs.
                rows += [self.uplink(1, 1, 0) | {"confirmed": "0"}, self.uplink(1, 1, 0) | {"complete": "0"}]
                rows[-1]["m_ms"] = lead_time
                name = f"d{delay}-r{repetition}"
                with (self.folder / f"runs/{name}.tool.csv").open("w", newline="", encoding="ascii") as handle:
                    writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
                lines.append(f"{name},{delay},{repetition}\n")
        (self.folder / "runs.csv").write_text("run,delay_ms,repetition\n" + "".join(lines), encoding="ascii")

    def analyse(self, folder, *options):
        command = [sys.executable, "-B", ROOT / "bench/secondary.py", folder, *options]
        return subprocess.run(command, check=False, capture_output=True, text=True)

    def test_known_limits(self):
        self.store()
        result = self.analyse(self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        # Student for 2 degrees of freedom: 4.303. Standard deviations of the three medians: 1 and 2 ms.
        for line, window, limit, half in zip(csv.DictReader(result.stdout.splitlines()), ("RX1", "in_time"),
                                             (307.25, 403.125), (4.303 / 3**0.5, 2 * 4.303 / 3**0.5), strict=True):  # fmt: skip
            self.assertEqual((line["window"], line["runs"], line["uplinks"], line["without_order"]), (window, "12", "156", "12"))
            self.assertEqual((line["need_ms"], line["need_expected_ms"], line["need_confirmed"]), ("43.20", "43.20", "1"))
            for name, expected in (("limit_ms", limit), ("limit_low_ms", limit - half), ("limit_high_ms", limit + half)):
                self.assertAlmostEqual(float(line[name]), expected, delta=0.011, msg=(window, name))

    def test_no_order_near_the_need(self):
        """Large steps: the late orders for RX1 have 40.7 ms or less, and the accepted ones 50.7 ms or more. 43.2 ms is possible, 39 ms is not.
        45.7 ms is the middle of this gap: this is not a measurement either."""
        self.DELAYS = (300, 312, 396, 412)
        self.store()
        for k, expected, text in (("0.7", "", "possible"), ("3.2", "", "possible"), ("-3.5", "0", "NOT confirmed")):
            result = self.analyse(self.folder, "--k", k)
            self.assertEqual(result.returncode, 0, result.stderr)
            line = next(csv.DictReader(result.stdout.splitlines()))
            self.assertEqual((line["window"], line["late_up_to_ms"], line["accepted_from_ms"]), ("RX1", "40.70", "50.70"))
            self.assertEqual(line["need_confirmed"], expected)
            self.assertIn(text, result.stderr.splitlines()[1])

    def test_another_gateway(self):
        """A gateway that needs 50 ms: a result, not an error. The program finds the value without knowing it."""
        self.store(need=50)
        result = self.analyse(self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        for line in csv.DictReader(result.stdout.splitlines()):
            self.assertEqual((line["need_ms"], line["need_expected_ms"], line["need_confirmed"]), ("50.00", "43.20", "0"))

    def test_faster_gateway(self):
        """--k changes only what the equation expects: 42.5 + 0.14 ms."""
        self.store(need=42.64)
        for options, expected in ((("--k", "0.14"), ("42.64", "42.64", "1")), ((), ("42.64", "43.20", "0"))):
            result = self.analyse(self.folder, *options)
            self.assertEqual(result.returncode, 0, result.stderr)
            for line in csv.DictReader(result.stdout.splitlines()):
                self.assertEqual((line["need_ms"], line["need_expected_ms"], line["need_confirmed"]), expected, options)

    def test_refused_data(self):
        """Two values of m, or no run near the limit: no result."""
        self.store(lead_time="30.000")
        for options in ((), ("--rx1", "100:200")):
            result = self.analyse(self.folder, *options)
            self.assertEqual((result.returncode, result.stdout), (2, ""), options)

    def test_order_for_rx2_alone(self):
        """--experiment e7: the server sends only the order for RX2, so it loses 2 ms for each ms of delay, and not 4. The server is the
        faster one, so k is 0.14 ms. The own limits of the uplinks of the three repetitions have the medians 819.25, 820.25 and 821.25 ms."""
        folder, lines = self.folder / "e7", []
        (folder / "runs").mkdir(parents=True)
        shutil.copytree(ROOT / "data/p-315", self.folder / "p-315")
        for repetition in (1, 2, 3):
            for delay in (700, 818, 820, 822, 824):  # 700 ms is too far from the limit, and its values are wrong
                rows = []
                for step in range(-5, 6):
                    left = 42.64 + 2 * (818.25 + repetition + step * 0.5 - delay) if delay > 700 else 1.0
                    row = self.uplink(-1, left, 42.64) | {"rx1_arrival_ms": "", "rx1_answer": ""}
                    rows.append(row)
                with (folder / f"runs/d{delay}-r{repetition}.tool.csv").open("w", newline="", encoding="ascii") as handle:
                    writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
                lines.append(f"d{delay}-r{repetition},{delay},{repetition},315.4\n")
        (folder / "runs.csv").write_text("run,delay_ms,repetition,p_50_ms\n" + "".join(lines), encoding="ascii")
        (folder / "limits.csv").write_text("window,limit_ms\nin_time,820.9\n", encoding="ascii")
        result = self.analyse("--experiment", "e7", "--data", self.folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        line = next(csv.DictReader((folder / "secondary.csv").read_text(encoding="ascii").splitlines()))
        self.assertEqual((line["window"], line["runs"], line["need_ms"], line["need_expected_ms"], line["need_confirmed"]),
                         ("in_time", "12", "42.64", "42.64", "1"))  # fmt: skip
        self.assertAlmostEqual(float(line["limit_ms"]), 820.25, delta=0.011)

    def test_stored_experiments(self):
        """The stored tables, calculated again. E1 also with the options that were the only way before."""
        self.assertEqual(self.analyse(ROOT / "data/e1").stdout, (ROOT / "data/e1/secondary.csv").read_text(encoding="ascii"))
        names = sorted(path.parent.name for path in (ROOT / "data").glob("*/secondary.csv"))
        self.assertIn("e4", names)
        for name in names:
            text = io.StringIO()
            secondary.write(secondary.experiment(name, ROOT / "data"), text)
            self.assertEqual(text.getvalue(), (ROOT / f"data/{name}/secondary.csv").read_text(encoding="ascii"), name)


class Rhythm(unittest.TestCase):
    """bench/rhythm.py, on runs with one uplink every 2.2 s, where the moments of the fast answers are known."""

    RUNS, UPLINKS, PERIOD_S, FAST_S = 24, 50, 12.5, 2.0

    def store(self, folder, is_fast):
        """is_fast(moment in the period, random generator): is the server fast? k is short only in the real window of 2 s."""
        generator = random.Random(4)
        (folder / "runs").mkdir(parents=True)
        for run in range(self.RUNS):
            start = generator.uniform(0, self.PERIOD_S)
            tool, gateway = [], []
            for index in range(self.UPLINKS):
                time_s = 2.2 * index
                moment = (start + time_s + 0.1) % self.PERIOD_S  # 0.1 s later at the server: the round trip is 200 ms
                p = generator.gauss(315, 1.5) if is_fast(moment, generator) else max(326, generator.gauss(345, 8))
                k = 0.2 if moment < self.FAST_S else 0.9
                margin = 1000 - 42.5 - p - 200
                tool.append({"time_s": f"{time_s:.6f}", "rx1_arrival_ms": f"{p + 200:.3f}", "rx1_margin_ms": f"{margin:.3f}", "m_ms": "42.500"})
                gateway.append({"lead_us_rx1": str(round(1000 * (margin + 42.5 - k)))})
            for name, rows in ((f"r{run}.tool.csv", tool), (f"r{run}.gateway.csv", gateway)):
                with (folder / "runs" / name).open("w", newline="", encoding="ascii") as handle:
                    writer = csv.DictWriter(handle, list(rows[0]), lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
            (folder / f"runs/r{run}.json").write_text(json.dumps({"round_trip_ms": {"avg": 200.0}}), encoding="utf-8")
        (folder / "runs.csv").write_text("run\n" + "".join(f"r{run}\n" for run in range(self.RUNS)), encoding="ascii")

    def rhythm(self, is_fast):
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name) / "e1"
            self.store(folder, is_fast)
            result = subprocess.run([sys.executable, "-B", ROOT / "bench/rhythm.py", folder], check=False, capture_output=True, text=True)
            lines = analyse.read_csv(folder / "rhythm.csv") if result.returncode == 0 else []
            return result.stdout + result.stderr, lines

    def test_figure(self):
        """The figure needs the raw files of e1 and e4 and the table of this program. Equal data give equal files."""
        if subprocess.run([VENV, "-c", "import matplotlib"], capture_output=True, check=False).returncode != 0:
            self.skipTest("no matplotlib")
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            self.store(folder / "e1", lambda moment, _: moment < self.FAST_S)
            self.store(folder / "e4", lambda *_: True)
            draw = lambda output: subprocess.run([VENV, "-B", ROOT / "bench/figures.py", "rhythm", "--data", folder, "--output", folder / output],
                                                 check=False, capture_output=True, text=True)  # fmt: skip
            self.assertEqual(draw("none").returncode, 1)
            subprocess.run([sys.executable, "-B", ROOT / "bench/rhythm.py", folder / "e1"], check=True, capture_output=True)
            for output in ("one", "two"):
                result = draw(output)
                self.assertEqual(result.returncode, 0, result.stderr)
            for form in ("pdf", "svg"):
                self.assertEqual(*((folder / output / f"rhythm.{form}").read_bytes() for output in ("one", "two")))

    def test_known_rhythm(self):
        text, lines = self.rhythm(lambda moment, _: moment < self.FAST_S)
        found = re.search(r"come back every ([\d.]+) s, for about ([\d.]+) s", text)
        self.assertIn(f"{self.RUNS} of {self.RUNS} runs count", text)
        self.assertAlmostEqual(float(found[1]), self.PERIOD_S, delta=0.06)
        self.assertAlmostEqual(float(found[2]), self.FAST_S, delta=0.3)
        middle, far = lines[12], lines[0]
        self.assertEqual((middle["moment_s"], middle["fast_pct"], far["fast_pct"]), ("0.00", "100.0", "0.0"))
        self.assertLess(float(middle["p_90_ms"]), 320)
        self.assertGreater(float(far["p_10_ms"]), 325)
        self.assertEqual((middle["k_50_ms"], far["k_50_ms"]), ("0.200", "0.900"))

    def test_control(self):
        """The same number of fast answers, but at random: nearly no run has its fast answers close together."""
        text, _ = self.rhythm(lambda _, generator: generator.random() < self.FAST_S / self.PERIOD_S)
        found = re.search(r"(\d+) of 24 runs count, mean vector ([\d.]+)", text)
        self.assertTrue(found is None and "no uplink" in text or found and int(found[1]) <= 8 and float(found[2]) < 0.5, text)

    def test_stored_experiment(self):
        """data/e1/rhythm.csv, calculated again."""
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name) / "e1"
            shutil.copytree(ROOT / "data/e1", folder)
            (folder / "rhythm.csv").unlink()
            subprocess.run([sys.executable, "-B", ROOT / "bench/rhythm.py", folder], check=True, capture_output=True)
            self.assertEqual((folder / "rhythm.csv").read_bytes(), (ROOT / "data/e1/rhythm.csv").read_bytes())


class Night(unittest.TestCase):
    """The real main() of campaign.py, with a server and a measurement that only write what they do."""

    NOTE = DEFAULTS | {"rx1_delay_s": "5", "region_delay_s": "5"}

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.done = []
        self.reasons = []
        self.during = lambda: None
        (self.root / "bench/campaigns").mkdir(parents=True)
        (self.root / "results").mkdir()
        with (self.root / "bench/campaigns/night.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, plan.FIELDS, lineterminator="\n")
            writer.writeheader()
            for name in ("a", "b"):
                line = dict.fromkeys(plan.FIELDS, "1") | dict.fromkeys(NEW, "") | self.NOTE
                line |= {"run": name, "lead_time_ms": "42.5", "duration_s": ""}
                writer.writerow(line)
        self.note = self.root / "results/server.json"
        self.enterContext(mock.patch.multiple(campaign, ROOT=self.root, measure=self.measure, check=self.check))
        self.enterContext(mock.patch.object(settings, "run_step", self.step))
        self.enterContext(mock.patch.object(sys, "argv", ["campaign.py", "night", "1"]))
        for number in (signal.SIGTERM, signal.SIGHUP):
            self.addCleanup(signal.signal, number, signal.signal(number, signal.SIG_DFL))

    def step(self, step, _):
        command = step[1]
        self.done.append(command[1] if command[0] == "bench/bench.sh" else "warm-up" if "warm-up" in command else "provision")
        if self.done[-1] == "log":
            self.log = command[2:]

    def measure(self, run, folder):
        self.assertTrue(folder.is_dir())
        self.done.append("measure")
        self.during()

    def check(self, run, folder, tries):
        found = [self.reasons.pop(0)] if self.reasons else []
        if "delay of" in "".join(found):
            raise ValueError(found[0])
        return {"run": run["run"], "p_50_ms": "341.000"}, found

    def main(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return campaign.main()

    ALL = ("up", "provision", "warm-up")
    END = ("log", "up", "provision")

    def test_order(self):
        """At the start all the settings, at the end the log of the server and the default settings."""
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.done, [*self.ALL, "measure", *self.END])
        self.assertEqual(json.loads(self.note.read_text(encoding="ascii")), DEFAULTS)
        path, since = self.log
        self.assertRegex(path, r"^results/night/server-\d{8}T\d{6}Z\.log$")
        self.assertRegex(since, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

    def test_old_note(self):
        """A campaign was killed, and somebody started the server again: the note is wrong, and nobody knows it."""
        self.note.write_text(json.dumps(self.NOTE), encoding="ascii")
        self.main()
        self.assertEqual(self.done[:4], [*self.ALL, "measure"])

    def test_server_changed_during_the_campaign(self):
        """After a refusal because of a setting, the next attempt applies all the settings again. Not after another reason."""
        self.reasons = ["setting: median of p: 4340 ms, expected 300 to 400 ms", "1 open uplinks"]
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.done, [*self.ALL, "measure", "log", *self.ALL, "measure", "measure", *self.END])

    def test_wrong_delay_of_the_devices(self):
        """The comparison with the events then stops with an error. The settings are also applied again."""
        self.reasons = ["an order with a delay of 1 s"]
        self.assertEqual(self.main(), 0)
        self.assertEqual(self.done, [*self.ALL, "measure", "log", *self.ALL, "measure", *self.END])

    def test_stop(self):
        """Also if the terminal closes (SIGHUP), the server gets its default settings back."""
        for number in (signal.SIGTERM, signal.SIGHUP):
            self.done.clear()
            self.during = lambda number=number: os.kill(os.getpid(), number)
            with self.assertRaises(KeyboardInterrupt):
                self.main()
            self.assertEqual(self.done[-4:], ["measure", *self.END], number)
            self.assertEqual(json.loads(self.note.read_text(encoding="ascii")), DEFAULTS)

    def test_nohup(self):
        """A program that was started to ignore the end of the terminal goes on."""
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        self.during = lambda: os.kill(os.getpid(), signal.SIGHUP)
        self.assertEqual(self.main(), 0)

    def test_log_that_fails(self):
        """The log helps to explain a run. It is not a result: without it, the settings still go back."""
        def fail(step, log):
            self.step(step, log)
            if self.done[-1] == "log":
                raise subprocess.CalledProcessError(1, step[1])

        with mock.patch.object(settings, "run_step", fail):
            self.assertEqual(self.main(), 0)
        self.assertEqual(self.done[-3:], [*self.END])

    def test_results_of_an_older_version(self):
        """The list and the results of e1 have fewer columns. All the runs are finished: nothing is measured or written."""
        shutil.copy(ROOT / "bench/campaigns/e1.csv", self.root / "bench/campaigns")
        (self.root / "results/e1").mkdir()
        shutil.copy(ROOT / "data/e1/runs.csv", self.root / "results/e1")
        with mock.patch.object(sys, "argv", ["campaign.py", "e1"]), contextlib.redirect_stdout(io.StringIO()) as text:
            self.assertEqual(campaign.main(), 0)
        self.assertEqual(self.done, [])
        self.assertIn("230 of 230 runs finished\nmedians of p in ms: 230 runs", text.getvalue())
        self.assertEqual((self.root / "results/e1/runs.csv").read_bytes(), (ROOT / "data/e1/runs.csv").read_bytes())

    def test_old_results(self):
        """runs.csv with other columns: an error, and the file does not change."""
        path = self.root / "results/night/runs.csv"
        path.parent.mkdir()
        path.write_text("run,date\n", encoding="ascii")
        with contextlib.redirect_stderr(io.StringIO()) as text:
            self.main()
        self.assertEqual(path.read_text(encoding="ascii"), "run,date\n")
        self.assertIn("other columns", text.getvalue() + "".join(
            reason.read_text(encoding="utf-8") for reason in (self.root / "results/night").glob("failed/*/reason.txt")))  # fmt: skip


class RealRun(unittest.TestCase):
    """campaign.check() on a complete stored run: 360 ms, 200 uplinks, R = 1 s, m = 42.5 ms."""

    def reasons(self, **changes):
        run = dict.fromkeys(plan.FIELDS, "") | {"run": "d360-l0", "delay_ms": "360", "loss_pct": "0", "uplinks": "200",
            "gap_s": "0.7", "devices": "8", "repetition": "1", "lead_time_ms": "42.5"} | DEFAULTS | changes  # fmt: skip
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (ROOT / "data/validation").glob("d360-l0.*"):
            shutil.copy(path, folder)
        env = folder / "d360-l0.json"
        env.write_text(json.dumps(json.loads(env.read_text(encoding="utf-8")) | json.loads(campaign.settings_text(run))), encoding="utf-8")
        return campaign.check(run, folder, 1)[1]

    def test_good(self):
        self.assertEqual(self.reasons(), [])

    def test_wrong_setting(self):
        """The file of the environment repeats the list. Only the run itself shows the real values."""
        for changes, text in (({"rx2_sf": "9"}, "setting: orders of the capture"), ({"rx_window": "2"}, "setting: orders of the capture"),
                              ({"dedup_ms": "50"}, "setting: median of p"), ({"lead_time_ms": "32.5"}, "the tool used m = 42.5 ms"),
                              ({"duration_s": "3000"}, "the uplinks have")):  # fmt: skip
            found = self.reasons(**changes)
            self.assertTrue(any(reason.startswith(text) for reason in found), (changes, found))
        with self.assertRaisesRegex(ValueError, "an order with a delay of 1 s"):
            self.reasons(rx1_delay_s="5", region_delay_s="5")


class Stored(unittest.TestCase):
    """The programs of the analysis read an old experiment, and write the same files again."""

    def test_e1(self):
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for path in (ROOT / "data").glob("prediction-*.csv"):
            shutil.copy(path, folder)
        shutil.copytree(ROOT / "data/e1", folder / "e1")
        written = ("points.csv", "limits.csv", "causes.csv")
        for name in written:
            (folder / "e1" / name).unlink()
        for command in (["bench/analyse.py", "e1", "--data", folder], ["bench/causes.py", folder / "e1"]):
            subprocess.run([sys.executable, "-B", *command], check=True, capture_output=True, cwd=ROOT)
        for name in written:
            self.assertEqual((folder / "e1" / name).read_bytes(), (ROOT / "data/e1" / name).read_bytes(), name)


class Execute(unittest.TestCase):
    def setUp(self):
        self.log = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "log"

    def test_variables(self):
        settings.run_step(({"DLS_RX_WINDOW": "2"}, ["bash", "-c", "echo window $DLS_RX_WINDOW"]), self.log)
        self.assertEqual(self.log.read_text(encoding="utf-8").splitlines()[-1], "window 2")

    def test_stop(self):
        """The command gets SIGTERM and time to put the network back."""
        script = 'trap "echo network is back; exit 0" TERM; echo ready; while :; do sleep 0.05; done'

        def interrupt(*_):
            raise KeyboardInterrupt

        self.addCleanup(signal.signal, signal.SIGALRM, signal.signal(signal.SIGALRM, interrupt))
        signal.setitimer(signal.ITIMER_REAL, 0.5)
        with self.assertRaises(KeyboardInterrupt):
            settings.execute(["bash", "-c", script], self.log)
        self.assertEqual(self.log.read_text(encoding="utf-8"), "ready\nnetwork is back\n")


if __name__ == "__main__":
    unittest.main()
