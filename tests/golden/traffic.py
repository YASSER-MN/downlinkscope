#!/usr/bin/env python3
"""traffic.py - random traffic between one gateway and one server, with the truth.

The simulation knows for each uplink which orders belong to it, and what the
gateway did with them. So the result of a program can be compared with the
truth, and not only with a second program. It makes the difficult cases on
purpose: lost and doubled packets, equal tokens, orders in the wrong time, a
counter that returns to zero, long pauses, a busy radio, other traffic.
"""

import base64
import dataclasses
import heapq
import itertools
import random

import make_samples as samples

COUNTER = 2**32
CODES = ["COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED", "=1+1,\"x\"", "too late"]


@dataclasses.dataclass
class Truth:
    """What really happened to one uplink."""

    address: int
    counter: int
    tmst: int
    is_confirmed: bool
    time_us: int
    orders: list = dataclasses.field(default_factory=list)  # (window, accepted, start, end of the radio check)

    def result(self) -> str:
        for window in (1, 2):
            if any(order["window"] == window and order["accepted"] for order in self.orders):
                return f"RX{window}"
        return "LOST" if self.orders else "NO_ORDER"


def frame(kind: int, address: int, counter: int, size: int, ack: bool = False) -> dict:
    """The JSON fields of a LoRaWAN data frame. The content after the header is not important."""
    data = bytes([kind << 5]) + address.to_bytes(4, "little") + bytes([0x20 if ack else 0]) + (counter & 0xFFFF).to_bytes(2, "little")
    data += b"\x01" * (size - len(data))
    return {"size": size, "data": base64.b64encode(data).decode()}


