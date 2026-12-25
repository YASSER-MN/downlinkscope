#!/usr/bin/env python3
"""linker.py - second implementation of the linking, the CSV file and the indicators.

It follows docs/spec/SPEC.md, sections 9 to 11, and shares no code with the C
program. It does not read the capture: it reads the text of reader.py, line by
line, as a person would do it.

Usage: linker.py csv|summary FILE.pcap [-R SECONDS] [-m MILLISECONDS]
"""

import argparse
import collections
import fractions
import pathlib
import re
import subprocess
import sys

COLUMNS = ("time_s,gateway,dev_addr,f_cnt,confirmed,tmst,freq_mhz,datr,size,class,complete,"
           "rx1_arrival_ms,rx1_margin_ms,rx1_answer,rx2_arrival_ms,rx2_margin_ms,rx2_answer,radio_busy,m_ms,rx1_delay_s")
CODES = ["TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED"]
COUNTER = 2**32
ANSWER_LIMIT_US = 10_000_000
RADIO_LEAD_US = 35_000


class Order:
    def __init__(self, line: "Line", number: int) -> None:
        self.line, self.number = line, number
        self.uplink: Uplink | None = None
        self.window = ""
        self.answer: Line | None = None
        self.is_closed = False  # the gateway answered a later order: it never answers this one
        self.radio_busy = False

    @property
    def is_accepted(self) -> bool:
        return self.answer is not None and self.answer["result"] == "ACCEPTED"

    @property
    def arrival_us(self) -> int:
        return self.line.time_us - self.uplink.line.time_us

    def answer_text(self) -> str:
        if self.answer is None:
            return "NO_TX_ACK"
        result, warning = self.answer["result"], self.answer.get("warning", "")
        code = warning or result
        if code == "UNKNOWN":
            code = csv_text(self.answer["text"])
        if warning:
            return "warn:" + code if self.is_accepted else csv_text(self.answer["text"]) if result == "UNKNOWN" else result
        return "NONE" if self.is_accepted else code


class Uplink:
    def __init__(self, line: "Line") -> None:
        self.line = line
        self.orders: dict[str, list[Order]] = {"RX1": [], "RX2": []}

    def order(self, window: str) -> Order | None:
        """The first accepted order of a window, or the last order."""
        orders = self.orders[window]
        return next((order for order in orders if order.is_accepted), orders[-1] if orders else None)

    @property
    def is_confirmed(self) -> bool:
        return self.line["lorawan"] == "CONFIRMED_UP"

    @property
    def result(self) -> str:
        for window in ("RX1", "RX2"):
            order = self.order(window)
            if order and order.is_accepted:
                return window
        return "LOST" if self.order("RX1") or self.order("RX2") else "NO_ORDER"

    def is_open(self, end_us: int, delay_us: int) -> bool:
        second = self.order("RX2")
        is_final = self.result in ("RX1", "RX2") or (second is not None and second.answer is not None)
        return not is_final and end_us - self.line.time_us < delay_us + 1_000_000


class Line(dict):
    """One line of the text of section 8. The fields "name=value" are the content of the dictionary."""

    def __init__(self, text: str) -> None:
        found = re.fullmatch(r" *(-?)(\d+)\.(\d{6}) (\S+) +(?:(\S+) > (\S+) )?(.*)", text)
        sign, whole, micro, self.name, self.source, self.destination, fields = found.groups()
        self.time_us = (int(whole) * 1_000_000 + int(micro)) * (-1 if sign else 1)
        quoted = re.search(r' text="(.*)"$', fields)
        if quoted:
            fields = fields[:quoted.start()]
        super().__init__(field.split("=", 1) for field in fields.split())
        if quoted:
            self["text"] = quoted[1]


def csv_text(shown: str) -> str:
    """From the form of section 8 to the form of section 10."""
    data = re.sub(rb"\\x([0-9a-f]{2})", lambda found: bytes.fromhex(found[1].decode()), shown.encode())
    return "".join(chr(b) if re.match(rb"[A-Za-z0-9 _.]", bytes([b])) else f"\\x{b:02x}" for b in data)


def milliseconds(us: int) -> str:
    return f"{'-' if us < 0 else ''}{abs(us) // 1000}.{abs(us) % 1000:03}"


