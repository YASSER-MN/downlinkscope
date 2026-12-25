#!/usr/bin/env python3
"""refsim.py - the simulated gateway and the simulated devices of the DownlinkScope bench.

It simulates ABP Class A devices and one gateway that speaks the Semtech UDP
protocol, version 2. Its log is the first truth that the tool is compared with.

The gateway does not decide itself if an order is accepted: the original queue of
sx1302_hal 2.1.0 does it (semtech_queue.py, 'make bench-lib'). The rule in words is
calculated too: TOO_LATE for a lead time of 42 500 us or less, TOO_EARLY for an order
in the past (unsigned 32-bit difference). If the two differ, the program stops. Only
a collision with another order, or a full queue, has no equivalent in the rule.

The rest of thread_jit() of lora_pkt_fwd.c is in the class Radio. Each 10 ms, the
gateway takes the next order if it starts in less than 40 ms. An accepted order has
one of four ends, and the server learns none of them:
  SENT         the radio transmits it
  EMITTING     dropped, because the radio still transmits another frame
  OVERWRITTEN  another order replaced it in the radio before its start
  MISSED       nobody took it before its start. This is an error of this program
Not simulated: the duty cycle, the radio channel, and the wait of the original program for the
PUSH_ACK (F27 of the specification): there, a frame that arrives during this wait goes to the server
up to 100 ms later, perhaps with another one in the same datagram.

Each uplink gives one line in the log: RX1, RX2, LOST (each order refused) or
NO_ORDER (no order received). The column radio has the end of the accepted order,
radio_busy is 1 for EMITTING, and airtime_us is its time on air. The packet log
(--packets) has one line for each datagram that the gateway sent or received. The
original code writes a text for each refusal: it goes to the file of --queue-log, or
to the standard error output.

With --half-duplex, a gateway receives nothing while its radio transmits, as a real one. An uplink that
is on air at the same time as an order gives one line NOT_RECEIVED in the log, and no datagram.

With --stat, a gateway sends its report each 30 s. An order that comes after the last report is in no
report. With --repeat, a device sends the same frame again, with the same counter.

With --second-gateway, two gateways receive each frame at the same moment. Each one has its own
address, counter, queue and radio. The two logs then have one line for each copy, and one more
column, gateway.

Requirements: pip install -r bench/requirements.lock
"""

import argparse
import base64
import csv
import dataclasses
import datetime
import json
import math
import os
import pathlib
import random
import re
import select
import socket
import struct
import sys
import time
from collections.abc import Callable

from airtime import airtime_us
from semtech_queue import LOOK_PERIOD_US, SemtechQueue

NAMES = ["PUSH_DATA", "PUSH_ACK", "PULL_DATA", "PULL_RESP", "PULL_ACK", "TX_ACK"]
PUSH_DATA, PUSH_ACK, PULL_DATA, PULL_RESP, PULL_ACK, TX_ACK = range(6)
QUEUE_LEAD_US = 42_500  # the constants of jitqueue.c: 1.5 ms + 1 ms + 40 ms
MAX_ADVANCE_US = 4 * 128 * 10**6
PULL_PERIOD_S = 10.0
STAT_PERIOD_S = 30.0
PUSH_ACK_WAIT_S = 0.1  # the original gateway waits two times 50 ms for the answer (F27)
SPACING_S = 10.0  # smallest time between two uplinks of one device, with --duration
US_PER_S = 10**6
# Counter of the second gateway minus that of the first one. Far from each delay R, so that an order can
# never look like an order for the other gateway.
SECOND_COUNTER_US = 1_234_567_890
FIELDS = [
    "dev_addr", "f_cnt", "tmst", "result", "error_rx1", "error_rx2", "lead_us_rx1", "lead_us_rx2", "radio_busy", "radio",
    "airtime_us",
]  # fmt: skip


def clock_us() -> int:
    """The clock of the gateway. It never returns to 0: its last 32 bits are the counter tmst."""
    return time.monotonic_ns() // 1000


