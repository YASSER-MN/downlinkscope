#!/usr/bin/env python3
"""test_bench.py - tests of the Python tools of the bench, without the bench.

Only the standard library is necessary: the CI has no package of bench/.venv.
Usage: test_bench.py (from the root of the repository)
"""

import contextlib
import copy
import csv
import dataclasses
import io
import json
import os
import pathlib
import random
import subprocess
import sys
import tempfile
import unittest
import unittest.mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "bench"))
sys.dont_write_bytecode = True

import airtime  # noqa: E402
import campaign  # noqa: E402
import model  # noqa: E402
import plan  # noqa: E402
import steps  # noqa: E402
import trial  # noqa: E402
import validate  # noqa: E402

# The Makefile starts only this file: these tests are a part of it.
from event_bytes import ack, down  # noqa: E402
from test_coverage import Coverage  # noqa: E402, F401
from test_data_sums import DataReadme, DataSums  # noqa: E402, F401
from test_diagnose import Delay, Name, Path, Service  # noqa: E402, F401
from test_diagnose_cases import DiagnoseCases, DnsProgram  # noqa: E402, F401
from test_gateways import (  # noqa: E402, F401
    Compared, HalfDuplex, Pause, Repeated, Status, TokensOfTwoGateways, TwoGateways, Unchanged,
)  # fmt: skip
from test_netns import NetworkScript  # noqa: E402, F401
from test_relay import Relay, SecondPlace  # noqa: E402, F401
from test_second_machine import SecondMachine  # noqa: E402, F401
from test_server_load import Background, ServerLoad  # noqa: E402, F401
from test_stops import Stops  # noqa: E402, F401
from test_settings import (  # noqa: E402, F401
    Causes, Columns, Commands, CompareSteps, Environment, Execute, Figures, Lists, Night, Provision, RealRun, Secondary, Seen,
    Server, Stored, Times,
)  # fmt: skip
from test_tts import (  # noqa: E402, F401
    Scripts, SecondLists, SecondNight, SecondOptions, SecondProvision, SecondRun, SecondSettings,
)  # fmt: skip

PROGRAM = ROOT / os.environ.get("DLS_PROGRAM", "build/downlinkscope")
CAPTURE = ROOT / "tests/golden/smoke-d380.pcap"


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


class Uplinks(unittest.TestCase):
    """The reference capture at 380 ms, and the log that the gateway wrote during it."""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            output = pathlib.Path(folder) / "tool.csv"
            subprocess.run([PROGRAM, "-r", CAPTURE, "-o", output], check=True, stderr=subprocess.DEVNULL)
            cls.tool = validate.read_csv(output)
        cls.gateway = validate.read_csv(CAPTURE.with_suffix(".refsim.csv"))

    def changed(self, index, column, value):
        rows = copy.deepcopy(self.tool)
        self.assertNotEqual(rows[index][column], value)
        rows[index][column] = value
        return validate.compare_uplinks(self.gateway, rows)

    def test_no_difference(self):
        self.assertEqual(len(self.tool), 10)
        self.assertEqual(validate.compare_uplinks(self.gateway, self.tool), [])

    def test_each_column(self):
        changes = [
            ("dev_addr", "00d15009"), ("f_cnt", "7"), ("tmst", "1"), ("class", "LOST"), ("complete", "0"),
            ("rx1_answer", "TOO_LATE"), ("rx2_answer", "NO_TX_ACK"), ("rx1_answer", ""), ("radio_busy", "1"),
        ]  # fmt: skip
        for index in (0, 4, 9):
            for column, value in changes:
                with self.subTest(index=index, column=column):
                    differences = self.changed(index, column, value)
                    self.assertEqual(len(differences), 1)
                    self.assertIn(f"uplink {index + 1}", differences[0])
                    self.assertIn(column, differences[0])

    def test_missing_uplink(self):
        for index in (0, 4, 9):
            self.assertTrue(validate.compare_uplinks(self.gateway, self.tool[:index] + self.tool[index + 1 :]))
            self.assertTrue(validate.compare_uplinks(self.gateway[:index] + self.gateway[index + 1 :], self.tool))

    def test_other_order(self):
        self.assertTrue(validate.compare_uplinks(self.gateway, self.tool[::-1]))

    def test_nothing_is_not_equal(self):
        self.assertTrue(validate.compare_uplinks([], []))

    def test_leads(self):
        """The gateway reads its clock after the arrival, so its lead is smaller."""
        differences = validate.lead_differences_us(self.gateway, self.tool)
        self.assertEqual(len(differences), 20)
        self.assertTrue(all(-5000 < value < 0 for value in differences), differences)


class RadioMarks(unittest.TestCase):
    """The end of each accepted order: the gateway looks 40 to 30 ms before the start, the tool uses 35 ms.
    Each uplink here is 1 s before its start (RX1), and each frame is 1 s long."""

    AIR = 1_000_000

    def compare(self, *orders, first_tmst=2**32 - 1_500_000, late=()):
        """orders: (start in us, the column radio of the log, radio_busy of the tool).
        late: for each order, the time in us that its uplink needed to get to the capture."""
        gateway, tool = [], []
        for number, (start, radio, busy) in enumerate(orders):
            captured = 7_000_000 + start + (late[number] if late else 0)
            same = {"dev_addr": "00d15000", "f_cnt": str(number), "tmst": str((first_tmst + start) % 2**32)}
            log = {"result": "RX1", "error_rx1": "NONE", "error_rx2": "", "radio": radio, "airtime_us": str(self.AIR)}
            gateway.append(same | log | {"radio_busy": str(int(radio == "EMITTING"))})
            seen = {"time_s": f"{captured // 10**6}.{captured % 10**6:06}", "radio_busy": str(busy), "complete": "1"}
            tool.append(same | seen | {"class": "RX1", "rx1_answer": "NONE", "rx2_answer": ""})
        found, boundary = validate.compare_radio(gateway, tool)
        self.assertEqual(validate.compare_uplinks(gateway, tool), found)
        return len(found), boundary

    def test_each_side_of_the_limits(self):
        """The first frame ends at 1 s. The second order starts later by the number of us in the table."""
        for later, radio, busy, expected in (
            (30_000, "EMITTING", 1, (0, 0)), (29_999, "SENT", 1, (1, 0)),  # the look is before the end
            (30_000, "SENT", 1, (0, 1)), (34_999, "SENT", 1, (0, 1)), (34_999, "SENT", 0, (1, 0)),
            (35_000, "SENT", 0, (0, 0)), (35_000, "SENT", 1, (1, 0)), (35_000, "EMITTING", 0, (0, 1)),
            (39_999, "EMITTING", 0, (0, 1)), (40_000, "EMITTING", 0, (1, 0)), (40_000, "SENT", 0, (0, 0)),
        ):  # fmt: skip
            with self.subTest(later=later, radio=radio, busy=busy):
                self.assertEqual(self.compare((0, "SENT", 0), (self.AIR + later, radio, busy)), expected)

    def test_chain(self):
        """The two sides differ for the second order. Then each one has another last frame, and the third
        order is busy for only one of them. Both are correct, and both orders count."""
        second, third = self.AIR + 37_000, 2 * self.AIR + 60_000
        self.assertEqual(self.compare((0, "SENT", 0), (second, "EMITTING", 0), (third, "SENT", 1)), (0, 2))
        self.assertEqual(self.compare((0, "SENT", 0), (second, "EMITTING", 0), (third, "SENT", 0)), (1, 1))
        self.assertEqual(self.compare((0, "SENT", 0), (second, "EMITTING", 0), (third, "EMITTING", 1)), (1, 1))

    def test_two_clocks(self):
        """The tool knows only the time of the capture. The second uplink came to it 1.3 ms late: its
        distance to the end of the first frame is 35.8 ms for the tool and 34.5 ms for the gateway."""
        orders = (0, "SENT", 0), (self.AIR + 34_500, "SENT", 0)
        self.assertEqual(self.compare(*orders, late=(0, 1_300)), (0, 0))
        self.assertEqual(self.compare(*orders), (1, 0))
        # The clock of the tool changes nothing for the gateway.
        orders = (0, "SENT", 0), (self.AIR + 29_500, "SENT", 1)
        self.assertEqual(self.compare(*orders, late=(0, 1_300)), (1, 0))

    def test_first_order(self):
        self.assertEqual(self.compare((0, "SENT", 0)), (0, 0))
        self.assertEqual(self.compare((0, "EMITTING", 1)), (1, 0))

    def test_other_ends(self):
        """A lost order that the tool cannot see, and an accepted order without an end."""
        for radio in ("OVERWRITTEN", "MISSED", ""):
            self.assertEqual(self.compare((0, radio, 0))[0], 1, radio)

    def test_order_of_the_starts(self):
        """An order for RX2 starts after the order for RX1 of the next uplink."""
        rows = [
            {"tmst": "0", "result": "RX2", "radio": "EMITTING", "airtime_us": "1000000"},
            {"tmst": "500000", "result": "RX1", "radio": "SENT", "airtime_us": "1000000"},
        ]
        tool = [
            {"class": "RX2", "radio_busy": "1", "time_s": "0.000000"},
            {"class": "RX1", "radio_busy": "0", "time_s": "0.500000"},
        ]
        self.assertEqual(validate.compare_radio(rows, tool), ([], 0))

    def test_old_log(self):
        """The log of an older gateway has no column radio: radio_busy is compared."""
        row = {"result": "RX1", "radio_busy": "1"}
        self.assertEqual(validate.radio_of(row), "EMITTING")
        self.assertEqual(validate.radio_of(row | {"radio_busy": "0"}), "SENT")
        self.assertEqual(validate.radio_of({"result": "LOST", "radio_busy": "0"}), "")