def time_on_air_us(line: Line) -> int:
    size, crc = int(line["size"]), 0 if line.get("ncrc") == "1" else 1
    if line["datr"].startswith("FSK"):
        return (9 + size + 2 * crc) * 8 * 1_000_000 // int(line["datr"][3:])
    factor, bandwidth = map(int, re.fullmatch(r"SF(\d+)BW(\d+)", line["datr"]).groups())
    symbol_us = 1000 * 2**factor // bandwidth
    coding = 1 if line["codr"] == "?" else int(line["codr"][2:]) - 4
    bits = max(0, 8 * size - 4 * factor + 16 * crc + (8 if factor >= 7 else 0) + 20)
    payload = -(-bits // (4 * (factor - (2 if factor >= 11 else 0)))) * (coding + 4)
    quarters = 4 * (8 + 8 + payload) + (17 if factor >= 7 else 25)
    return quarters * symbol_us // 4


class Capture:
    """The uplinks and the orders of one capture."""

    def __init__(self, lines: list[Line], delay_us: int) -> None:
        self.delay_us = delay_us
        self.uplinks: list[Uplink] = []
        self.orders: list[Order] = []
        self.unused = collections.Counter()
        self.end_us = lines[-1].time_us if lines else 0
        for line in lines:
            if line.name == "PUSH_DATA" and "tmst" in line:
                self.received(line)
            elif line.name == "PULL_RESP":
                self.ordered(line)
            elif line.name == "TX_ACK":
                self.answered(line)
        self.replay_radio()

    def received(self, line: Line) -> None:
        if line["crc"] == "bad":
            self.unused["crc"] += 1
        elif line.get("lorawan") in ("UNCONFIRMED_UP", "CONFIRMED_UP"):
            self.uplinks.append(Uplink(line))
        else:
            self.unused["other"] += 1

    def ordered(self, line: Line) -> None:
        order = Order(line, len(self.orders))
        self.orders.append(order)
        has_time = line["tmst"] != "none" and "imme" not in line  # the gateway ignores the tmst of an immediate order
        if line.get("lorawan") in ("UNCONFIRMED_DOWN", "CONFIRMED_DOWN") and has_time:
            for uplink in reversed(self.uplinks):
                lead = (int(line["tmst"]) - int(uplink.line["tmst"])) % COUNTER
                if (uplink.line["addr"] == line["addr"] and lead in (self.delay_us, self.delay_us + 1_000_000)
                        and line.time_us - uplink.line.time_us <= 2**31):
                    order.uplink, order.window = uplink, "RX1" if lead == self.delay_us else "RX2"
                    uplink.orders[order.window].append(order)
                    return
        self.unused["order"] += 1

    def answered(self, line: Line) -> None:
        waiting = [order for order in self.orders if order.answer is None and not order.is_closed
                   and (order.line.source, order.line.destination) == (line.destination, line.source)]
        for place, order in enumerate(waiting):
            if order.line["token"] == line["token"] and line.time_us - order.line.time_us <= ANSWER_LIMIT_US:
                order.answer = line
                for older in waiting[:place]:
                    older.is_closed = True
                return
        self.unused["answer"] += 1

    def counting_orders(self, window: str) -> list[Order]:
        return [order for uplink in self.uplinks if (order := uplink.order(window))]

    def lead_us(self, order: Order) -> int:
        return self.delay_us + (1_000_000 if order.window == "RX2" else 0)

    def start_us(self, order: Order) -> int:
        return order.uplink.line.time_us + self.lead_us(order)

    def replay_radio(self) -> None:
        accepted = [order for window in ("RX1", "RX2") for order in self.counting_orders(window) if order.is_accepted]
        ends_us = {}  # one radio for each gateway
        for order in sorted(accepted, key=lambda order: (self.start_us(order), order.number)):
            start_us, gateway = self.start_us(order), order.uplink.line["gw"]
            order.radio_busy = gateway in ends_us and start_us - RADIO_LEAD_US < ends_us[gateway]
            if not order.radio_busy:
                ends_us[gateway] = start_us + time_on_air_us(order.line)


def write_csv(capture: Capture, lead_time_us: int) -> None:
    print(COLUMNS)
    for uplink in capture.uplinks:
        line, result = uplink.line, uplink.result
        cells = [f"{'-' if line.time_us < 0 else ''}{abs(line.time_us) // 1_000_000}.{abs(line.time_us) % 1_000_000:06}",
                 line["gw"], line["addr"], line["fcnt"], int(uplink.is_confirmed), line["tmst"], line["freq"], line["datr"],
                 line["size"], result, int(not uplink.is_open(capture.end_us, capture.delay_us))]
        for window in ("RX1", "RX2"):
            order = uplink.order(window)
            cells += ["", "", ""] if order is None else [
                milliseconds(order.arrival_us), milliseconds(capture.lead_us(order) - lead_time_us - order.arrival_us), order.answer_text()]
        chosen = uplink.order(result) if result in ("RX1", "RX2") else None
        cells += [int(chosen is not None and chosen.radio_busy), milliseconds(lead_time_us), capture.delay_us // 1_000_000]
        print(*cells, sep=",")


def write_summary(capture: Capture, lead_time_us: int) -> None:
    confirmed = [uplink for uplink in capture.uplinks if uplink.is_confirmed]
    final = [uplink for uplink in confirmed if not uplink.is_open(capture.end_us, capture.delay_us)]
    print(f"Uplinks: {len(capture.uplinks)}, confirmed: {len(confirmed)}, open at the end: {len(confirmed) - len(final)}\n")
    print(f"Confirmed uplinks (R = {capture.delay_us // 1_000_000} s, m = {milliseconds(lead_time_us)} ms)")
    for name in ("RX1", "RX2", "LOST", "NO_ORDER"):
        count = sum(uplink.result == name for uplink in final)
        rate = "-"
        if final:
            tenths = int(fractions.Fraction(count * 1000, len(final)) + fractions.Fraction(1, 2))
            rate = f"{tenths // 10}.{tenths % 10}"
        print(f"  {name:<22}{count:>8} {rate:>6} %")

    print("\nAnswers to the orders")
    answers = collections.Counter()
    for order in capture.orders:
        result = order.answer["result"] if order.answer else "no TX_ACK"
        if order.is_accepted:
            result = "NONE with a warning" if "warning" in order.answer else "NONE"
        answers["another text" if result == "UNKNOWN" else result] += 1
    for name in ["NONE", "NONE with a warning", *CODES, "another text", "no TX_ACK"]:
        print(f"  {name:<22}{answers[name]:>8}")

    print("\nMargin of the orders in ms")
    print("  {:<4}{:>10}{:>11}{:>11}{:>11}{:>11}{:>11}".format("", "orders", "min", "5 %", "50 %", "95 %", "max"))
    equal = compared = 0
    for window in ("RX1", "RX2"):
        orders = capture.counting_orders(window)
        margins = sorted(capture.lead_us(order) - lead_time_us - order.arrival_us for order in orders)
        places = [1, *(-(-q * len(margins) // 100) for q in (5, 50, 95)), len(margins)]
        cells = [milliseconds(margins[place - 1]) if margins else "-" for place in places]
        print("  {:<4}{:>10}{:>11}{:>11}{:>11}{:>11}{:>11}".format(window, len(orders), *cells))
        for order in orders:
            if order.answer and order.answer["result"] in ("ACCEPTED", "TOO_LATE", "TOO_EARLY"):
                compared += 1
                equal += order.is_accepted == (capture.lead_us(order) - lead_time_us - order.arrival_us > 0)

    busy = sum(order.radio_busy for window in ("RX1", "RX2") for order in capture.counting_orders(window))
    unused = capture.unused
    print(f"\nSign of the margin equal to the answer: {equal} of {compared}")
    print(f"Accepted orders with a busy radio: {busy}")
    print(f"Not used: {unused['crc']} packets with a bad CRC, {unused['other']} packets that are not uplink data, "
          f"{unused['order']} orders without an uplink, {unused['answer']} TX_ACK without an order")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", choices=("csv", "summary"))
    parser.add_argument("capture")
    parser.add_argument("-R", type=int, default=1, help="delay of RX1 in seconds")
    parser.add_argument("-m", default="42.5", help="lead time of the gateway in milliseconds")
    args = parser.parse_args()
    reader = pathlib.Path(__file__).with_name("reader.py")
    text = subprocess.run([sys.executable, str(reader), args.capture], capture_output=True, text=True, check=True).stdout
    capture = Capture([Line(line) for line in text.splitlines()[:-1]], args.R * 1_000_000)
    lead_time_us = int(fractions.Fraction(args.m) * 1000)
    (write_csv if args.output == "csv" else write_summary)(capture, lead_time_us)


if __name__ == "__main__":
    main()