def cmac(key: bytes, data: bytes) -> bytes:
    # Imported here, because the tests of the other parts have only the standard library.
    from cryptography.hazmat.primitives.ciphers import algorithms
    from cryptography.hazmat.primitives.cmac import CMAC

    mac = CMAC(algorithms.AES(key))
    mac.update(data)
    return mac.finalize()


def confirmed_uplink(dev_addr: bytes, key: bytes, f_cnt: int) -> bytes:
    """LoRaWAN 1.0 confirmed uplink. dev_addr is little-endian, as on air."""
    message = b"\x80" + dev_addr + b"\x00" + struct.pack("<H", f_cnt & 0xFFFF) + b"\x01" + random.randbytes(8)
    block = b"\x49" + bytes(5) + dev_addr + struct.pack("<I", f_cnt) + b"\x00" + bytes([len(message)])
    return message + cmac(key, block + message)[:4]


def uplink_times(devices: int, duration_s: int, period_s: int, generator: random.Random) -> list[tuple[int, int]]:
    """(time in us, number of the device), sorted. Each device sends one time in each period, at a
    random time, and two uplinks of one device are 10 s apart or more. This is the traffic of load.py."""
    if period_s <= SPACING_S or duration_s < period_s or duration_s % period_s:
        raise ValueError(f"the period must be more than {SPACING_S:.0f} s, and the duration a multiple of it")
    times = []
    for device in range(devices):
        last = -SPACING_S
        for period in range(duration_s // period_s):
            while (moment := (period + generator.random()) * period_s) - last < SPACING_S:
                pass
            last = moment
            times.append((round(moment * US_PER_S), device))
    return sorted(times)


class Radio:
    """The queue and the radio of the gateway, without a clock and without a socket.

    All the times are the clock of the gateway in us. They never return to 0: only the
    original queue gets their last 32 bits. row is the line of the log of an uplink.
    """

    def __init__(self, min_lead_us: int, queue: SemtechQueue | None = None) -> None:
        self.min_lead_us = min_lead_us
        # The older gateway (packet_forwarder) has the same code with 30 ms and not 40 ms, so
        # m is 32.5 ms. jitqueue.c has no parameter for it, but it uses the time only in the
        # difference "start - now". "start - (now - 10 ms) <= 42.5 ms" is the same condition as
        # "start - now <= 32.5 ms", and the look 40 ms before becomes one 30 ms before.
        # Two limits: (1) an order whose start is over by 10 ms or less would look like one that
        # is only late. The older gateway says TOO_EARLY, so such an order gets the real time.
        # (2) The distance of a collision does not depend on the time: it stays 83.5 ms for two
        # acknowledgements at SF7, and the older gateway has 73.5 ms.
        self.shift_us = QUEUE_LEAD_US - min_lead_us
        self.queue = queue or SemtechQueue()
        self.waiting: list[tuple[int, int, dict]] = []  # start, end, row of the orders in the queue
        self.frame: tuple[int, int, dict] = (0, 0, {})  # the last one that the radio got
        # The one before. The radio gets a frame up to 40 ms before its start, and an uplink that ends now
        # can have met the frame before this one. A third one is too old: two starts are 83.5 ms apart or more.
        self.frame_before = self.frame
        self.planned_look = 0
        self.taken = 0  # frames that the radio got, also those that another one replaced: txnb of the report

    def order(self, now: int, txpk: dict, row: dict) -> tuple[str, int]:
        """An order from the server: the text for the TX_ACK, and the lead time. NONE: accepted."""
        self.looks(now)
        found = re.fullmatch(r"SF([7-9]|1[0-2])BW125", str(txpk["datr"]))
        if not found or txpk["modu"] != "LORA" or txpk["codr"] != "4/5":
            raise ValueError(f"the queue of the bench knows only LoRa, 125 kHz, 4/5: {txpk}")
        unsigned = (txpk["tmst"] - now) % 2**32
        lead = unsigned - 2**32 if unsigned >= 2**31 else unsigned
        rule = "TOO_LATE" if unsigned <= self.min_lead_us else "TOO_EARLY" if unsigned > MAX_ADVANCE_US else "NONE"
        time_of_queue = now - self.shift_us if lead >= 0 else now
        crc = txpk.get("ncrc") is not True
        answer = self.queue.order(time_of_queue, txpk["tmst"], int(found[1]), txpk["size"], crc)
        if answer not in (rule, "COLLISION_PACKET"):
            raise ValueError(f"the original queue says {answer} and the rule {rule}: lead {lead} us, {txpk}")
        if answer == "NONE":
            if not self.waiting:
                self.planned_look = (now // LOOK_PERIOD_US + 1) * LOOK_PERIOD_US
            self.waiting.append((now + lead, now + lead + airtime_us(txpk), row))
        return answer, lead

    def transmits(self, begin: int, end: int) -> bool:
        """Is a frame of this radio on air at a moment between begin and end? end: not later than the last look."""
        return any(start < end and begin < stop for start, stop, _ in (self.frame_before, self.frame))

    def next_look(self) -> int | None:
        """thread_jit() looks at the queue each 10 ms. If the queue is empty, a look changes nothing."""
        return self.planned_look if self.waiting else None

    def looks(self, now: int) -> None:
        """All the looks up to now that are not done. Each one uses its planned time, so a late look
        changes no result. A pause before an order is different: the order gets a smaller lead time.
        The columns lead_min_us and lead_50_us of the campaign show it."""
        while self.waiting and self.planned_look <= now:
            self.look(self.planned_look)
            self.planned_look += LOOK_PERIOD_US

    def look(self, now: int) -> None:
        taken = self.queue.take(now - self.shift_us)
        for item in [item for item in self.waiting if item[0] % 2**32 == taken]:
            self.waiting.remove(item)
            start, _, row = item
            if start < now:
                row["radio"] = "MISSED"
            elif self.frame[0] <= now < self.frame[1]:
                row |= {"radio": "EMITTING", "radio_busy": 1}
            else:
                if now < self.frame[0]:
                    self.frame[2]["radio"] = "OVERWRITTEN"
                else:
                    self.frame_before = self.frame
                row["radio"] = "SENT"
                self.frame = item
                self.taken += 1
        # The queue dropped each order whose start is over.
        for item in [item for item in self.waiting if item[0] < now - self.shift_us]:
            self.waiting.remove(item)
            item[2]["radio"] = "MISSED"


@dataclasses.dataclass
class Logs:
    """One line for each copy of an uplink, and one for each datagram. The gateways write into the same logs."""

    rows: list[dict] = dataclasses.field(default_factory=list)
    packets: list[tuple] = dataclasses.field(default_factory=list)


class Gateway:
    """One gateway: its socket, its counter, its radio and its PULL_DATA. The function run() serves it."""

    def __init__(self, args: argparse.Namespace, logs: Logs | None = None, eui: str | None = None, source: str | None = None,
                 counter_us: int = 0, signal: float = 8.0) -> None:  # fmt: skip
        """source: its address, if it is not the first one of the computer. counter_us: its counter minus
        clock_us(). signal: signal-to-noise ratio of the uplinks, in dB."""
        self.logs = logs or Logs()
        self.eui = bytes.fromhex(eui or args.gateway_eui)
        self.counter_us = counter_us
        self.signal = signal
        self.half_duplex = getattr(args, "half_duplex", False)
        self.radio = Radio(args.min_lead_us)
        self.rx1_delay = args.rx1_delay
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if source is not None:
            self.sock.bind((source, 0))
        self.sock.connect((args.server, args.port))
        self.uplinks: dict[int, dict] = {}
        self.next_pull = 0.0
        self.connected = False
        self.last_pull_answered = False
        self.last_pull = b""
        # Counts since the last report, and the PUSH_DATA that wait for their answer: token, time.
        self.next_stat = time.monotonic() + STAT_PERIOD_S if getattr(args, "stat", False) else math.inf
        self.received = self.orders = self.reported_frames = 0
        self.waiting: dict[bytes, float] = {}
        self.answered: list[bool] = []

    def clock_us(self) -> int:
        """The counter of this gateway. Only its last 32 bits go to the server."""
        return clock_us() + self.counter_us

    def note(self, direction: str, data: bytes) -> None:
        """One line of the packet log. The time is the clock of the captures."""
        name = NAMES[data[3]] if len(data) >= 4 and data[3] < len(NAMES) else "UNKNOWN"
        self.logs.packets.append((time.time_ns() // 1000, direction, name, data[1:3].hex(), len(data), self.eui.hex()))

    def send(self, kind: int, body: bytes = b"", token: bytes | None = None) -> None:
        data = b"\x02" + (token or random.randbytes(2)) + bytes([kind]) + self.eui + body
        if kind == PUSH_DATA:
            self.waiting[data[1:3]] = time.monotonic()
        self.note("sent", data)
        self.sock.send(data)

    def pull(self) -> None:
        """PULL_DATA: each second until the first answer, then each 10 seconds."""
        self.last_pull = random.randbytes(2)
        self.last_pull_answered = False
        self.send(PULL_DATA, token=self.last_pull)
        self.next_pull = time.monotonic() + (PULL_PERIOD_S if self.connected else 1.0)

    def stat(self) -> None:
        """The report of lora_pkt_fwd.c, in its own datagram: the original adds it to an uplink that is ready.
        A PUSH_DATA whose wait is not over counts in the next report."""
        now = time.monotonic()
        self.answered += [False for sent in self.waiting.values() if now - sent > PUSH_ACK_WAIT_S]
        self.waiting = {token: sent for token, sent in self.waiting.items() if now - sent <= PUSH_ACK_WAIT_S}
        report = {
            "time": f"{datetime.datetime.fromtimestamp(time.time_ns() // 10**9, datetime.UTC):%Y-%m-%d %H:%M:%S} GMT",
            "rxnb": self.received, "rxok": self.received, "rxfw": self.received,
            "ackr": round(100 * sum(self.answered) / len(self.answered), 1) if self.answered else 0.0,
            "dwnb": self.orders, "txnb": self.radio.taken - self.reported_frames,
        }  # fmt: skip
        self.received = self.orders = 0
        self.reported_frames = self.radio.taken
        self.answered = []
        self.next_stat += STAT_PERIOD_S
        self.send(PUSH_DATA, json.dumps({"stat": report}).encode())

    def uplink(self, frame: bytes, device: dict, f_cnt: int, moment: int) -> None:
        """The end of a frame arrives at this gateway. moment: from clock_us()."""
        now = moment + self.counter_us
        tmst = now % 2**32
        row = dict.fromkeys(FIELDS, "") | {"dev_addr": device["dev_addr"], "f_cnt": f_cnt, "tmst": tmst}
        row |= {"result": "NO_ORDER", "radio_busy": 0, "gateway": self.eui.hex()}
        self.logs.rows.append(row)
        if self.half_duplex:
            self.radio.looks(now)
            airtime = airtime_us({"modu": "LORA", "datr": "SF7BW125", "codr": "4/5", "size": len(frame)})
            if self.radio.transmits(now - airtime, now):
                row["result"] = "NOT_RECEIVED"
                return
        self.uplinks[tmst] = row
        self.received += 1
        rxpk = {
            "tmst": tmst, "freq": 868.1, "chan": 0, "rfch": 0, "stat": 1, "modu": "LORA", "datr": "SF7BW125",
            "codr": "4/5", "rssi": -60, "lsnr": self.signal, "size": len(frame), "data": base64.b64encode(frame).decode(),
        }  # fmt: skip
        self.send(PUSH_DATA, json.dumps({"rxpk": [rxpk]}).encode())

    def order(self, token: bytes, body: bytes) -> None:
        txpk = json.loads(body)["txpk"]
        self.orders += 1
        now = self.clock_us()
        window, row = "", {}  # an order that belongs to no uplink is also transmitted
        for name, delay in (("rx1", self.rx1_delay), ("rx2", self.rx1_delay + 1)):
            uplink = self.uplinks.get((txpk["tmst"] - delay * US_PER_S) % 2**32)
            if uplink is not None:
                window, row = name, uplink
        error, lead = self.radio.order(now, txpk, row)
        # The original gateway puts no JSON text in the answer to an accepted order.
        self.send(TX_ACK, b"" if error == "NONE" else json.dumps({"txpk_ack": {"error": error}}).encode(), token)
        if window:
            row[f"error_{window}"] = error
            row[f"lead_us_{window}"] = lead
            row["result"] = window.upper() if error == "NONE" else "LOST"
            row["airtime_us"] = airtime_us(txpk) if error == "NONE" else ""

    def work(self) -> float:
        """Do all that is due now. The result: the time of the next work, for time.monotonic()."""
        if time.monotonic() >= self.next_pull:
            self.pull()
        self.radio.looks(self.clock_us())
        if time.monotonic() >= self.next_stat:
            self.stat()
        look = self.radio.next_look()
        return min(self.next_pull, self.next_stat, math.inf if look is None else (look - self.counter_us) / US_PER_S)

    def receive(self) -> None:
        """One datagram that is ready."""
        data = self.sock.recv(65535)
        self.note("received", data)
        if len(data) >= 4 and data[0] == 2 and data[3] == PULL_RESP:
            self.order(data[1:3], data[4:])
        elif len(data) >= 4 and data[3] == PUSH_ACK:
            sent = self.waiting.pop(data[1:3], None)
            if sent is not None:
                self.answered.append(time.monotonic() - sent <= PUSH_ACK_WAIT_S)
        elif len(data) >= 4 and data[3] == PULL_ACK:
            self.connected = True
            self.last_pull_answered = self.last_pull_answered or data[1:3] == self.last_pull


def run(gateways: list[Gateway], seconds: float, done: Callable[[], bool] = lambda: False) -> None:
    """Work until the time is over, or until done() is true."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and not done():
        wake = min(end, *(gateway.work() for gateway in gateways))
        ready = select.select([gateway.sock for gateway in gateways], [], [], max(0.0, wake - time.monotonic()))[0]
        for gateway in gateways:
            if gateway.sock in ready:
                gateway.receive()


def uplink_frame(device: dict, f_cnt: int) -> bytes:
    return confirmed_uplink(bytes.fromhex(device["dev_addr"])[::-1], bytes.fromhex(device["nwk_s_key"]), f_cnt)


def transmit(gateways: list[Gateway], frame: bytes, device: dict, f_cnt: int) -> None:
    """A device sends one frame. All the gateways receive the end of it at the same moment."""
    moment = clock_us()
    while any((moment + gateway.counter_us) % 2**32 in gateway.uplinks for gateway in gateways):  # it identifies the uplink
        moment = clock_us()
    for gateway in gateways:
        gateway.uplink(frame, device, f_cnt, moment)


def send_at(gateways: list[Gateway], devices: list[dict], times: list[tuple[int, int]], first_f_cnt: int, repeat: int,
            repeat_after_us: int) -> None:  # fmt: skip
    """times: (time in us, number of the device), sorted. Each frame is sent again repeat times, with the same bytes."""
    f_cnt = [first_f_cnt] * len(devices)
    moments = []  # time, number of the uplink, device, counter
    for number, (moment, device) in enumerate(times):
        moments += [(moment + again * repeat_after_us, number, device, f_cnt[device]) for again in range(repeat + 1)]
        f_cnt[device] += 1
    frames: dict[int, bytes] = {}
    start = clock_us()
    for moment, number, device, counter in sorted(moments):
        run(gateways, (start + moment - clock_us()) / US_PER_S)
        if number not in frames:
            frames[number] = uplink_frame(devices[device], counter)
        transmit(gateways, frames[number], devices[device], counter)


def finish(gateways: list[Gateway], drain: float) -> None:
    """Wait for the last windows. Then one PULL_DATA is the last datagram that each gateway sends.

    Its answer comes one round trip later, and a capture can contain it. So wait
    for it, drain seconds at the most: the packet log must contain it too.
    """
    run(gateways, drain)
    for gateway in gateways:
        gateway.pull()
        gateway.next_pull = gateway.next_stat = math.inf
    run(gateways, drain, lambda: all(gateway.last_pull_answered for gateway in gateways))
    run(gateways, 0.3)


def eui_text(text: str) -> str:
    if not re.fullmatch(r"[0-9a-f]{16}", text):
        raise argparse.ArgumentTypeError("must have 16 hexadecimal characters")
    return text


def two_numbers(text: str) -> tuple[float, float]:
    first, second = (float(part) for part in text.split(","))
    return first, second


def redirect_original_texts(path: pathlib.Path | None):
    """The original code writes on the descriptor 1 of the process. It gets the file of --queue-log or
    the standard error output. The result is the real standard output."""
    output = os.fdopen(os.dup(1), "w", newline="", encoding="ascii")
    if path is None:
        os.dup2(2, 1)
    else:
        with path.open("wb") as handle:
            os.dup2(handle.fileno(), 1)
    return output


def main() -> int:
    bench = pathlib.Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Reference gateway of the DownlinkScope bench")
    parser.add_argument("--server", default="10.10.2.2")
    parser.add_argument("--port", type=int, default=1700)
    parser.add_argument("--gateway-eui", default="d15c000000000001")
    parser.add_argument("--second-gateway", type=eui_text, metavar="EUI", help="a second gateway receives the same frames")
    parser.add_argument("--second-source", default="10.10.1.3", metavar="ADDRESS", help="its address (default: 10.10.1.3)")
    parser.add_argument(
        "--signal", type=two_numbers, metavar="A,B", help="signal-to-noise ratio at the two gateways in dB (default: 8,8). "
        "With a negative value: --signal=-1,8"
    )  # fmt: skip
    parser.add_argument("--stat", action="store_true", help="send the report of the gateway each 30 s")
    parser.add_argument("--half-duplex", action="store_true", help="a gateway receives nothing while it transmits")
    parser.add_argument("--devices-file", type=pathlib.Path, default=bench / "devices.csv")
    traffic = parser.add_mutually_exclusive_group()
    traffic.add_argument("--count", type=int, default=5, help="number of uplinks (default: 5)")
    traffic.add_argument("--duration", type=int, metavar="SECONDS", help="random times: one uplink of each device in each period")
    parser.add_argument("--gap", type=float, default=1.2, help="with --count: seconds between two uplinks (default: 1.2)")
    parser.add_argument("--period", type=int, default=20, metavar="SECONDS", help="with --duration (default: 20)")
    parser.add_argument("--seed", type=int, help="necessary with --duration: the same seed gives the same times")
    parser.add_argument("--repeat", type=int, metavar="N", help="each device ignores the answer and sends the same frame N times more")
    parser.add_argument("--repeat-after", type=float, metavar="S", help="with --repeat: seconds between two of them")
    parser.add_argument("--rx1-delay", type=int, choices=range(1, 16), default=1, metavar="R", help="1 to 15 s (default: 1)")
    parser.add_argument(
        "--min-lead-us", type=int, choices=(42500, 32500), default=42500, help="42500: sx1302_hal, 32500: packet_forwarder"
    )
    parser.add_argument("--first-fcnt", type=int, default=0)
    parser.add_argument("--devices", type=int, help="use only the first DEVICES devices of the table")
    parser.add_argument("--pause", type=float, default=0, help="seconds between the first PULL_ACK and the first uplink (default: 0)")
    parser.add_argument("--drain", type=float, help="seconds after the last uplink (default: R + 3)")
    parser.add_argument("--log", type=pathlib.Path, help="CSV log (default: standard output)")
    parser.add_argument("--packets", type=pathlib.Path, help="CSV log of all the datagrams, sent and received")
    parser.add_argument("--queue-log", type=pathlib.Path, help="texts of the original queue (default: standard error)")
    args = parser.parse_args()
    if (args.duration is None) != (args.seed is None):
        parser.error("--duration and --seed belong together")
    if (args.repeat is None) != (args.repeat_after is None) or (args.repeat and args.duration):
        parser.error("--repeat and --repeat-after belong together, with --count")
    if args.repeat is not None and (args.repeat < 1 or args.repeat_after <= args.rx1_delay + 1):
        parser.error("--repeat: 1 or more, and --repeat-after: after the start of the second window, R + 1 s")
    if args.signal and not args.second_gateway:
        parser.error("--signal needs --second-gateway")
    if args.second_gateway == args.gateway_eui:
        parser.error("the two gateways have the same EUI")

    with args.devices_file.open(newline="", encoding="ascii") as handle:
        devices = list(csv.DictReader(handle))
    if args.devices is not None:
        if not 1 <= args.devices <= len(devices):
            parser.error(f"--devices: the table has {len(devices)} devices")
        devices = devices[: args.devices]
    times = None
    if args.duration is not None:
        try:
            times = uplink_times(len(devices), args.duration, args.period, random.Random(args.seed))
        except ValueError as exc:
            parser.error(str(exc))
    elif args.repeat:
        times = [(round(index * args.gap * US_PER_S), index % len(devices)) for index in range(args.count)]
    elif len(devices) * args.gap < args.rx1_delay + 1.5 and args.count > len(devices):
        print(f"warning: a device sends again before its RX2 window ends ({len(devices)} devices)", file=sys.stderr)

    standard_output = redirect_original_texts(args.queue_log)
    cmac(bytes(16), b"")  # loads the library now, and not at the first uplink
    try:
        logs = Logs()
        signals = args.signal or (8.0, 8.0)
        gateways = [Gateway(args, logs, signal=signals[0])]
        if args.second_gateway:
            gateways.append(Gateway(args, logs, args.second_gateway, args.second_source, SECOND_COUNTER_US, signals[1]))
        run(gateways, 10.0, lambda: all(gateway.connected for gateway in gateways))
        for gateway in gateways:
            gateway.next_pull = time.monotonic() + PULL_PERIOD_S
        if not all(gateway.connected for gateway in gateways):
            print("error: no PULL_ACK from the server", file=sys.stderr)
            return 1
        if args.pause > 0:
            run(gateways, args.pause)
        if times is None:
            for index in range(args.count):
                device, f_cnt = devices[index % len(devices)], args.first_fcnt + index // len(devices)
                transmit(gateways, uplink_frame(device, f_cnt), device, f_cnt)
                run(gateways, args.gap)
        else:
            send_at(gateways, devices, times, args.first_fcnt, args.repeat or 0, round((args.repeat_after or 0) * US_PER_S))
        finish(gateways, args.rx1_delay + 3 if args.drain is None else args.drain)
    except FileNotFoundError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"error: network: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    rows = logs.rows
    gateway_column = ["gateway"] if args.second_gateway else []
    with args.log.open("w", newline="", encoding="ascii") if args.log else standard_output as output:
        writer = csv.DictWriter(output, FIELDS + gateway_column, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    if args.packets:
        with args.packets.open("w", newline="", encoding="ascii") as handle:
            lines = csv.writer(handle, lineterminator="\n")
            columns = ["time_us", "direction", "type", "token", "bytes", *gateway_column]
            lines.writerow(columns)
            lines.writerows(packet[: len(columns)] for packet in logs.packets)
    results = ["RX1", "RX2", "LOST", "NO_ORDER", *(["NOT_RECEIVED"] if args.half_duplex else [])]
    counts = {name: sum(row["result"] == name for row in rows) for name in results}
    ends = {name: sum(row["radio"] == name for row in rows) for name in ("SENT", "EMITTING", "OVERWRITTEN", "MISSED")}
    print(f"{counts}, radio: {ends}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