class Numbers(unittest.TestCase):
    def test_lead(self):
        gateway = [{"lead_us_rx1": "-1000", "lead_us_rx2": "600000"}, {"lead_us_rx1": "", "lead_us_rx2": ""}]
        tool = [
            {"rx1_margin_ms": "-43.400", "rx2_margin_ms": "557.700", "m_ms": "42.500"},
            {"rx1_margin_ms": "", "rx2_margin_ms": "", "m_ms": "42.500"},
        ]
        self.assertEqual(validate.lead_differences_us(gateway, tool), [-100, -200])

    def test_clock_spread(self):
        def rows(*pairs):
            return [{"time_s": time, "tmst": str(tmst)} for time, tmst in pairs]

        self.assertEqual(validate.clock_spread_us(rows(("5.000000", 100), ("6.000050", 1000100))), 50)
        # The counter goes over 2^32, and a clock jumps back by 1 ms.
        self.assertEqual(
            validate.clock_spread_us(rows(("0.000000", 2**32 - 10), ("1.000000", 999990), ("1.999000", 1999990))), 1000
        )

    def test_percentiles(self):
        values = list(range(200, 0, -1))
        self.assertEqual(validate.five_numbers(values), [1, 10, 100, 190, 200])
        self.assertEqual(validate.five_numbers([7]), [7] * 5)

    def test_p2(self):
        rows = [
            {"rx1_arrival_ms": "800.000", "rx2_arrival_ms": "1522.500"},
            {"rx1_arrival_ms": "800.000", "rx2_arrival_ms": ""},
        ]
        self.assertEqual(validate.p2_samples_us(rows, 720400), [2100])


class Table(unittest.TestCase):
    def test_long_names(self):
        lines = [{"run": "2-d0-g0.7", "p": "1"}, {"run": "3-d402-g0.7", "p": ""}, {"run": "a-very-long-name", "p": "3"}]
        rows = [line.split() for line in validate.table(lines)]
        self.assertEqual(rows, [["run", "2-d0-g0.7", "3-d402-g0.7", "a-very-long-name"], ["p", "1", "3"]])


class Packets(unittest.TestCase):
    TEXT = (
        "   0.000000 PULL_DATA 10.10.1.2:53781 > 10.10.2.2:1700 token=d5be gw=d15c000000000001\n"
        "   0.762304 PULL_ACK  10.10.2.2:1700 > 10.10.1.2:53781 token=d5be\n"
        "   5.507461 PUSH_DATA 10.10.1.2:53781 > 10.10.2.2:1700 token=484d gw=d15c000000000001 rxpk=0\n"
        "   6.269526 PUSH_ACK  10.10.2.2:1700 > 10.10.1.2:53781 token=484d\n"
    )
    LOG = (("sent", "PULL_DATA", "d5be"), ("received", "PULL_ACK", "d5be"), ("sent", "PUSH_DATA", "484d"),
           ("received", "PUSH_ACK", "484d"))  # fmt: skip

    def log(self, lines):
        return [dict(zip(("direction", "type", "token"), line, strict=True)) for line in lines]

    def compare(self, lines, text=TEXT):
        return validate.compare_packets(self.log(lines), validate.read_verbose(text))

    def test_equal(self):
        self.assertEqual(self.compare(self.LOG), [])

    def test_missing_on_one_side(self):
        for index in range(4):
            self.assertTrue(self.compare(self.LOG[:index] + self.LOG[index + 1 :]))
            lines = self.TEXT.splitlines(keepends=True)
            self.assertTrue(self.compare(self.LOG, "".join(lines[:index] + lines[index + 1 :])))

    def test_changed(self):
        self.assertTrue(self.compare([("sent", "PULL_DATA", "d5bf"), *self.LOG[1:]]))
        self.assertTrue(self.compare([("sent", "TX_ACK", "d5be"), *self.LOG[1:]]))
        self.assertTrue(self.compare([self.LOG[2], self.LOG[1], self.LOG[0], self.LOG[3]]))

    def test_malformed_is_a_difference(self):
        self.assertTrue(self.compare(self.LOG, self.TEXT + "   7.000000 MALFORMED error=NOT_UDP bytes=60\n"))
        line = "   7.000000 MALFORMED 10.10.2.2:1700 > 10.10.1.2:53781 error=BAD_JSON bytes=60\n"
        self.assertTrue(self.compare(self.LOG, self.TEXT + line))

    def test_nothing_is_not_equal(self):
        self.assertTrue(validate.compare_packets([], []))