def time_on_air_us(factor: int, size: int) -> int:
    """125 kHz, coding rate 4/5, with a CRC."""
    low = 2 if factor >= 11 else 0
    symbols = -(-max(0, 8 * size - 4 * factor + 44) // (4 * (factor - low))) * 5
    return (4 * (16 + symbols) + 17) * 8 * 2**factor // 4


class Simulation:
    def __init__(self, rng: random.Random, uplinks: int, delay_s: int, lead_us: int) -> None:
        self.rng, self.delay_us, self.lead_us = rng, delay_s * 1_000_000, lead_us
        self.start = rng.choice([0, COUNTER - 5_000_000, rng.randrange(COUNTER)])  # counter at the time 0
        self.one_way_us = rng.choice([0, 50_000, 200_000, 290_000, 310_000, 400_000, 420_000, 700_000, 1_100_000])
        self.loss = rng.choice([0, 0, 0.05, 0.2])
        self.tokens = rng.choice([3, 50, 60000])
        self.silent = itertools.count(65535, -1)  # tokens of the orders that the gateway does not answer
        self.events: list = []
        self.order_of_events = itertools.count()
        self.captured: list[tuple[int, bytes, bool]] = []
        self.truth: list[Truth] = []
        self.accepted: list[dict] = []
        self.gateway_free_us = 0
        time_us = 0
        for number in range(uplinks):
            time_us += rng.choice([1_000, 200_000, 1_200_000, 3_000_000]) + rng.randrange(1000)
            if rng.random() < 0.01:
                time_us += rng.randrange(20, 90) * 60_000_000  # a long pause: the counter returns to zero after 71.6 minutes
            self.at(time_us, self.uplink, number)
        while self.events:
            time_us, _, action, values = heapq.heappop(self.events)
            action(time_us, *values)
        self.radio()

    def at(self, time_us: int, action, *values) -> None:
        heapq.heappush(self.events, (time_us, next(self.order_of_events), action, values))

    def counter(self, time_us: int) -> int:
        return (self.start + time_us) % COUNTER

    def travel_us(self) -> int:
        return self.one_way_us + self.rng.randrange(200, 5000)

    def is_lost(self) -> bool:
        return self.rng.random() < self.loss

    def capture(self, time_us: int, message: bytes, to_server: bool) -> None:
        self.captured.append((time_us, message, to_server))

    def uplink(self, time_us: int, number: int) -> None:
        rng = self.rng
        address, is_confirmed = 0x00D15000 + rng.randrange(6), rng.random() < 0.8
        truth = Truth(address, number, self.counter(time_us), is_confirmed, time_us)
        factor = rng.choice([7, 7, 7, 9, 12])
        packet = {"tmst": truth.tmst, "freq": 868.1, "stat": 1, "modu": "LORA", "datr": f"SF{factor}BW125", "codr": "4/5",
                  **frame(4 if is_confirmed else 2, address, number, rng.randrange(12, 40))}
        packets = [packet]
        if rng.random() < 0.05:  # other packets that the gateway received
            packets.insert(rng.randrange(2), rng.choice([packet | {"stat": -1}, packet | {"tmst": self.counter(time_us + 7), **frame(0, 1, 1, 23)}]))
        self.truth.append(truth)
        seen_us = time_us + rng.randrange(60, 400)
        self.capture(seen_us, samples.semtech(samples.PUSH_DATA, {"rxpk": packets}, token=rng.randrange(65536)), True)
        if not self.is_lost():
            self.at(seen_us + self.travel_us() + rng.randrange(300_000, 330_000), self.answer, truth, factor)

    def answer(self, time_us: int, truth: Truth, factor: int) -> None:
        """The server sends an order for RX1, or directly for RX2."""
        if truth.is_confirmed or self.rng.random() < 0.2:
            window = 1 if self.rng.random() < 0.95 else 2
            # Nobody can link the answers if an order without an answer and the next order have the same token.
            is_silent = self.rng.random() < 0.01
            self.send(time_us, truth, window, factor, next(self.silent) if is_silent else self.rng.randrange(self.tokens))

    def send(self, time_us: int, truth: Truth, window: int, factor: int, token: int) -> None:
        copies = 2 if self.rng.random() < 0.02 else 1
        arrival_us = time_us + self.travel_us()
        for copy in range(copies):
            if not self.is_lost():
                self.at(arrival_us + 30 * copy, self.order, truth, window, factor, token)

    def order(self, time_us: int, truth: Truth, window: int, factor: int, token: int) -> None:
        """An order arrives at the gateway."""
        rng = self.rng
        if window == 2:
            factor = 12
        size = rng.choice([12, 12, 31, 60])
        start_us = truth.time_us + self.delay_us + (window - 1) * 1_000_000
        packet = {"imme": False, "tmst": self.counter(start_us), "freq": 868.1 if window == 1 else 869.525, "modu": "LORA",
                  "datr": f"SF{factor}BW125", "codr": "4/5", **frame(3, truth.address, truth.counter, size, ack=True)}
        self.capture(time_us, samples.semtech(samples.PULL_RESP, {"txpk": packet}, token=token), False)
        self.gateway_free_us = max(self.gateway_free_us, time_us) + rng.randrange(60, 300)
        decision_us = self.gateway_free_us
        lead_us = start_us - decision_us
        code = "NONE" if lead_us > self.lead_us else "TOO_LATE" if lead_us >= 0 else "TOO_EARLY"
        if code == "NONE" and rng.random() < 0.05:
            code = rng.choice(CODES)
        body: bytes | dict = {"txpk_ack": {"error": code}}
        if code == "NONE":
            body = rng.choice([body, b"", {"txpk_ack": {"warn": "TX_POWER", "value": 14}}])
        order = {"window": window, "accepted": code == "NONE", "start_us": start_us, "code": code, "answered": True,
                 "end_us": start_us + time_on_air_us(factor, size), "number": len(self.captured), "busy": False,
                 "arrival_us": time_us, "truth": truth}
        truth.orders.append(order)
        if token > 60000:  # an order with a format error: no TX_ACK (F11)
            order |= {"accepted": False, "answered": False}
            return
        self.capture(decision_us, samples.semtech(samples.TX_ACK, body, token=token), True)
        if order["accepted"]:
            self.accepted.append(order)
        elif window == 1 and not self.is_lost():
            self.at(decision_us + self.travel_us() + self.travel_us(), self.send_again, truth, factor, token)

    def send_again(self, time_us: int, truth: Truth, factor: int, token: int) -> None:
        """The server got the refusal and sends the order for RX2 with the same token (F3)."""
        if not self.is_lost():
            self.at(time_us, self.order, truth, 2, factor, token)

    def radio(self) -> None:
        end_us = None
        for order in sorted(self.accepted, key=lambda order: (order["start_us"], order["number"])):
            order["gap_us"] = None if end_us is None else order["start_us"] - 35_000 - end_us
            order["busy"] = end_us is not None and order["gap_us"] < 0
            if not order["busy"]:
                end_us = order["end_us"]

    def frames(self) -> list[tuple[int, bytes, int]]:
        """(time in microseconds, frame, length) of each packet, in the order of the capture."""
        result = []
        for time_us, message, to_server in sorted(self.captured, key=lambda item: item[0]):
            data = samples.link_header(samples.ETHERNET, 0x0800) + samples.ipv4(message, to_server)
            result.append((time_us, data, len(data)))
        return result
