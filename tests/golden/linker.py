#!/usr/bin/env python3
"""linker.py - second implementation of the linking, the CSV file, the indicators and the delays.

It follows docs/spec/SPEC.md, sections 9 to 11 and 13, and shares no code with
the C program. It does not read the capture: it reads the text of reader.py,
line by line, as a person would do it.

Usage: linker.py csv|summary|delays FILE.pcap [-R SECONDS] [-m MILLISECONDS]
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
CLASSES = ("RX1", "RX2", "LOST", "NO_ORDER")  # from the best one to the worst one
CODES = ["TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED"]
COUNTER = 2**32
ANSWER_LIMIT_US = 10_000_000
RADIO_LEAD_US = 35_000
SAME_GATEWAY_US = 100_000  # two receptions of one transmission by one gateway are nearer than that


class Push:
    """A PUSH_DATA, with uplinks or without, and the time of its PUSH_ACK."""

    def __init__(self, line: "Line") -> None:
        self.line = line
        self.ack_us: int | None = None

    @property
    def round_trip_us(self) -> int | None:
        return None if self.ack_us is None else self.ack_us - self.line.time_us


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
        code = self.answer.get("warning", "NONE") if self.is_accepted else self.answer["result"]
        text = csv_text(self.answer["text"]) if code == "UNKNOWN" else code
        if self.is_accepted:
            return "NONE" if code == "NONE" else "warn:" + text
        return r"\x4eO_TX_ACK" if text == "NO_TX_ACK" else text  # not the word of an order without an answer


class Uplink:
    def __init__(self, line: "Line", push: Push) -> None:
        self.line, self.push = line, push
        self.orders: dict[str, list[Order]] = {"RX1": [], "RX2": []}
        self.is_copy = False  # another copy of the same frame has the class

    def order(self, window: str) -> Order | None:
        """The first accepted order of a window, or the last order."""
        orders = self.orders[window]
        return next((order for order in orders if order.is_accepted), orders[-1] if orders else None)

    @property
    def first_order(self) -> Order | None:
        """The first order of the capture, also if it is not the one that counts for its window."""
        return min(self.orders["RX1"] + self.orders["RX2"], key=lambda order: order.number, default=None)

    @property
    def server_us(self) -> int | None:
        """The time of the server: the arrival of the first order without the time of the link."""
        if self.first_order is None or self.push.round_trip_us is None:
            return None
        return self.first_order.arrival_us - self.push.round_trip_us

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

    def is_open(self, delay_us: int) -> bool:
        second = self.order("RX2")
        is_final = self.result in ("RX1", "RX2") or (second is not None and second.answer is not None)
        return not is_final and self.line.later_us - self.line.time_us < delay_us + 1_000_000


class Line(dict):
    """One line of the text of section 8. The fields "name=value" are the content of the dictionary."""

    def __init__(self, text: str) -> None:
        found = re.fullmatch(r" *(-?)(\d+)\.(\d{6}) (\S+) +(?:(\S+) > (\S+) )?(.*)", text)
        sign, whole, micro, self.name, self.source, self.destination, fields = found.groups()
        self.time_us = self.later_us = (int(whole) * 1_000_000 + int(micro)) * (-1 if sign else 1)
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
        self.pushes: list[Push] = []
        self.reports: dict[str, list[tuple[int, str]]] = collections.defaultdict(list)
        self.unused = collections.Counter()
        for i in range(len(lines) - 1, 0, -1):  # the largest time from each line to the end: the clock can go back
            lines[i - 1].later_us = max(lines[i - 1].time_us, lines[i].later_us)
        for line in lines:
            if line.name == "PUSH_DATA":
                self.pushed(line)
            elif line.name == "PUSH_ACK":
                self.acknowledged(line)
            elif line.name == "PULL_RESP":
                self.ordered(line)
            elif line.name == "TX_ACK":
                self.answered(line)
        self.replay_radio()
        self.frames = self.put_copies_together()

    def pushed(self, line: Line) -> None:
        """One line of a PUSH_DATA. The lines of one datagram have the same number."""
        if not self.pushes or self.pushes[-1].line["n"] != line["n"]:
            self.pushes.append(Push(line))
        if "txnb" in line:
            self.reports[line["gw"]].append((line.time_us, line["txnb"]))
        if "tmst" in line:
            self.received(line)

    def acknowledged(self, line: Line) -> None:
        for push in reversed(self.pushes):
            if (push.ack_us is None and push.line["token"] == line["token"]
                    and (push.line.source, push.line.destination) == (line.destination, line.source)
                    and line.time_us - push.line.time_us <= ANSWER_LIMIT_US):
                push.ack_us = line.time_us
                return

    def received(self, line: Line) -> None:
        if line["crc"] == "bad":
            self.unused["crc"] += 1
        elif line.get("lorawan") in ("UNCONFIRMED_UP", "CONFIRMED_UP"):
            self.uplinks.append(Uplink(line, self.pushes[-1]))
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


    def is_copy(self, uplink: Uplink, frame: list[Uplink]) -> bool:
        """The two conditions of section 13 for an uplink and a frame with the same address, counter and MIC."""
        if uplink.line.time_us - frame[0].line.time_us >= self.delay_us + 1_000_000:
            return False
        for copy in frame:
            if copy.line["gw"] == uplink.line["gw"]:
                apart = (int(uplink.line["tmst"]) - int(copy.line["tmst"])) % COUNTER
                return min(apart, COUNTER - apart) < SAME_GATEWAY_US
        return True

    def put_copies_together(self) -> list[list[Uplink]]:
        frames, last = [], {}
        for uplink in self.uplinks:
            name = (uplink.line["addr"], uplink.line["fcnt"], uplink.line["mic"])
            if name not in last or not self.is_copy(uplink, last[name]):
                last[name] = []
                frames.append(last[name])
            last[name].append(uplink)
        for frame in frames:
            for uplink in frame:
                uplink.is_copy = uplink is not kept_copy(frame)
        return frames


def kept_copy(frame: list[Uplink]) -> Uplink:
    """The copy that has the class of the frame: the best class, and the first copy with this class."""
    return min(frame, key=lambda uplink: CLASSES.index(uplink.result))


def seconds(us: int) -> str:
    return f"{'-' if us < 0 else ''}{abs(us) // 1_000_000}.{abs(us) % 1_000_000:06}"


def five_values(values: list[int]) -> list[str]:
    """Minimum, 5 %, 50 %, 95 % and maximum, in milliseconds."""
    values = sorted(values)
    places = [1, *(-(-q * len(values) // 100) for q in (5, 50, 95)), len(values)]
    return [milliseconds(values[place - 1]) if values else "-" for place in places]


def write_csv(capture: Capture, lead_time_us: int) -> None:
    print(COLUMNS)
    for uplink in capture.uplinks:
        line, result = uplink.line, uplink.result
        cells = [seconds(line.time_us), line["gw"], line["addr"], line["fcnt"], int(uplink.is_confirmed), line["tmst"], line["freq"], line["datr"],
                 line["size"], "COPY" if uplink.is_copy else result, int(not uplink.is_open(capture.delay_us))]
        for window in ("RX1", "RX2"):
            order = uplink.order(window)
            cells += ["", "", ""] if order is None else [
                milliseconds(order.arrival_us), milliseconds(capture.lead_us(order) - lead_time_us - order.arrival_us), order.answer_text()]
        chosen = uplink.order(result) if result in ("RX1", "RX2") else None
        cells += [int(chosen is not None and chosen.radio_busy), milliseconds(lead_time_us), capture.delay_us // 1_000_000]
        print(*cells, sep=",")


def write_summary(capture: Capture, lead_time_us: int) -> None:
    confirmed = [uplink for uplink in capture.uplinks if uplink.is_confirmed and not uplink.is_copy]
    final = [uplink for uplink in confirmed if not uplink.is_open(capture.delay_us)]
    print(f"Uplinks: {len(capture.uplinks)}, confirmed: {len(confirmed)}, open at the end: {len(confirmed) - len(final)}\n")
    print(f"Confirmed uplinks (R = {capture.delay_us // 1_000_000} s, m = {milliseconds(lead_time_us)} ms)")
    for name in CLASSES:
        count = sum(uplink.result == name for uplink in final)
        rate = "-"
        if final:
            tenths = int(fractions.Fraction(count * 1000, len(final)) + fractions.Fraction(1, 2))
            rate = f"{tenths // 10}.{tenths % 10}"
        print(f"  {name:<22}{count:>8} {rate:>6} %")
    copies = sum(uplink.is_confirmed and uplink.is_copy for uplink in capture.uplinks)
    if copies:
        print(f"  {'COPY':<22}{copies:>8}")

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
        cells = five_values([capture.lead_us(order) - lead_time_us - order.arrival_us for order in orders])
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
    write_transmitted(capture)


def write_transmitted(capture: Capture) -> None:
    """The accepted orders of each gateway, and the number of packets that it says it transmitted."""
    lines = []
    for gateway, reports in sorted(capture.reports.items()):
        if len(reports) < 2 or any(sent == "none" for _, sent in reports):
            continue
        first_us, last_us = reports[0][0], reports[-1][0]
        accepted = 0
        for order in capture.orders:
            if order.is_accepted and order.answer["gw"] == gateway:
                time_us = capture.start_us(order) - RADIO_LEAD_US if order.uplink else order.answer.time_us
                accepted += first_us < time_us <= last_us
        sent = sum(int(sent) for _, sent in reports[1:])
        lines.append("  {:<16}{:>11}{:>13}{:>10}{:>10}{:>12}".format(
            gateway, len(reports), seconds(last_us - first_us), accepted, sent, accepted - sent))
    if lines:
        print("\nOrders that the gateway transmitted (txnb)")
        print("  {:<16}{:>11}{:>13}{:>10}{:>10}{:>12}".format("gateway", "reports", "period_s", "accepted", "txnb", "difference"))
        print(*lines, sep="\n")


def write_delays(capture: Capture, lead_time_us: int) -> None:
    gateways = sorted({uplink.line["gw"] for uplink in capture.uplinks})
    for gateway in gateways:
        uplinks = [uplink for uplink in capture.uplinks if uplink.line["gw"] == gateway]
        trips = [uplink.push.round_trip_us for uplink in uplinks if uplink.push.round_trip_us is not None]
        servers = [uplink.server_us for uplink in uplinks if uplink.server_us is not None]
        ordered = sum(uplink.first_order is not None for uplink in uplinks)
        print(f"Gateway {gateway}: {len(uplinks)} uplinks, {len(trips)} with a round trip, {ordered} with an order")
        for name, cells in (("", ["min", "5 %", "50 %", "95 %", "max"]), ("Round trip in ms", five_values(trips)),
                            ("Server in ms", five_values(servers))):
            print("  {:<17}{:>11}{:>11}{:>11}{:>11}{:>11}".format(name, *cells))
        if servers:
            left_us = capture.delay_us - lead_time_us - sorted(servers)[-(-len(servers) // 2) - 1]
            first_us = max(0, left_us)
            second_us = max(first_us, (left_us + 1_000_000) // 2)
            print(f"  RX1 in time up to a round trip of {milliseconds(first_us)} ms, RX2 up to {milliseconds(second_us)} ms\n")
        else:
            print("  No time of the server: no limit\n")

    several = [frame for frame in capture.frames if len({uplink.line["gw"] for uplink in frame}) > 1]
    if not several:
        return
    answered = collections.Counter(kept_copy(frame).line["gw"] for frame in several if kept_copy(frame).first_order)
    through = ", ".join(f"{gateway}: {answered[gateway]}" for gateway in gateways)
    print(f"Frames of several gateways: {len(several)}, answer through {through}")
    lost = [frame for frame in several
            if kept_copy(frame).result == "LOST" and not kept_copy(frame).is_open(capture.delay_us)]
    in_time = sum(is_in_time_elsewhere(capture, frame, lead_time_us) for frame in lost)
    print(f"LOST: {len(lost)}, in time through another gateway: {in_time}")


def is_in_time_elsewhere(capture: Capture, frame: list[Uplink], lead_time_us: int) -> bool:
    """Tell if the first order of a lost frame would come in time through another gateway."""
    lost = kept_copy(frame)
    order, trip_us = lost.first_order, lost.push.round_trip_us
    if trip_us is None:
        return False
    departure_us = order.line.time_us - trip_us // 2
    for copy in frame:
        other_us = copy.push.round_trip_us
        if copy.line["gw"] == lost.line["gw"] or other_us is None:
            continue
        need_us = departure_us + other_us // 2 - copy.line.time_us + lead_time_us
        if need_us < capture.lead_us(order) or (order.window == "RX1" and need_us + other_us < capture.delay_us + 1_000_000):
            return True
    return False


WRITERS = {"csv": write_csv, "summary": write_summary, "delays": write_delays}


def read_lines(capture: str) -> list[Line]:
    """The text of reader.py, without its last line."""
    reader = pathlib.Path(__file__).with_name("reader.py")
    text = subprocess.run([sys.executable, str(reader), capture, "--more"], capture_output=True, text=True, check=True).stdout
    return [Line(line) for line in text.splitlines()[:-1]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("output", choices=WRITERS)
    parser.add_argument("capture")
    parser.add_argument("-R", type=int, default=1, help="delay of RX1 in seconds")
    parser.add_argument("-m", default="42.5", help="lead time of the gateway in milliseconds")
    args = parser.parse_args()
    capture = Capture(read_lines(args.capture), args.R * 1_000_000)
    WRITERS[args.output](capture, int(fractions.Fraction(args.m) * 1000))


if __name__ == "__main__":
    main()