class Events(unittest.TestCase):
    """OK = 1, TOO_LATE = 2, TOO_EARLY = 3."""

    TEXT = down(4000000000, 100) + ack(4000000000, 1, 0) + down(5, 4294967295) + ack(5, 3, 1) + down(6, 300) + ack(6, 3, 3)
    ROWS = (("100", "RX1", "NONE", ""), ("4294967295", "RX2", "TOO_EARLY", "NONE"), ("300", "LOST", "TOO_EARLY", "TOO_EARLY"),
            ("400", "NO_ORDER", "", ""))  # fmt: skip

    def compare(self, text=TEXT, rows=ROWS, loss=False):
        names = ("tmst", "class", "rx1_answer", "rx2_answer")
        tool = [dict(zip(names, row, strict=True)) for row in rows]
        return validate.compare_events(validate.read_events(text, 1), tool, 10 if loss else 0)

    def test_too_many_missing_events(self):
        """With a loss of 10 %, some of 100 answers are lost, but not nearly all of them."""
        rows = [(str(tmst), "RX1", "NONE", "") for tmst in range(100)]
        orders = "".join(down(number, number) for number in range(100))
        for events, is_equal in ((100, True), (80, True), (50, False), (1, False)):
            text = orders + "".join(ack(number, 1, 0) for number in range(events))
            self.assertEqual(self.compare(text, rows, loss=True) == [], is_equal, events)

    def test_equal(self):
        self.assertEqual(self.compare(), [])
        self.assertEqual(self.compare(loss=True), [])

    def test_classes(self):
        orders, answers = validate.read_events(self.TEXT, 1)
        self.assertEqual(orders, {4000000000: 100, 5: 4294967295, 6: 300})
        self.assertEqual(answers, [
            (4000000000, "RX1", {"RX1": "NONE", "RX2": ""}),
            (5, "RX2", {"RX1": "TOO_EARLY", "RX2": "NONE"}),
            (6, "LOST", {"RX1": "TOO_EARLY", "RX2": "TOO_EARLY"}),
        ])  # fmt: skip

    def test_other_answer(self):
        """The class is the same, but one status is different. Also with loss."""
        for index, column, value in ((0, 2, "TOO_LATE"), (0, 3, "TOO_EARLY"), (0, 3, "NO_TX_ACK"), (1, 2, "TOO_LATE"),
                                     (1, 2, ""), (1, 3, ""), (2, 2, "COLLISION_PACKET"), (2, 3, "")):  # fmt: skip
            rows = [list(row) for row in self.ROWS]
            rows[index][column] = value
            for loss in (False, True):
                with self.subTest(index=index, column=column, value=value, loss=loss):
                    differences = self.compare(rows=rows, loss=loss)
                    self.assertEqual(len(differences), 1)
                    self.assertIn(f"rx{column - 1}_answer", differences[0])

    def test_all_statuses(self):
        names = ["", "NONE", "TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER",
                 "GPS_UNLOCKED"]  # fmt: skip
        for status, name in enumerate(names):
            answer = validate.read_events(down(7, 100) + ack(7, 2, status), 1)[1][0]
            self.assertEqual(answer[2], {"RX1": "TOO_LATE", "RX2": name})
        with self.assertRaises(ValueError):
            validate.read_events(down(7, 100) + ack(7, 2, 12), 1)

    def test_window_comes_from_the_delay(self):
        text = down(7, 100, seconds=(2,)) + ack(7, 1)
        self.assertEqual(validate.read_events(text, 1)[1], [(7, "RX2", {"RX1": "", "RX2": "NONE"})])

    def test_other_class(self):
        for index in range(3):
            for other in {"RX1", "RX2", "LOST", "NO_ORDER"} - {self.ROWS[index][1]}:
                rows = list(self.ROWS)
                rows[index] = (rows[index][0], other, *rows[index][2:])
                self.assertEqual(len(self.compare(rows=rows)), 1, other)
                self.assertEqual(len(self.compare(rows=rows, loss=True)), 1, other)

    def test_missing_answer(self):
        """Without loss it is a difference. With loss, the TX_ACK can be lost."""
        text = self.TEXT.replace(ack(5, 3, 1), "")
        self.assertEqual(len(self.compare(text)), 1)
        self.assertEqual(self.compare(text, loss=True), [])

    def test_order_without_command(self):
        text = self.TEXT.replace(down(5, 4294967295) + ack(5, 3, 1), "")
        self.assertTrue(self.compare(text, loss=True))

    def test_command_without_order(self):
        text = self.TEXT + down(8, 400)
        self.assertTrue(self.compare(text))
        self.assertEqual(self.compare(text, loss=True), [])

    def test_unknown_uplink(self):
        self.assertTrue(self.compare(self.TEXT + down(8, 500) + ack(8, 1, 0), loss=True))

    def test_answer_without_command(self):
        with self.assertRaises(ValueError):
            self.compare(self.TEXT + ack(9, 1, 0))

    def test_wrong_bytes(self):
        whole = down(5, 100).split()
        for text in ("one two\n", f"1.0 {whole[1]} zz\n", f"1.0 {whole[1]} {whole[2][:-2]}\n", f"1.0 other {whole[2]}\n"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate.read_events(text, 1)

    def test_no_event_is_not_equal(self):
        self.assertTrue(self.compare("", rows=[], loss=True))

    def test_first_line_of_the_broker(self):
        """The client asks for this topic last, so the line shows that it gets all the events. It is not an event."""
        ready = "1766600000.000000000 $SYS/broker/version 6d6f73717569\n"
        self.assertEqual(validate.read_events(ready + self.TEXT, 1), validate.read_events(self.TEXT, 1))
        self.assertTrue(self.compare(ready, rows=[]))

    def test_event_client_is_ready(self):
        """bench.sh asks for the topic of the broker after the two others, and run.sh waits for the first line."""
        script = (ROOT / "bench/bench.sh").read_text(encoding="utf-8")
        places = [script.index(topic) for topic in ("/command/down'", "/event/ack'", "'$SYS/broker/version'")]
        self.assertEqual(places, sorted(places))
        script = (ROOT / "bench/run.sh").read_text(encoding="utf-8")
        script = script[script.index("\nvalidate_run() {") :]
        places = [script.index(text) for text in ("bench/bench.sh events", "\n    wait_for_events ", "bench/refsim.py")]
        self.assertEqual(places, sorted(places))


class TokenCase(unittest.TestCase):
    """The stored case of two open orders with the token 8959 (fact F16). Only three uplinks have their events."""

    DIFFERENT = {"packets": [], "uplinks": [], "events": []}

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "tool.csv"
            command = [PROGRAM, "-v", "-r", ROOT / "data/token/token.pcap", "-o", path]
            cls.text = subprocess.run(command, check=True, capture_output=True, text=True).stdout
            cls.tool = validate.read_csv(path)[:3]
        events = validate.read_events((ROOT / "data/token/events.txt").read_text(encoding="ascii"), 1)
        cls.events = validate.compare_events(events, cls.tool, 0)

    def case(self, text=None, **differences):
        shown = validate.read_verbose(text or self.text)
        return validate.token_case(shown, self.DIFFERENT | {"events": self.events} | differences, 1, 804_800)

    def test_stored_case(self):
        self.assertEqual(len(self.events), 3)
        self.assertEqual(self.case(), "token case (F16): the token 8959 for 00d15000/19 and 00d15002/19")

    def test_another_difference(self):
        """One more difference that the token does not explain: the reason is not only the token."""
        other = f"uplink with tmst {self.tool[1]['tmst']}: class: event 'RX1', tool 'LOST'"
        self.assertIsNone(self.case(events=[*self.events, other]))
        self.assertIsNone(self.case(events=[*self.events, "no events or no uplinks"]))
        self.assertIsNone(self.case(events=[]))
        for name in ("packets", "uplinks"):
            self.assertIsNone(self.case(**{name: ["x"]}))

    def test_other_tokens(self):
        """The orders of 00d15002 get another token: nothing explains the wrong event."""
        lines = [line.replace("token=8959", "token=895a") if number > 22 else line
                 for number, line in enumerate(self.text.splitlines())]  # fmt: skip
        self.assertEqual("\n".join(lines).count("895a"), 4)
        self.assertIsNone(self.case("\n".join(lines)))

    def test_order_that_was_closed_before(self):
        """The same token again, but the last answer of the first order was at the server long before."""
        lines = self.text.splitlines()
        far = [f"{float(line[:11]) + (5 if number > 22 else 0):11.6f}{line[11:]}" for number, line in enumerate(lines)]
        self.assertIsNone(self.case("\n".join(far)))


class Program(unittest.TestCase):
    """validate.py as a program, with a folder made from the reference capture at 380 ms."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name)
        self.write(".pcap", CAPTURE.read_bytes())
        self.write(".gateway.csv", CAPTURE.with_suffix(".refsim.csv").read_bytes())
        command = [PROGRAM, "-v", "-r", CAPTURE, "-o", self.path(".tool.csv")]
        result = subprocess.run(command, check=True, capture_output=True, text=True)
        packets = "".join(
            f"0,{packet['direction']},{packet['type']},{packet['token']},0\n" for packet in validate.read_verbose(result.stdout)
        )
        self.write(".packets.csv", ("time_us,direction,type,token,bytes\n" + packets).encode())
        self.rows = validate.read_csv(self.path(".tool.csv"))
        events = "".join(down(n, int(row["tmst"])) + ack(n, 3, 1) for n, row in enumerate(self.rows, 1))
        self.write(".events.txt", events.encode())
        self.write_env()

    def path(self, suffix):
        return self.folder / f"a{suffix}"

    def write(self, suffix, content):
        self.path(suffix).write_bytes(content)

    def write_env(self, **changes):
        env = {"date": "2026", "delay_ms": 380, "loss_pct": 0, "uplinks": 10, "rx1_delay_s": 1, "round_trip_ms": {"avg": 760.7}}
        self.write(".json", json.dumps(env | changes).encode())

    def replace(self, suffix, old, new, count=1):
        content = self.path(suffix).read_text(encoding="ascii")
        self.assertIn(old, content)
        self.write(suffix, content.replace(old, new, count).encode())

    def result(self):
        command = [sys.executable, "-B", ROOT / "bench/validate.py", self.folder, "--tool", PROGRAM]
        return subprocess.run(command, check=False, capture_output=True, text=True)

    def expect(self, code, text):
        result = self.result()
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertIn(text, result.stdout + result.stderr)

    def test_no_difference(self):
        self.expect(0, "1 runs, 10 uplinks: no difference")
        line = validate.read_csv(self.folder / "validation.csv")[0]
        self.assertEqual((line["RX2"], line["events"], line["events_missing"], line["malformed"]), ("10", "10", "0", "0"))
        names = ("radio_busy", "sent", "overwritten", "missed", "boundary")
        self.assertEqual([line[name] for name in names], ["0", "10", "0", "0", "0"])

    def test_difference_in_the_packets(self):
        self.replace(".packets.csv", "sent,TX_ACK", "sent,PUSH_DATA")
        self.expect(1, "a: packets: 1 differences")

    def test_difference_in_the_uplinks(self):
        self.replace(".gateway.csv", "TOO_EARLY", "TOO_LATE")
        self.expect(1, "a: uplinks: 1 differences")

    def test_difference_in_the_events(self):
        tmst = int(self.rows[0]["tmst"])
        self.replace(".events.txt", down(1, tmst) + ack(1, 3, 1), down(1, tmst) + ack(1, 3, 3))
        self.expect(1, "a: events: 1 differences")

    def test_number_of_uplinks(self):
        self.write_env(uplinks=11)
        self.expect(1, "the run has 11 uplinks, and the log 10")

    def test_missing_event(self):
        """A difference without loss, a counted event with loss."""
        self.replace(".events.txt", ack(1, 3, 1), "")
        self.expect(1, "no event came")
        self.write_env(loss_pct=10)
        self.expect(0, "no difference")
        self.assertEqual(validate.read_csv(self.folder / "validation.csv")[0]["events_missing"], "1")

    def test_missing_file(self):
        for suffix in (".json", ".packets.csv", ".events.txt", ".gateway.csv", ".tool.csv", ".pcap"):
            content = self.path(suffix).read_bytes()
            self.path(suffix).unlink()
            with self.subTest(suffix=suffix):
                self.assertEqual(self.result().returncode, 2)
            self.write(suffix, content)

    def test_run_without_its_environment(self):
        """Another complete run is in the folder: the run without a .json file is not forgotten."""
        for path in list(self.folder.iterdir()):
            if path.suffix != ".json":
                (self.folder / path.name.replace("a", "b", 1)).write_bytes(path.read_bytes())
        self.expect(2, "b")


class TransmitTime(unittest.TestCase):
    """The option -a -s calculates the transmit time from the traffic alone, and the log of the simulated gateway knows it.
    Each stored capture is shorter than one hour, so the highest value in one hour is the sum of all the transmissions."""

    BANDS = (("865.0-868.0", 865_000, 867_999, 36), ("868.0-868.6", 868_000, 868_600, 36), ("869.4-869.65", 869_400, 869_650, 360))
    RX2_KHZ = 869_525

    def log(self, capture):
        """{band: transmit time in us} from the log. RX1 has the frequency of its uplink, which only the tool writes."""
        rows = validate.read_csv(capture.with_suffix(".gateway.csv"))
        uplinks = validate.read_csv(capture.with_suffix(".tool.csv"))
        names = ("dev_addr", "f_cnt", "tmst")
        self.assertEqual([[row[name] for name in names] for row in rows], [[row[name] for name in names] for row in uplinks])
        sums = dict.fromkeys((band[0] for band in self.BANDS), 0)
        for row, uplink in zip(rows, uplinks, strict=True):
            if row["radio"] == "SENT":
                self.assertIn(row["result"], ("RX1", "RX2"))
                khz = self.RX2_KHZ if row["result"] == "RX2" else round(float(uplink["freq_mhz"]) * 1000)
                (band,) = (name for name, low, high, _ in self.BANDS if low <= khz <= high)
                sums[band] += int(row["airtime_us"])
        return len(rows), sums

    def test_stored_captures(self):
        captures = sorted(path for folder in ("validation", "live") for path in (ROOT / "data" / folder).glob("*.pcap"))
        self.assertEqual(len(captures), 8)
        uplinks = total = 0
        for capture in captures:
            with self.subTest(capture=capture.name):
                count, sums = self.log(capture)
                uplinks, total = uplinks + count, total + sum(sums.values())
                command = [PROGRAM, "-a", "-s", "-r", capture]
                lines = subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.splitlines()
                self.assertEqual(lines[-5:], [
                    "Alarms: REPLAY 0, JOIN_BURST 0, TX_TIME 0", "Highest transmit time in one hour",
                    *(f"  {f'{band} MHz':<16}{(sums[band] + 500) // 1000 / 1000:10.3f} s of {limit:3d} s" for band, _, _, limit in self.BANDS),
                ])  # fmt: skip
        self.assertEqual((uplinks, (total + 500) // 1000), (1500, 390_769))


class Plan(unittest.TestCase):
    SMALL = {"delay_ms": [0, 100, 200], "loss_pct": [0, 5], "rx1_delay_s": [1], "devices": [8], "uplinks": [50],
             "gap_s": [2.2], "repetitions": 4}  # fmt: skip

    def test_each_combination_one_time(self):
        runs = plan.plan(self.SMALL)
        self.assertEqual(len(runs), 24)
        self.assertEqual(len({run["run"] for run in runs}), 24)
        found = {(run["delay_ms"], run["loss_pct"], run["repetition"]) for run in runs}
        self.assertEqual(found, {(d, loss, n) for d in (0, 100, 200) for loss in (0, 5) for n in (1, 2, 3, 4)})

    def test_order(self):
        """The same seed gives the same order. The order changes between the repetitions."""
        self.assertEqual(plan.plan(self.SMALL, 1), plan.plan(self.SMALL, 1))
        self.assertNotEqual(plan.plan(self.SMALL, 1), plan.plan(self.SMALL, 2))
        runs = plan.plan(self.SMALL)
        orders = [[(run["delay_ms"], run["loss_pct"]) for run in runs[at : at + 6]] for at in range(0, 24, 6)]
        self.assertGreater(len({tuple(order) for order in orders}), 1)

    def test_e1(self):
        """46 delays, all in one random order in each of the 5 repetitions."""
        runs = plan.plan(plan.CAMPAIGNS["e1"])
        expected = sorted({*range(0, 1001, 50), *range(290, 321, 2), *range(392, 413, 2)})
        self.assertEqual((len(expected), len(runs)), (46, 230))
        for repetition in range(5):
            part = [run["delay_ms"] for run in runs[46 * repetition : 46 * (repetition + 1)]]
            self.assertEqual(sorted(part), expected)
            self.assertNotEqual(part, expected)
        self.assertEqual({(run["devices"], run["uplinks"], run["gap_s"], run["loss_pct"]) for run in runs}, {(8, 50, 2.2, 0)})

    def test_e11(self):
        """14 pairs with a better signal at the slow gateway, 2 pairs with the same signal, and the fast one alone."""
        runs = plan.plan(plan.CAMPAIGNS["e11"])
        first = {(run["delay_ms"], run["second_delay_ms"], run["signal"], run["priority"]) for run in runs}
        slow = {(50, slow) for slow in (150, 240, 260)} | {(250, slow) for slow in (350, 380, 440, 460)}
        slow |= {(290, slow) for slow in (330, 400, 430, 440, 455, 480, 500)}
        expected = {(*pair, "-1,8", "") for pair in slow} | {(290, 470, "", ""), (290, 470, "", "100,1"), (290, "", "", "")}
        self.assertEqual((first, len(runs)), (expected, 85))

    def test_other_links(self):
        def values(name, *columns):
            runs = plan.plan(plan.CAMPAIGNS[name])
            return len(runs), {tuple(run[column] for column in columns) for run in runs}

        self.assertEqual(values("e12", "delay_ms", "delay_down_ms"), (15, {(100, 546), (323, 323), (546, 100)}))
        delays = (0, 200, 300, 400, 600, 780, *range(802, 830, 3))
        self.assertEqual(values("e13", "delay_ms", "bridge"), (80, {(delay, "gateway") for delay in delays}))
        self.assertEqual(values("e14", "delay_ms", "jitter_ms"), (20, {(300, 40), (343, 40), (400, 40), (343, "")}))
        four = {(devices, delay, factor, 1, 1, 300, 0) for devices in (10, 50) for delay in (100, 380) for factor in (12, 9)}
        self.assertEqual(values("e15", "devices", "delay_ms", "rx2_sf", "half_duplex", "stat", "duration_s", "gap_s"), (40, four))
        self.assertEqual(values("e16", "delay_ms", "uplinks", "repeat", "repeat_after_s", "fcnt_check"),
                         (4, {(500, 20, 1, 3, 1), (100, 20, 1, 3, 1)}))  # fmt: skip

    def test_second_pilot(self):
        """One short run for each new mechanism, before the publication."""
        runs = plan.plan(plan.CAMPAIGNS["pilot2"])
        self.assertEqual({run["uplinks"] for run in runs}, {10})
        columns = ("delay_ms", "second_delay_ms", "bridge", "repeat", "fcnt_check")
        self.assertEqual({tuple(run[column] for column in columns) for run in runs}, {
            (290, 400, "", "", ""), (290, 500, "", "", ""), (600, "", "gateway", "", ""), (100, "", "", 1, ""), (100, "", "", 1, 1),
        })  # fmt: skip

    def test_last_pilot(self):
        """One short run for each setting that no other trial had: 12 runs, and each value of these columns."""
        runs = plan.plan(plan.CAMPAIGNS["pilot6"])
        self.assertEqual(len(runs), 12)
        columns = ("delay_ms", "second_delay_ms", "signal", "priority", "delay_down_ms", "jitter_ms", "repeat", "fcnt_check")
        links = {tuple(run[column] for column in columns) for run in runs if run["duration_s"] == "" and run["loss_pct"] == 0}
        self.assertEqual(links, {
            (50, 150, "-1,8", "", "", "", "", ""), (250, 460, "-1,8", "", "", "", "", ""),
            (290, 470, "", "", "", "", "", ""), (290, 470, "", "100,1", "", "", "", ""),
            (100, "", "", "", 510, "", "", ""), (510, "", "", "", 100, "", "", ""),
            (400, "", "", "", "", 40, "", ""), (500, "", "", "", "", "", 1, 1),
        })  # fmt: skip
        columns = ("delay_ms", "devices", "duration_s", "rx_window", "rx2_sf", "half_duplex", "stat")
        random_times = {tuple(run[column] for column in columns) for run in runs if run["duration_s"] != ""}
        self.assertEqual(random_times, {(100, 10, 60, 1, 12, "", ""), (380, 50, 60, 0, 12, 1, 1), (100, 50, 60, 0, 9, 1, 1)})
        self.assertEqual([run["delay_ms"] for run in runs if run["loss_pct"] == 5], [100])

    def test_pilot(self):
        runs = plan.plan(plan.CAMPAIGNS["pilot"])
        self.assertEqual(sorted(run["delay_ms"] for run in runs), [0, 300, 350, 400, 450])
        self.assertEqual({run["uplinks"] for run in runs}, {10})

    def test_same_name(self):
        with self.assertRaises(ValueError):
            plan.plan(self.SMALL | {"gap_s": [1.2, 2.2]})

    def test_stored_list(self):
        """The list in the repository is the output of the program. An older list has fewer columns: they
        have the default values."""
        for name, content in plan.CAMPAIGNS.items():
            expected = [{key: str(value) for key, value in run.items()} for run in plan.plan(content)]
            stored = validate.read_csv(ROOT / f"bench/campaigns/{name}.csv")
            self.assertEqual([plan.complete(run) for run in stored], expected)


class Trial(unittest.TestCase):
    """trial.py: the runs of two trials go to the folders of their experiments."""

    EXPECTED = {
        "e2": {"d100-l5-R1-n8-01"}, "e8": {"d100-l0-R1-n10-w1-t60-01"},
        "e11": {f"d{first}-l0-R1-n8-g{second}-01" for first, second in (
            (50, "150-em1x8"), (250, "460-em1x8"), (290, "400-em1x8"), (290, "500-em1x8"), (290, "470"), (290, "470-v100x1"))},
        "e13": {"d600-l0-R1-n8-igateway-01"},
        "e14": {"d400-l0-R1-n8-j40-01"}, "e15": {"d380-l0-R1-n50-t60-h1-c1-01", "d100-l0-R1-n50-s9-t60-h1-c1-01"},
        "e16": {"d100-l0-R1-n8-a1-o3-f1-01", "d500-l0-R1-n8-a1-o3-f1-01"},
        # Repeated frames without the check of the counter: only in the trial. And two settings of e12, which had another sum then.
        "": {"d100-l0-R1-n8-a1-o3-01", "d100-l0-R1-n8-b510-01", "d510-l0-R1-n8-b100-01"},
    }  # fmt: skip

    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name in ("pilot2", "pilot6"):
            lines = []
            for run in plan.plan(plan.CAMPAIGNS[name]):
                (self.root / name / run["run"]).mkdir(parents=True)
                for ending in (*trial.FILES, ".pcap"):
                    (self.root / name / run["run"] / f"{run['run']}{ending}").write_text(run["run"], encoding="ascii")
                lines.append(dict.fromkeys(campaign.FIELDS, "7") | run)
            with (self.root / name / "runs.csv").open("w", encoding="ascii", newline="") as handle:
                writer = csv.DictWriter(handle, campaign.FIELDS, lineterminator="\n")
                writer.writeheader()
                writer.writerows(lines)

    def test_sort(self):
        target = self.root / "target"
        names = trial.sort_runs(target, [self.root / "pilot2", self.root / "pilot6"], ROOT / "data")
        self.assertEqual({name: set(runs) for name, runs in names.items()}, self.EXPECTED)
        self.assertEqual({path.name for path in target.iterdir() if path.is_dir()}, set(self.EXPECTED) - {""} | {"p-315", "p-311"})
        for name in set(self.EXPECTED) - {""}:
            rows = validate.read_csv(target / name / "runs.csv")
            self.assertEqual({row["run"] for row in rows}, self.EXPECTED[name])
            self.assertEqual({row["tries"] for row in rows}, {"7"})
            files = {path.name for path in (target / name / "runs").iterdir()}
            self.assertEqual(files, {run + ending for run in self.EXPECTED[name] for ending in trial.FILES})
        self.assertTrue((target / "prediction-e11.csv").exists())
        self.assertTrue((target / "p-315/prediction-e11.csv").exists() and (target / "p-311/prediction-e11.csv").exists())

    def test_refused(self):
        with self.assertRaises(ValueError):  # the same trial two times
            trial.sort_runs(self.root / "target", [self.root / "pilot6"] * 2, ROOT / "data")
        self.assertFalse((self.root / "target").exists())
        with self.assertRaises(FileExistsError):
            trial.sort_runs(self.root / "pilot2", [self.root / "pilot6"], ROOT / "data")
        with (
            unittest.mock.patch.object(sys, "argv", ["trial.py", "data/e11", str(self.root / "pilot6")]),
            contextlib.redirect_stderr(io.StringIO()) as output,
        ):
            self.assertEqual(trial.main(), 2)
        self.assertIn("not a folder in results/", output.getvalue())


class Checks(unittest.TestCase):
    """A good run, and then one change for each check."""

    RUN = plan.complete({"run": "a", "delay_ms": "100", "loss_pct": "0", "rx1_delay_s": "1", "devices": "8",
                         "uplinks": "50", "gap_s": "2.2", "repetition": "1"})  # fmt: skip
    ENV = {"delay_ms": 100, "loss_pct": 0, "rx1_delay_s": 1, "uplinks": 50, "gap_s": 2.2, "round_trip_ms": {"avg": 200.7},
           "modified": False, "devices": 8, "region_delay_s": 1, "dedup_ms": 200, "rx2_sf": 12, "rx_window": 0,
           "lead_time_ms": 42.5, "duration_s": None, "seed": None}  # fmt: skip
    LINE = {"uplinks": 50, "malformed": 0, "clock_spread_us": 4999, "overwritten": 0, "missed": 0, "lead_min_us": -10_000}
    SAME = {"packets": [], "uplinks": [], "events": []}

    def problems(self, env=None, line=None, differences=None, n_open=0):
        return campaign.problems(
            self.RUN, self.ENV | (env or {}), self.LINE | (line or {}), self.SAME | (differences or {}), n_open
        )

    def test_good(self):
        self.assertEqual(self.problems(), [])
        for average in (200, 203):
            self.assertEqual(self.problems(env={"round_trip_ms": {"avg": average}}), [])

    def test_each_check(self):
        changes = [
            {"differences": {"packets": ["x"]}}, {"differences": {"uplinks": ["x"]}}, {"differences": {"events": ["x"]}},
            {"n_open": 1}, {"line": {"uplinks": 49}}, {"line": {"malformed": 1}}, {"line": {"clock_spread_us": 5000}},
            {"env": {"round_trip_ms": {"avg": 199.999}}}, {"env": {"round_trip_ms": {"avg": 203.001}}},
            {"env": {"delay_ms": 0, "round_trip_ms": {"avg": 200.7}}}, {"env": {"loss_pct": 1}},
            {"env": {"rx1_delay_s": 2}}, {"env": {"uplinks": 49}}, {"env": {"gap_s": 1.2}},
            {"env": {"lead_time_ms": 32.5}}, {"env": {"devices": 7}}, {"env": {"duration_s": 60}}, {"env": {"rx_window": 2}},
            {"env": {"modified": True}}, {"line": {"overwritten": 1}}, {"line": {"missed": 1}},
        ]  # fmt: skip
        for change in changes:
            with self.subTest(change=change):
                self.assertEqual(len(self.problems(**change)), 1)

    def two(self, **changes):
        """A run with another link: the reasons for the round trips of the environment."""
        new = changes.pop("run")
        run = plan.complete(self.RUN) | {name: str(value) for name, value in new.items()}
        line = self.LINE | {"uplinks": 50 * (2 if "second_delay_ms" in new else 1)}
        return campaign.problems(run, self.ENV | new | changes, line, self.SAME, 0)

    def test_two_round_trips(self):
        run = {"second_delay_ms": 350}
        for first, second, count in ((200, 700, 0), (203, 703, 0), (199.9, 700, 1), (200, 699.9, 1), (200, 703.1, 1), (700, 200, 2)):
            with self.subTest(first=first, second=second):
                self.assertEqual(len(self.two(run=run, round_trip_ms={"avg": first}, second_round_trip_ms={"avg": second})), count)

    def test_two_directions(self):
        for average, count in ((610, 0), (613, 0), (609.9, 1), (200, 1)):
            self.assertEqual(len(self.two(run={"delay_down_ms": 510}, round_trip_ms={"avg": average})), count)

    def test_number_of_uplinks(self):
        """Each gateway and each repetition gives a line of the tool, but not an uplink that the gateway did not hear."""
        for new, env, lines, not_received in (
            ({"second_delay_ms": 100}, {"second_round_trip_ms": {"avg": 200}}, 100, 0),
            ({"repeat": 1, "repeat_after_s": 3.0}, {}, 100, 0), ({"half_duplex": 1}, {}, 30, 20),
            ({"half_duplex": 1, "second_delay_ms": 100}, {"second_round_trip_ms": {"avg": 200}}, 90, 10),
        ):  # fmt: skip
            run = self.RUN | {name: str(value) for name, value in new.items()}
            for wrong in (0, 1):
                line = self.LINE | {"uplinks": lines + wrong, "not_received": not_received}
                self.assertEqual(len(campaign.problems(run, self.ENV | new | env, line, self.SAME, 0)), wrong, new)

    def test_slow_gateway_program(self):
        """The largest accepted wait is 10 ms. A run without an order has no lead time, and stays good."""
        found = self.problems(line={"lead_min_us": -10_001})
        self.assertEqual(len(found), 1)
        self.assertIn("-10001 us", found[0])
        self.assertEqual(self.problems(line={"lead_min_us": ""}), [])

    def test_summary(self):
        """Medians 10, 14 at 0 ms and 13, 19 at 200 ms. The lines are not in the order of the dates."""
        values = [("4", "200", "19.000"), ("1", "0", "10.000"), ("3", "0", "14.000"), ("2", "200", "13.000")]
        rows = [{"date": date, "delay_ms": delay, "p_50_ms": p} for date, delay, p in values]
        self.assertEqual(
            campaign.summary(rows, part=2),
            [
                "medians of p in ms: 4 runs, lowest 10.000, highest 19.000, mean 14.000, standard deviation 3.742",
                "delay 0 ms: 2 runs, mean 12.000, standard error 2.000",
                "delay 200 ms: 2 runs, mean 16.000, standard error 3.000",
                "200 ms minus 0 ms: 4.000, standard error 3.606",
                "first 2 runs: mean 11.500, standard error 1.500",
                "last 2 runs: mean 16.500, standard error 2.500",
                "last minus first: 5.000, standard error 2.915",
            ],
        )

    def test_summary_of_a_pilot(self):
        """One run for each delay has no standard error. One run alone has no standard deviation."""
        rows = [{"date": str(n), "delay_ms": str(100 * n), "p_50_ms": f"{340 + n}.000"} for n in range(3)]
        line = "medians of p in ms: 3 runs, lowest 340.000, highest 342.000, mean 341.000, standard deviation 1.000"
        self.assertEqual(campaign.summary(rows), [line])
        self.assertEqual(campaign.summary(rows[:1]), ["medians of p in ms: 1 runs, 340.000"])

    def test_malformed_count(self):
        text = "downlinkscope: 46 datagrams, 0 malformed; 20 packets, 0 malformed\n"
        self.assertEqual(validate.malformed_count(text), 0)
        text = "downlinkscope: 46 datagrams, 2 malformed (BAD_JSON 2); 20 packets, 1 malformed (BAD_SIZE 1)\n"
        self.assertEqual(validate.malformed_count(text), 3)
        with self.assertRaises(ValueError):
            validate.malformed_count("")


class Publication(unittest.TestCase):
    """The predictions of e11 to e16 are on GitHub before the first run. Until then, section 14 has the word DATE.
    For e17, it is section 15, for e18 and e19 the sections 16 and 17, and for e22 section 21. Section 19 has the second set, for a faster
    server, and section 20 the third one, for the second computer: e5, e7 and e9 to e15 wait for the two, e20 and e21 for one."""

    SPECIFICATION = ROOT / "docs/spec/SPEC.md"
    NAMES = ("e11", "e12", "e13", "e14", "e15", "e16")
    FASTER = ("e5", "e7", "e9", "e10", "e11", "e12", "e13", "e14", "e15")

    def test_no_run_before_the_publication(self):
        for name in campaign.SECTIONS:
            if campaign.waits_for_publication(name, self.SPECIFICATION):
                self.assertFalse((ROOT / "data" / name).exists(), f"data/{name}, and its section has no date")

    def test_which_campaigns_wait(self):
        text = "## 13. DATE\n## 14. Predictions\non GitHub since {}, before\n## 15. Other\nDATE\n## 19. Again\nsince {}\n## 20. Second computer\nsince {}\n"
        path = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "SPEC.md"
        no_section = "## 13. Several gateways\n"
        day = "28 December 2026"
        for content, first, again, third in (
            (text.format("DATE", "DATE", "DATE"), 14, 19, 20), (text.format(day, "DATE", "DATE"), 0, 19, 20), (text.format(day, day, "DATE"), 0, 0, 20),
            (text.format(day, day, day), 0, 0, 0), (no_section, 14, 19, 20),
        ):  # fmt: skip
            path.write_text(content, encoding="utf-8")
            for name in {*self.NAMES, *self.FASTER, "e20", "e21"}:
                waits = (first if name in self.NAMES else 0) or (again if name in (*self.FASTER, "e20") else 0) or (third if name in (*self.FASTER, "e21") else 0)
                self.assertEqual(campaign.waits_for_publication(name, path), waits, (name, content))
        for content, waits in (("## 14. A\nDATE\n## 15. B\nsince 28 December\n", False), ("## 14. A\n## 15. B\nsince DATE\n", True), ("## 14. A\n", True)):
            path.write_text(content, encoding="utf-8")
            self.assertEqual(bool(campaign.waits_for_publication("e17", path)), waits)
            for name, number in (("e18", "16."), ("e19", "17."), ("e22", "21.")):
                path.write_text(content.replace("15.", number), encoding="utf-8")
                self.assertEqual(bool(campaign.waits_for_publication(name, path)), waits)
        path.unlink()  # the other campaigns do not read it
        for name in ("e1", "e2", "e3", "e4", "e8", "pilot2", "trial", "e0-tts", "pilot3", "pilot4", "pilot5", "pilot6", "pilot7"):
            self.assertFalse(campaign.waits_for_publication(name, path))

    def test_section_14_is_there(self):
        self.assertEqual(self.SPECIFICATION.read_text(encoding="utf-8").count("\n## 14. Predictions of E11 to E16"), 1)

    def test_sections_16_and_17_are_there(self):
        text = self.SPECIFICATION.read_text(encoding="utf-8")
        self.assertEqual((text.count("\n## 16. Prediction of E18"), text.count("\n## 17. Prediction of E19")), (1, 1))

    def test_program_refuses(self):
        """Before it asks the server something, and before it makes a folder."""
        server = unittest.mock.Mock(side_effect=AssertionError("the campaign started"))
        with (
            unittest.mock.patch.object(campaign, "waits_for_publication", return_value=14),
            unittest.mock.patch.object(campaign.settings, "Server", server),
            unittest.mock.patch.object(sys, "argv", ["campaign.py", "e11", "1"]),
            contextlib.redirect_stderr(io.StringIO()) as output,
        ):
            self.assertEqual(campaign.main(), 2)
        self.assertIn("section 14", output.getvalue())


class Restart(unittest.TestCase):
    """The loop of the campaign, with a measurement that only writes a file."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = pathlib.Path(folder.name) / "e9"
        self.measured = []
        self.bad = {}  # name of the run: number of attempts that fail

    def measure(self, run, folder):
        self.measured.append(run["run"])
        (folder / "data").write_text("raw", encoding="ascii")
        if self.bad.get(run["run"]) == "stop":
            raise KeyboardInterrupt
        if self.bad.get(run["run"]) == "error":
            raise subprocess.CalledProcessError(1, "run.sh")

    def check(self, run, folder, tries):
        self.assertTrue((folder / "data").exists())
        line = dict.fromkeys(campaign.FIELDS, "1") | {"run": run["run"], "tries": tries}
        return line, ["wrong"] if tries <= self.bad.get(run["run"], 0) else []

    def work(self, names="abc", max_runs=None):
        work = campaign.Campaign([{"run": name} for name in names], self.folder, self.measure, self.check)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            failed = work.work(max_runs)
        self.output = output.getvalue()
        return failed

    def tries(self):
        return {row["run"]: row["tries"] for row in validate.read_csv(self.folder / "runs.csv")}

    def test_all(self):
        self.assertEqual(self.work(), [])
        self.assertEqual(self.measured, ["a", "b", "c"])
        self.assertEqual(self.tries(), {"a": "1", "b": "1", "c": "1"})
        self.assertEqual(len(self.output.splitlines()), 3)
        self.assertFalse((self.folder / "failed").exists())

    def test_finished_runs_stay(self):
        self.work(max_runs=2)
        self.work()
        self.work()
        self.assertEqual(self.measured, ["a", "b", "c"])

    def test_second_attempt(self):
        self.bad = {"b": 1}
        self.assertEqual(self.work(), [])
        self.assertEqual(self.measured, ["a", "b", "b", "c"])
        self.assertEqual(self.tries(), {"a": "1", "b": "2", "c": "1"})
        self.assertEqual((self.folder / "failed/b-1/reason.txt").read_text(encoding="utf-8"), "wrong\n")
        self.assertEqual((self.folder / "failed/b-1/data").read_text(encoding="ascii"), "raw")

    def test_three_attempts(self):
        """The next run is measured. A new start tries again, and keeps the old folders."""
        self.bad = {"b": 9}
        self.assertEqual(self.work(), ["b"])
        self.assertEqual(self.measured, ["a", "b", "b", "b", "c"])
        self.assertEqual(self.tries(), {"a": "1", "c": "1"})
        self.bad = {}
        self.assertEqual(self.work(), [])
        self.assertEqual(self.tries(), {"a": "1", "c": "1", "b": "4"})
        self.assertEqual(sorted(path.name for path in (self.folder / "failed").iterdir()), ["b-1", "b-2", "b-3"])

    def test_three_failed_runs_stop_the_campaign(self):
        """Three runs one after the other without a good attempt: the cause is not chance."""
        self.bad = dict.fromkeys("bcd", 9)
        self.assertEqual(self.work("abcde"), ["b", "c", "d"])
        self.assertEqual(self.measured, list("abbbcccddd"))
        self.assertIn("stop: 3 runs one after the other failed", self.output)
        self.bad = {}
        self.assertEqual(self.work("abcde"), [])

    def test_failed_runs_with_a_good_one_between(self):
        self.bad = dict.fromkeys("abde", 9)
        self.assertEqual(self.work("abcdef"), list("abde"))
        self.assertEqual(self.measured, list("aaabbbcdddeeef"))
        self.assertNotIn("stop", self.output)

    def test_error_of_the_measurement(self):
        self.bad = {"a": "error"}
        with self.subTest("the script failed"):
            self.assertEqual(self.work("a"), ["a"])
        self.assertIn("CalledProcessError", (self.folder / "failed/a-3/reason.txt").read_text(encoding="utf-8"))

    def test_continue_after_a_stop(self):
        self.bad = {"b": "stop"}
        with self.assertRaises(KeyboardInterrupt):
            self.work()
        self.assertEqual(self.tries(), {"a": "1"})
        self.bad = {}
        self.assertEqual(self.work(), [])
        self.assertEqual(self.measured, ["a", "b", "b", "c"])
        self.assertIn("stopped", (self.folder / "failed/b-1/reason.txt").read_text(encoding="utf-8"))
        self.assertEqual((self.folder / "failed/b-1/data").read_text(encoding="ascii"), "raw")

    def test_names_with_the_same_start(self):
        """The failed folder of 'd-1' is not one of 'd'."""
        self.bad = {"d-1": 1}
        self.work(["d-1", "d"])
        self.assertEqual(self.tries(), {"d-1": "2", "d": "1"})


class Steps(unittest.TestCase):
    """The log of ChirpStack: the lines have the form of the real log, with its colour codes."""

    TEXTS = {"a": "Uplink received f_type=ConfirmedDataUp", "b": "Device partially updated dev_eui=d1",
             "c": "Downlink-frame saved downlink_id=7", "d": "Device partially updated dev_eui=d1",
             "e": "Sending downlink frame region_id=eu868"}  # fmt: skip

    def line(self, uplink, us, text, span="up"):
        clock = f"2026-12-24T21:{us // 60000000:02}:{us // 1000000 % 60:02}.{us % 1000000:06}Z"
        return (
            f"\x1b[2m{clock}\x1b[0m \x1b[32m INFO\x1b[0m \x1b[1m{span}\x1b[0m\x1b[1m{{\x1b[0m\x1b[3mdeduplication_id"
            f"\x1b[0m\x1b[2m=\x1b[0m{uplink}\x1b[1m}}\x1b[0m\x1b[2m:\x1b[0m \x1b[2mchirpstack\x1b[0m\x1b[2m:\x1b[0m {text}\n"
        )

    def uplink(self, number, start, times=(0, 5000, 107000, 111000, 111500), without=""):
        """Between the five lines: a line that is not used. After them: the write of the TX_ACK."""
        steps = zip("abcde", times, strict=True)
        lines = [self.line(number, start + time, self.TEXTS[step]) for step, time in steps if step not in without]
        other = self.line(number, start + times[1] + 1, "Metrics saved name=device:d1")
        return [*lines[:2], other, *lines[2:], self.line(number, start + 300000, self.TEXTS["b"], span="tx_ack")]

    def read(self, lines):
        return steps.read_log("".join(lines))

    def test_times(self):
        uplinks, unused = self.read(self.uplink(1, 0) + self.uplink(2, 2200000, (0, 1, 3, 6, 10)))
        self.assertEqual(unused, 0)
        self.assertEqual([[time - times[0] for time in times] for times in uplinks],
                         [[0, 5000, 107000, 111000, 111500], [0, 1, 3, 6, 10]])  # fmt: skip

    def test_missing_line(self):
        for step in "abcde":
            with self.subTest(step=step):
                uplinks, unused = self.read(self.uplink(1, 0, without=step) + self.uplink(2, 2200000))
                self.assertEqual((len(uplinks), unused), (1, 1))

    def test_mixed(self):
        """The second uplink starts before the order of the first one leaves. The third one is alone."""
        lines = sorted(self.uplink(1, 0) + self.uplink(2, 50000))
        uplinks, unused = self.read(lines + self.uplink(3, 2200000))
        self.assertEqual((len(uplinks), unused), (1, 2))

    def test_other_uplinks(self):
        """An unconfirmed uplink is not counted at all."""
        self.TEXTS = self.TEXTS | {"a": "Uplink received f_type=UnconfirmedDataUp"}
        self.assertEqual(self.read(self.uplink(1, 0)), ([], 0))

    def program(self, *options):
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "log"
            lines = self.uplink(1, 0) + self.uplink(2, 2200000, (0, 1000, 3000, 6000, 10000)) + self.uplink(3, 4400000, without="c")
            path.write_text("".join(lines), encoding="utf-8")
            command = [sys.executable, "-B", ROOT / "bench/steps.py", path, *options]
            return subprocess.run(command, check=False, capture_output=True, text=True)

    def test_program(self):
        result = self.program()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            [line.split() for line in result.stdout.splitlines()],
            [
                "2 uplinks used, 1 not used".split(),
                "ms min 5 % 50 % 95 % max".split(),
                "a to b 1.000 1.000 1.000 5.000 5.000".split(),
                "b to c 2.000 2.000 2.000 102.000 102.000".split(),
                "c to d 3.000 3.000 3.000 4.000 4.000".split(),
                "d to e 0.500 0.500 0.500 4.000 4.000".split(),
                "a to e 10.000 10.000 10.000 111.500 111.500".split(),
                "(a to b) + (c to d) 4.000 4.000 4.000 9.000 9.000".split(),
            ],
        )

    def test_csv_file(self):
        """One line for each used uplink. The third uplink has a missing line, so it is not in the file."""
        with tempfile.TemporaryDirectory() as folder:
            path = pathlib.Path(folder) / "steps.csv"
            self.assertEqual(self.program("--csv", path).returncode, 0)
            self.assertEqual(
                path.read_text(encoding="ascii"),
                "time_utc,a_b_ms,b_c_ms,c_d_ms,d_e_ms\n"
                "2026-12-24T21:00:00.000000Z,5.000,102.000,4.000,0.500\n"
                "2026-12-24T21:00:02.200000Z,1.000,2.000,3.000,4.000\n",
            )

    def test_from_and_to(self):
        """--from is inside, --to is outside. The first line of the uplink counts."""
        start = "2026-12-24T21:00:02.200000Z"
        self.assertIn("1 uplinks used, 1 not used", self.program("--from", start).stdout)
        self.assertIn("1 uplinks used, 0 not used", self.program("--to", start).stdout)
        self.assertIn("1 uplinks used, 0 not used", self.program("--from", start, "--to", "2026-12-24T21:00:04Z").stdout)

    def test_no_uplink(self):
        self.assertEqual(self.program("--from", "2026-12-25T00:00:00Z").returncode, 2)


