#!/usr/bin/env python3
"""refsim.py - small reference gateway for the DownlinkScope bench.

It simulates ABP Class A devices and one gateway that speaks the Semtech UDP
protocol, version 2. It has two uses:
  - it makes the first captures, before the simulator in C exists;
  - it is a second, independent implementation to check that simulator.

The rules of the gateway follow sx1302_hal 2.1.0:
  - jit_enqueue(): an order is refused with TOO_LATE when its lead time is
    42 500 us or less, and with TOO_EARLY when it is in the past (unsigned
    32-bit difference);
  - thread_jit(): an order that was accepted is dropped without a message to
    the server if the radio still transmits another frame.
Not simulated: the collision test between two orders in the queue, the duty
cycle and the radio channel.

Each uplink gives one line in the log: RX1, RX2, LOST (each order refused) or
NO_ORDER (no order received). The column radio_busy is 1 if the accepted
order was dropped by the second rule. The packet log (--packets) has one line
for each datagram that the gateway sent or received.

Requirements: pip install -r bench/requirements.lock
"""

import argparse
import base64
import csv
import json
import math
import pathlib
import random
import select
import socket
import struct
import sys
import time
from collections.abc import Callable

from cryptography.hazmat.primitives.ciphers import algorithms
from cryptography.hazmat.primitives.cmac import CMAC

from airtime import airtime_us

NAMES = ["PUSH_DATA", "PUSH_ACK", "PULL_DATA", "PULL_RESP", "PULL_ACK", "TX_ACK"]
PUSH_DATA, PUSH_ACK, PULL_DATA, PULL_RESP, PULL_ACK, TX_ACK = range(6)
MAX_ADVANCE_US = 4 * 128 * 10**6
PULL_PERIOD_S = 10.0
FIELDS = ["dev_addr", "f_cnt", "tmst", "result", "error_rx1", "error_rx2", "lead_us_rx1", "lead_us_rx2", "radio_busy"]