class Model(unittest.TestCase):
    """p of 340 and 360 ms, m of 42.5 ms, R of 1 s, p2 of 2 ms."""

    TIMES = model.Times(e=0, p2=2000, k=0, lead_time=42500, rx1_delay=1000000)
    ALL = model.Times(e=1000, p2=2000, k=500, lead_time=42500, rx1_delay=1000000)

    def shares(self, delay_ms, samples=(340000, 360000), times=TIMES):
        return model.shares(list(samples), round(delay_ms * 1000), times)

    def test_far_from_the_limits(self):
        self.assertEqual(self.shares(0), (2, 0, 0))
        self.assertEqual(self.shares(360), (0, 2, 0))
        self.assertEqual(self.shares(500), (0, 0, 2))

    def test_limit_of_rx1(self):
        """2 x 298.75 + 360 + 42.5 = 1000: a margin of 0 is too late."""
        self.assertEqual(self.shares(298.749), (2, 0, 0))
        self.assertEqual(self.shares(298.75), (1, 1, 0))
        self.assertEqual(self.shares(308.75), (0, 2, 0))

    def test_limit_of_rx2(self):
        """4 x 398.875 + 360 + 2 + 42.5 = 2000."""
        self.assertEqual(self.shares(398.874), (0, 2, 0))
        self.assertEqual(self.shares(398.875), (0, 1, 1))
        self.assertEqual(self.shares(403.875), (0, 0, 2))

    def test_limits_with_all_times(self):
        """2 x 298 + 1 + 360 + 42.5 + 0.5 = 1000, and 4 x 398.25 + 2 x 1 + 360 + 2 + 42.5 + 0.5 = 2000."""
        self.assertEqual(self.shares(297.999, times=self.ALL), (2, 0, 0))
        self.assertEqual(self.shares(298, times=self.ALL), (1, 1, 0))
        self.assertEqual(self.shares(398.249, times=self.ALL), (0, 2, 0))
        self.assertEqual(self.shares(398.25, times=self.ALL), (0, 1, 1))

    def test_other_rx1_delay(self):
        times = model.Times(e=0, p2=2000, k=0, lead_time=42500, rx1_delay=5000000)
        self.assertEqual(self.shares(2298.749, times=times), (2, 0, 0))
        self.assertEqual(self.shares(2298.75, times=times), (1, 0, 1))

    def test_half(self):
        """The first delay where fewer than half of the orders arrive in time."""
        # With R of 5 s, an order that is too late for RX1 is also too late for RX2.
        long = model.Times(e=1000, p2=2000, k=500, lead_time=42500, rx1_delay=5000000)
        for times in (self.TIMES, self.ALL, long):
            for samples in ([340000, 360000], [340000, 350000, 360000], [340000, 340000, 340001, 360000]):
                rx1, rx2 = model.half_delays_us(samples, times)
                for limit, window in ((rx1, 0), (rx2, 1)):
                    before = model.shares(samples, limit - 1, times)
                    after = model.shares(samples, limit, times)
                    self.assertGreaterEqual(2 * sum(before[: window + 1]), len(samples))
                    self.assertLess(2 * sum(after[: window + 1]), len(samples))

    def other(self, delay_ms, samples=(340000,), times=TIMES, **changes):
        changes = {name: round(value * 1000) if name in ("delay_down", "second_delay", "jitter") else value for name, value in changes.items()}
        return self.shares(delay_ms, samples, dataclasses.replace(times, **changes))

    def test_two_directions(self):
        """Only the sum counts: 617.5 + 340 + 42.5 = 1000."""
        for up, down in ((100, 517.5), (308.75, 308.75), (517.5, 100)):
            self.assertEqual(self.other(up, delay_down=down), (0, 1, 0))
            self.assertEqual(self.other(up - 0.001, delay_down=down), (1, 0, 0))

    def test_bridge_on_the_gateway(self):
        """The refusal does not cross the link: 2 x 807.75 + 340 + 2 + 42.5 = 2000."""
        for delay, expected in ((308.749, (1, 0, 0)), (308.75, (0, 1, 0)), (807.749, (0, 1, 0)), (807.75, (0, 0, 1))):
            self.assertEqual(self.other(delay, bridge_on_gateway=True), expected)

    def test_half_with_the_bridge_on_the_gateway(self):
        for times in (self.TIMES, self.ALL):
            times = dataclasses.replace(times, bridge_on_gateway=True)
            for samples in ([340000, 360000], [340000, 350000, 360000]):
                for window, limit in enumerate(model.half_delays_us(samples, times)):
                    before, after = (sum(model.shares(samples, at, times)[: window + 1]) for at in (limit - 1, limit))
                    self.assertTrue(2 * before >= len(samples) > 2 * after)

    def test_slow_gateway(self):
        """The uplink over the fast link, the order over the slow one: 290 + 327.5 + 340 + 42.5 = 1000. The refusal
        and the order for RX2 cross the slow link: 290 + 3 x 441.833 + 340 + 2 + 42.5 = 2000."""
        for slow, expected in ((327.499, (1, 0, 0)), (327.5, (0, 1, 0)), (441.8, (0, 1, 0)), (441.9, (0, 0, 1))):
            self.assertEqual(self.other(290, second_delay=slow, choice="slow"), expected, slow)

    def test_copy_that_is_too_late(self):
        """The server collects during 200 ms. A copy that comes later cannot get the answer."""
        self.assertEqual(self.other(290, second_delay=489.999, choice="slow"), (0, 0, 1))
        for choice in ("slow", "random", "priority"):
            self.assertEqual(self.other(290, second_delay=490, choice=choice), (1, 0, 0))

    def test_random_gateway(self):
        for choice, fast in (("random", 1 / 2), ("priority", 100 / 101)):
            rx1, rx2, lost = self.other(290, second_delay=470, choice=choice)
            self.assertAlmostEqual(rx1, fast)
            self.assertAlmostEqual((rx2, lost), (0, 1 - rx1))

    def test_random_delay(self):
        """The exact rates, compared with 100000 random links."""
        generator = random.Random(1)
        ways = [[generator.gauss(0, 40000) for _ in range(4)] for _ in range(100000)]
        for delay in (300, 343, 400):
            found = [0, 0, 0]
            for way in ways:
                first = 2000 * delay + sum(way[:2]) + 382500
                found[0 if first < 10**6 else 1 if first + 2000 * delay + sum(way[2:]) + 2000 < 2 * 10**6 else 2] += 1
            for value, count in zip(self.other(delay, jitter=40), found, strict=True):
                self.assertAlmostEqual(100 * value, count / 1000, delta=0.6)
        for value, expected in zip(self.other(343, jitter=0.001), self.other(343), strict=True):
            self.assertAlmostEqual(value, expected)

    def test_range_of_a_campaign(self):
        """Five runs of 50 uplinks. With one value of p, only the chance is there: 50 % +- 1.96 x 3.16 %."""
        times = dataclasses.replace(self.TIMES, second_delay=470000, choice="random")
        line = [float(text) for text in model.prediction([[340000] * 50] * 3, 290000, times, of_a_campaign=True)]
        for mean, low, high in (line[:3], line[6:]):
            self.assertAlmostEqual(mean, 50, delta=0.01)
            self.assertAlmostEqual(low, 43.8, delta=0.9)
            self.assertAlmostEqual(high, 56.2, delta=0.9)
        self.assertEqual(line[3:6], [0, 0, 0])
        # Without chance, but with two kinds of runs: 0 to 5 of the five runs are good.
        runs = [[340000] * 50, [380000] * 50]
        line = [float(text) for text in model.prediction(runs, 300000, self.TIMES, of_a_campaign=True)]
        self.assertEqual(line, [50, 0, 100, 50, 0, 100, 0, 0, 0])

    def test_which_range(self):
        """With a choice by chance or random delays, one run alone has no meaning: the range of a campaign."""
        for options, expected in ((["--choice", "random"], (43, 56)), (["--choice", "slow"], None)):
            result = self.program("ab", "--delays", "290:290:1", "--second-delay", "470", *options)
            low, high = (float(text) for text in result.stdout.splitlines()[1].split(",")[4:6])
            self.assertEqual((low, high) == (0, 0) if expected is None else 40 < low < 46 and 54 < high < 60, True, (low, high))

    def test_not_possible(self):
        for changes in ({"second_delay": 200, "choice": "slow"}, {"second_delay": 400, "choice": "slow", "jitter": 40}):
            with self.assertRaises(ValueError):
                self.other(290, **changes)

    def test_samples(self):
        rows = [{"rx1_arrival_ms": "344.123"}, {"rx1_arrival_ms": ""}, {"rx1_arrival_ms": "325.000"}]
        self.assertEqual(model.p_samples_us(rows, 623), [343500, 324377])

    def test_numbers(self):
        self.assertEqual(model.to_us("-0.500"), -500)
        self.assertEqual(model.to_us("42.5"), 42500)
        for text in ("", "nan", "1.2345", "x"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                model.to_us(text)

    def test_delays(self):
        self.assertEqual(model.delays_us(["0:100:50", "50:52:1"]), [0, 50000, 51000, 52000, 100000])
        for text in ("0:100", "100:0:50", "0:100:0", "-1:5:1"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                model.delays_us([text])

    TOOL = "tmst,rx1_arrival_ms,rx1_margin_ms,rx2_arrival_ms,rx2_margin_ms,m_ms\n"
    GATEWAY = "tmst,lead_us_rx1,lead_us_rx2\n"

    def program(self, names, *options, gateway="1,659300,\n2,639300,\n3,,\n"):
        """Run a: 0 ms, p of 340 and 360 ms. Run b: 300 ms, p of 350 ms, e of 1 ms, p2 of 2 ms. k is 0.5 ms."""
        files = {
            "a/a.json": '{"delay_ms": 0, "round_trip_ms": {"avg": 0.2}}',
            "a/a.tool.csv": self.TOOL + "1,340.200,617.300,,,42.500\n2,360.200,597.300,,,42.500\n3,,,,,42.500\n",
            "a/a.gateway.csv": self.GATEWAY + gateway,
            "b/b.json": '{"delay_ms": 300, "round_trip_ms": {"avg": 601}}',
            "b/b.tool.csv": self.TOOL + "1,951.000,6.500,1554.000,403.500,42.500\n",
            "b/b.gateway.csv": self.GATEWAY + "1,48500,445500\n",
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, text in files.items():
                path = pathlib.Path(folder) / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(text, encoding="ascii")
            command = [sys.executable, "-B", ROOT / "bench/model.py", *(pathlib.Path(folder) / name for name in names)]
            return subprocess.run([*command, *options], check=False, capture_output=True, text=True)

    def test_program(self):
        result = self.program("ab", "--delays", "0:600:300", "400:400:1")
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = result.stdout.splitlines()
        self.assertEqual(rows[0], "delay_ms,rx1_pct,rx1_low_pct,rx1_high_pct,rx2_pct,rx2_low_pct,rx2_high_pct,lost_pct")
        self.assertEqual(rows[1], "0,100.0,100.0,100.0,0.0,0.0,0.0,0.0")
        self.assertEqual(rows[2], "300,66.7,50.0,100.0,33.3,0.0,50.0,0.0")
        self.assertEqual(rows[3], "400,0.0,0.0,0.0,66.7,50.0,100.0,33.3")
        self.assertEqual(rows[4], "600,0.0,0.0,0.0,0.0,0.0,0.0,100.0")
        self.assertIn("2 runs, 3 values of p", result.stderr)
        self.assertIn("p in ms: min 340.000, 5 % 340.000, 50 % 350.000, 95 % 360.000, max 360.000", result.stderr)
        self.assertIn("e 1.000 ms, p2 2.000 ms, k 0.500 ms", result.stderr)
        self.assertIn("RX1: fewer than 50 % in time from 303.000 ms (303.000 to 308.000)", result.stderr)
        self.assertIn("RX2: fewer than 50 % in time from 400.750 ms (400.750 to 403.250)", result.stderr)

    def test_program_with_other_links(self):
        """The columns of the setting come first, with the names of the results."""
        for options, header, line in (
            # RX2 in time: p below 2000 - (290 + s + 1) - 43 - 2 - (2 s + 1) ms, so 343 ms for 440, and 358 ms for 435.
            (["--second-delay", "440", "--choice", "slow"], "delay_ms,second_delay_ms,choice",
             "290,440,slow,0.0,0.0,0.0,33.3,0.0,50.0,66.7,50.0,100.0"),
            (["--second-delay", "435", "--choice", "slow"], "delay_ms,second_delay_ms,choice",
             "290,435,slow,0.0,0.0,0.0,66.7,50.0,100.0,33.3,0.0,50.0"),
            (["--choice", "alone"], "delay_ms,second_delay_ms,choice", "290,,alone,100.0"),
            (["--delay-down", "320"], "delay_up_ms,delay_down_ms", "290,320,33.3"),
            (["--jitter", "0"], "delay_ms,jitter_ms", "290,0,100.0"),
            (["--bridge", "gateway"], "delay_ms", "290,100.0"),
        ):  # fmt: skip
            result = self.program("ab", "--delays", "290:290:1", *options)
            self.assertEqual(result.returncode, 0, result.stderr)
            rows = result.stdout.splitlines()
            # The older tables have no interval for LOST, and the one of E13 has their form.
            end = "" if "--bridge" in options else ",lost_low_pct,lost_high_pct"
            self.assertEqual(rows[0], header + ",rx1_pct,rx1_low_pct,rx1_high_pct,rx2_pct,rx2_low_pct,rx2_high_pct,lost_pct" + end)
            self.assertTrue(rows[1].startswith(line), rows[1])
        for options in (["--second-delay", "440"], ["--choice", "slow"], ["--second-delay", "440", "--choice", "alone"]):
            self.assertEqual(self.program("ab", "--delays", "290:290:1", *options).returncode, 2)

    def test_missing_measurement(self):
        """Run a has no order for RX2 and no delay: p2 and e are never replaced by 0 in silence."""
        self.assertEqual(self.program("a").returncode, 2)
        self.assertEqual(self.program("a", "--p2", "2").returncode, 2)
        result = self.program("a", "--p2", "2", "--e", "1", "--delays", "300:300:1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[1], "300,50.0,50.0,50.0,50.0,50.0,50.0,0.0")

    def test_other_uplinks_in_the_log(self):
        """The lead times are compared line by line, so the lines must be the same uplinks."""
        self.assertEqual(self.program("ab", gateway="2,639300,\n3,,\n").returncode, 2)
        self.assertEqual(self.program("ab", gateway="1,659300,\n9,639300,\n3,,\n").returncode, 2)

    def test_delay_with_decimals(self):
        result = self.program("ab", "--delays", "1000.125:1000.125:1", "10:10:1")
        self.assertEqual([line.split(",")[0] for line in result.stdout.splitlines()[1:]], ["10", "1000.125"])

    def test_no_run(self):
        self.assertEqual(self.program("c").returncode, 2)


if __name__ == "__main__":
    unittest.main()