def tmst_now() -> int:
    return (time.monotonic_ns() // 1000) & 0xFFFFFFFF


def cmac(key: bytes, data: bytes) -> bytes:
    mac = CMAC(algorithms.AES(key))
    mac.update(data)
    return mac.finalize()


def confirmed_uplink(dev_addr: bytes, key: bytes, f_cnt: int) -> bytes:
    """LoRaWAN 1.0 confirmed uplink. dev_addr is little-endian, as on air."""
    message = b"\x80" + dev_addr + b"\x00" + struct.pack("<H", f_cnt & 0xFFFF) + b"\x01" + random.randbytes(8)
    block = b"\x49" + bytes(5) + dev_addr + struct.pack("<I", f_cnt) + b"\x00" + bytes([len(message)])
    return message + cmac(key, block + message)[:4]


class Gateway:
    def __init__(self, args: argparse.Namespace) -> None:
        self.packets: list[tuple] = []  # the lines of the packet log
        self.eui = bytes.fromhex(args.gateway_eui)
        self.min_lead_us = args.min_lead_us
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.connect((args.server, args.port))
        self.uplinks: dict[int, dict] = {}
        self.planned: list[tuple[float, float, float, dict]] = []  # check time, start, end, uplink
        self.radio_end = 0.0
        self.next_pull = 0.0
        self.connected = False
        self.last_pull_answered = False
        self.last_pull = b""

    def note(self, direction: str, data: bytes) -> None:
        """One line of the packet log. The time is the clock of the captures."""
        name = NAMES[data[3]] if len(data) >= 4 and data[3] < len(NAMES) else "UNKNOWN"
        self.packets.append((time.time_ns() // 1000, direction, name, data[1:3].hex(), len(data)))

    def send(self, kind: int, body: bytes = b"", token: bytes | None = None) -> None:
        data = b"\x02" + (token or random.randbytes(2)) + bytes([kind]) + self.eui + body
        self.note("sent", data)
        self.sock.send(data)

    def pull(self) -> None:
        """PULL_DATA: each second until the first answer, then each 10 seconds."""
        self.last_pull = random.randbytes(2)
        self.last_pull_answered = False
        self.send(PULL_DATA, token=self.last_pull)
        self.next_pull = time.monotonic() + (PULL_PERIOD_S if self.connected else 1.0)

    def uplink(self, device: dict, f_cnt: int) -> None:
        dev_addr = bytes.fromhex(device["dev_addr"])[::-1]
        frame = confirmed_uplink(dev_addr, bytes.fromhex(device["nwk_s_key"]), f_cnt)
        tmst = tmst_now()
        row = dict.fromkeys(FIELDS, "") | {"dev_addr": device["dev_addr"], "f_cnt": f_cnt, "tmst": tmst}
        self.uplinks[tmst] = row | {"result": "NO_ORDER", "radio_busy": 0}
        rxpk = {
            "tmst": tmst, "freq": 868.1, "chan": 0, "rfch": 0, "stat": 1, "modu": "LORA", "datr": "SF7BW125",
            "codr": "4/5", "rssi": -60, "lsnr": 8.0, "size": len(frame), "data": base64.b64encode(frame).decode(),
        }  # fmt: skip
        self.send(PUSH_DATA, json.dumps({"rxpk": [rxpk]}).encode())

    def order(self, token: bytes, body: bytes) -> None:
        txpk = json.loads(body)["txpk"]
        now = tmst_now()
        lead = (txpk["tmst"] - now) & 0xFFFFFFFF
        error = "TOO_LATE" if lead <= self.min_lead_us else "TOO_EARLY" if lead > MAX_ADVANCE_US else "NONE"
        # The original gateway puts no JSON text in the answer to an accepted order.
        self.send(TX_ACK, b"" if error == "NONE" else json.dumps({"txpk_ack": {"error": error}}).encode(), token)
        for window, offset in (("rx1", 10**6), ("rx2", 2 * 10**6)):
            row = self.uplinks.get((txpk["tmst"] - offset) & 0xFFFFFFFF)
            if row is None:
                continue
            row[f"error_{window}"] = error
            row[f"lead_us_{window}"] = lead - 2**32 if lead >= 2**31 else lead
            row["result"] = window.upper() if error == "NONE" else "LOST"
            if error == "NONE":
                start = time.monotonic() + lead / 1e6
                self.planned.append((start - 0.035, start, start + airtime_us(txpk) / 1e6, row))

    def run(self, seconds: float, done: Callable[[], bool] = lambda: False) -> None:
        """Work until the time is over, or until done() is true."""
        end = time.monotonic() + seconds
        while (now := time.monotonic()) < end and not done():
            if now >= self.next_pull:
                self.pull()
            for item in sorted((p for p in self.planned if p[0] <= now), key=lambda p: p[:3]):
                self.planned.remove(item)
                if now < self.radio_end:
                    item[3]["radio_busy"] = 1
                else:
                    self.radio_end = item[2]
            wake = min([end, self.next_pull] + [p[0] for p in self.planned])
            if select.select([self.sock], [], [], max(0.0, wake - time.monotonic()))[0]:
                data = self.sock.recv(65535)
                self.note("received", data)
                if len(data) >= 4 and data[0] == 2 and data[3] == PULL_RESP:
                    self.order(data[1:3], data[4:])
                elif len(data) >= 4 and data[3] == PULL_ACK:
                    self.connected = True
                    self.last_pull_answered = self.last_pull_answered or data[1:3] == self.last_pull

    def finish(self, drain: float) -> None:
        """Wait for the last windows. Then one PULL_DATA is the last datagram that is sent.

        Its answer comes one round trip later, and a capture can contain it. So wait
        for it, drain seconds at the most: the packet log must contain it too.
        """
        self.run(drain)
        self.pull()
        self.next_pull = math.inf
        self.run(drain, lambda: self.last_pull_answered)
        self.run(0.3)


def main() -> int:
    bench = pathlib.Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="Reference gateway of the DownlinkScope bench")
    parser.add_argument("--server", default="10.10.2.2")
    parser.add_argument("--port", type=int, default=1700)
    parser.add_argument("--gateway-eui", default="d15c000000000001")
    parser.add_argument("--devices-file", type=pathlib.Path, default=bench / "devices.csv")
    parser.add_argument("--count", type=int, default=5, help="number of uplinks (default: 5)")
    parser.add_argument("--gap", type=float, default=1.2, help="seconds between two uplinks (default: 1.2)")
    parser.add_argument("--min-lead-us", type=int, default=42500, help="42500: sx1302_hal, 32500: packet_forwarder")
    parser.add_argument("--first-fcnt", type=int, default=0)
    parser.add_argument("--devices", type=int, help="use only the first DEVICES devices of the table")
    parser.add_argument("--drain", type=float, default=4.0, help="seconds after the last uplink (default: 4)")
    parser.add_argument("--log", type=pathlib.Path, help="CSV log (default: standard output)")
    parser.add_argument("--packets", type=pathlib.Path, help="CSV log of all the datagrams, sent and received")
    args = parser.parse_args()

    with args.devices_file.open(newline="", encoding="ascii") as handle:
        devices = list(csv.DictReader(handle))
    if args.devices is not None:
        if not 1 <= args.devices <= len(devices):
            parser.error(f"--devices: the table has {len(devices)} devices")
        devices = devices[: args.devices]
    if len(devices) * args.gap < 2.5 and args.count > len(devices):
        print(f"warning: a device sends again before its RX2 window ends ({len(devices)} devices)", file=sys.stderr)

    gateway = Gateway(args)
    try:
        gateway.run(10.0, lambda: gateway.connected)
        gateway.next_pull = time.monotonic() + PULL_PERIOD_S
        if not gateway.connected:
            print("error: no PULL_ACK from the server", file=sys.stderr)
            return 1
        for index in range(args.count):
            gateway.uplink(devices[index % len(devices)], args.first_fcnt + index // len(devices))
            gateway.run(args.gap)
        gateway.finish(args.drain)
    except OSError as exc:
        print(f"error: network: {exc}", file=sys.stderr)
        return 1

    rows = list(gateway.uplinks.values())
    output = args.log.open("w", newline="", encoding="ascii") if args.log else sys.stdout
    writer = csv.DictWriter(output, FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    if args.log:
        output.close()
    if args.packets:
        with args.packets.open("w", newline="", encoding="ascii") as handle:
            lines = csv.writer(handle, lineterminator="\n")
            lines.writerow(["time_us", "direction", "type", "token", "bytes"])
            lines.writerows(gateway.packets)
    counts = {name: sum(row["result"] == name for row in rows) for name in ("RX1", "RX2", "LOST", "NO_ORDER")}
    print(f"{counts}, radio busy: {sum(row['radio_busy'] for row in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
