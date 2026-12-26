#!/usr/bin/env python3
"""traffic.py - random traffic between one to three gateways and one server, with the truth.

The simulation knows for each uplink which orders belong to it, and what the
gateway did with them. It also knows which uplinks are copies of one
transmission, and which orders the antenna never sent. So the result of a
program can be compared with the truth, and not only with a second program. It
makes the difficult cases on purpose: lost and doubled packets, equal tokens,
orders in the wrong time, a counter that returns to zero, long pauses, a busy
radio, repeated frames, two devices with one address, other traffic.
"""

import base64
import dataclasses
import heapq
import itertools
import random

import make_samples as samples

COUNTER = 2**32
CODES = ["COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER", "GPS_UNLOCKED", "=1+1,\"x\"", "too late"]


class Gateway:
    """One gateway: its counter, its link to the server and its radio."""

    def __init__(self, rng: random.Random, number: int) -> None:
        self.number, self.port = number, 40000 + number
        self.start = rng.choice([0, COUNTER - 5_000_000, rng.randrange(COUNTER)]) + rng.randrange(1_000_000)  # counter at the time 0
        self.one_way_us = rng.choice([0, 50_000, 200_000, 290_000, 310_000, 400_000, 420_000, 700_000, 1_100_000])
        self.free_us = 0  # it treats one order after the other
        self.accepted: list[dict] = []
        self.reports_us: list[int] = []

    def counter(self, time_us: int) -> int:
        return (self.start + time_us) % COUNTER


@dataclasses.dataclass
class Truth:
    """What really happened to one uplink: one frame that one gateway received."""

    transmission: int  # the copies of one transmission have the same number
    gateway: Gateway
    address: int
    counter: int
    tmst: int
    is_confirmed: bool
    time_us: int
    seen_us: int
    orders: list = dataclasses.field(default_factory=list)  # (window, accepted, start, end of the radio check)

    def result(self) -> str:
        for window in (1, 2):
            if any(order["window"] == window and order["accepted"] for order in self.orders):
                return f"RX{window}"
        return "LOST" if self.orders else "NO_ORDER"


def frame(kind: int, address: int, counter: int, size: int, ack: bool = False, mic: bytes = b"\1\1\1\1") -> dict:
    """The JSON fields of a LoRaWAN data frame. The content after the header is not important."""
    data = bytes([kind << 5]) + address.to_bytes(4, "little") + bytes([0x20 if ack else 0]) + (counter & 0xFFFF).to_bytes(2, "little")
    data += b"\x01" * (size - len(data) - 4) + mic
    return {"size": size, "data": base64.b64encode(data).decode()}


def time_on_air_us(factor: int, size: int) -> int:
    """125 kHz, coding rate 4/5, with a CRC."""
    low = 2 if factor >= 11 else 0
    symbols = -(-max(0, 8 * size - 4 * factor + 44) // (4 * (factor - low))) * 5
    return (4 * (16 + symbols) + 17) * 8 * 2**factor // 4


class Simulation:
    def __init__(self, rng: random.Random, uplinks: int, delay_s: int, lead_us: int) -> None:
        self.rng, self.delay_us, self.lead_us = rng, delay_s * 1_000_000, lead_us
        self.gateways = [Gateway(rng, number) for number in range(1, rng.choice([1, 1, 2, 2, 3]) + 1)]
        self.loss = rng.choice([0, 0, 0.05, 0.2])
        self.tokens = rng.choice([3, 50, 60000])
        self.silent = itertools.count(65535, -1)  # tokens of the orders that the gateway does not answer
        self.events: list = []
        self.order_of_events = itertools.count()
        self.transmissions = itertools.count()
        self.captured: list[tuple[int, bytes, bool, int]] = []
        self.truth: list[Truth] = []
        time_us = 0
        for number in range(uplinks):
            time_us += rng.choice([1_000, 200_000, 1_200_000, 3_000_000]) + rng.randrange(1000)
            if rng.random() < 0.01:
                time_us += rng.randrange(20, 90) * 60_000_000  # a long pause: the counter returns to zero after 71.6 minutes
            self.at(time_us, self.uplink, number)
        while self.events:
            time_us, _, action, values = heapq.heappop(self.events)
            action(time_us, *values)
        for gateway in self.gateways:
            self.radio(gateway)
            if rng.random() < 0.5:
                self.report(gateway, time_us)
        self.truth.sort(key=lambda truth: truth.seen_us)  # the order of the capture

    def at(self, time_us: int, action, *values) -> None:
        heapq.heappush(self.events, (time_us, next(self.order_of_events), action, values))

    def travel_us(self, gateway: Gateway) -> int:
        return gateway.one_way_us + self.rng.randrange(200, 5000)

    def is_lost(self) -> bool:
        return self.rng.random() < self.loss

    def capture(self, time_us: int, gateway: Gateway, message: bytes, to_server: bool) -> None:
        self.captured.append((time_us, message, to_server, gateway.port))

    def uplink(self, time_us: int, number: int) -> None:
        """A device sends a frame. Sometimes it repeats the frame, or another device has the same address and counter."""
        rng = self.rng
        address, kind, size = 0x00D15000 + rng.randrange(6), 4 if rng.random() < 0.8 else 2, rng.randrange(12, 40)
        factor = rng.choice([7, 7, 7, 9, 12])
        self.transmit(time_us, address, number, factor, frame(kind, address, number, size))
        if rng.random() < 0.03:
            again_us = time_us + self.delay_us + 1_000_000 + rng.randrange(1000, 2_000_000)
            self.at(again_us, self.transmit, address, number, factor, frame(kind, address, number, size), False)
        if rng.random() < 0.02:
            other = frame(kind, address, number, size, mic=b"\1\1\1\2")
            self.at(time_us + rng.randrange(1000, 900_000), self.transmit, address, number, factor, other, False)

    def transmit(self, time_us: int, address: int, number: int, factor: int, data: dict, has_answer: bool = True) -> None:
        """Each gateway that hears the frame sends one copy, and a gateway with two antennas sometimes sends two."""
        rng, transmission, arrivals = self.rng, next(self.transmissions), []
        is_confirmed = base64.b64decode(data["data"])[0] >> 5 == 4
        for gateway in self.gateways:
            if len(self.gateways) > 1 and rng.random() < 0.15:
                continue
            for antenna in range(2 if rng.random() < 0.02 else 1):
                apart_us = rng.choice([1, 40, 99_000, -99_000]) if antenna else 0
                truth = Truth(transmission, gateway, address, number, gateway.counter(time_us + apart_us), is_confirmed,
                              time_us + apart_us, time_us + rng.randrange(60, 400))
                self.truth.append(truth)
                packet = {"tmst": truth.tmst, "freq": 868.1, "stat": 1, "modu": "LORA", "datr": f"SF{factor}BW125", "codr": "4/5", **data}
                packets = [packet]
                if rng.random() < 0.05:  # other packets that the gateway received
                    packets.insert(rng.randrange(2), rng.choice([packet | {"stat": -1}, packet | {
                        "tmst": gateway.counter(time_us + 7), **frame(0, 1, 1, 23)}]))
                token = rng.randrange(65536)
                message = samples.semtech(samples.PUSH_DATA, {"rxpk": packets}, token=token, gateway=gateway.number)
                self.capture(truth.seen_us, gateway, message, True)
                if not self.is_lost():
                    arrival_us = truth.seen_us + self.travel_us(gateway)
                    arrivals.append((arrival_us, len(arrivals), truth))
                    if not self.is_lost():
                        self.capture(arrival_us + self.travel_us(gateway), gateway, samples.semtech(samples.PUSH_ACK, token=token), False)
        if arrivals and has_answer:  # the server takes one of the copies that arrive in 200 ms
            first_us = min(arrivals)[0]
            truth = rng.choice([truth for arrival_us, _, truth in sorted(arrivals) if arrival_us - first_us <= 200_000])
            self.at(first_us + rng.randrange(300_000, 330_000), self.answer, truth, factor)

    def answer(self, time_us: int, truth: Truth, factor: int) -> None:
        """The server sends an order for RX1, or directly for RX2."""
        if truth.is_confirmed or self.rng.random() < 0.2:
            window = 1 if self.rng.random() < 0.95 else 2
            # Nobody can link the answers if an order without an answer and the next order have the same token.
            is_silent = self.rng.random() < 0.01
            self.send(time_us, truth, window, factor, next(self.silent) if is_silent else self.rng.randrange(self.tokens))

    def send(self, time_us: int, truth: Truth, window: int, factor: int, token: int) -> None:
        copies = 2 if self.rng.random() < 0.02 else 1
        arrival_us = time_us + self.travel_us(truth.gateway)
        for copy in range(copies):
            if not self.is_lost():
                self.at(arrival_us + 30 * copy, self.order, truth, window, factor, token)

    def order(self, time_us: int, truth: Truth, window: int, factor: int, token: int) -> None:
        """An order arrives at the gateway."""
        rng, gateway = self.rng, truth.gateway
        if window == 2:
            factor = 12
        size = rng.choice([12, 12, 31, 60])
        start_us = truth.time_us + self.delay_us + (window - 1) * 1_000_000
        packet = {"imme": False, "tmst": gateway.counter(start_us), "freq": 868.1 if window == 1 else 869.525, "modu": "LORA",
                  "datr": f"SF{factor}BW125", "codr": "4/5", **frame(3, truth.address, truth.counter, size, ack=True)}
        self.capture(time_us, gateway, samples.semtech(samples.PULL_RESP, {"txpk": packet}, token=token), False)
        gateway.free_us = decision_us = max(gateway.free_us, time_us) + rng.randrange(60, 300)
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
        self.capture(decision_us, gateway, samples.semtech(samples.TX_ACK, body, token=token, gateway=gateway.number), True)
        if order["accepted"]:
            gateway.accepted.append(order)
        elif window == 1 and not self.is_lost():
            self.at(decision_us + self.travel_us(gateway) + self.travel_us(gateway), self.send_again, truth, factor, token)

    def send_again(self, time_us: int, truth: Truth, factor: int, token: int) -> None:
        """The server got the refusal and sends the order for RX2 with the same token (F3)."""
        if not self.is_lost():
            self.at(time_us, self.order, truth, 2, factor, token)

    def radio(self, gateway: Gateway) -> None:
        """The gateway takes an order 35 ms before the start, and drops it if the last one is still on the air."""
        end_us = None
        for order in sorted(gateway.accepted, key=lambda order: (order["start_us"], order["number"])):
            order["busy"] = end_us is not None and order["start_us"] - 35_000 < end_us
            if not order["busy"]:
                end_us = order["end_us"]

    def report(self, gateway: Gateway, end_us: int) -> None:
        """A status each 30 s, with the number of packets that the antenna sent since the last one."""
        time_us = self.rng.randrange(30_000_000)
        last_us = -1
        while time_us < end_us:
            sent = sum(not order["busy"] and last_us < order["start_us"] - 35_000 <= time_us for order in gateway.accepted)
            message = samples.semtech(samples.PUSH_DATA, {"stat": {"txnb": sent}}, token=self.rng.randrange(65536), gateway=gateway.number)
            self.capture(time_us, gateway, message, True)
            gateway.reports_us.append(time_us)
            last_us, time_us = time_us, time_us + (30_000_000 if self.rng.random() < 0.99 else 1_800_000_000)

    def classes(self) -> list[str]:
        """The class of each uplink. A frame has one class: the best one of its copies, and the first copy with it."""
        order_of_classes = ["RX1", "RX2", "LOST", "NO_ORDER"]
        kept: dict[int, Truth] = {}
        for truth in self.truth:
            best = kept.setdefault(truth.transmission, truth)
            if order_of_classes.index(truth.result()) < order_of_classes.index(best.result()):
                kept[truth.transmission] = truth
        return [truth.result() if kept[truth.transmission] is truth else "COPY" for truth in self.truth]

    def never_sent(self) -> dict[str, int]:
        """The accepted orders of each gateway, between its first and its last report, that the antenna never sent.

        Not for a gateway with an order less than 1 ms from one of these two reports: the capture is some
        microseconds later than the reception, so the program can put this order on the other side.
        """
        result = {}
        for gateway in self.gateways:
            if len(gateway.reports_us) < 2:
                continue
            first_us, last_us = gateway.reports_us[0], gateway.reports_us[-1]
            taken = [(order["start_us"] - 35_000, order["busy"]) for order in gateway.accepted]
            if all(abs(time_us - limit_us) > 1000 for time_us, _ in taken for limit_us in (first_us, last_us)):
                result[f"d15c0000000000{gateway.number:02x}"] = sum(busy and first_us < time_us <= last_us for time_us, busy in taken)
        return result

    def frames(self) -> list[tuple[int, bytes, int]]:
        """(time in microseconds, frame, length) of each packet, in the order of the capture."""
        result = []
        for time_us, message, to_server, port in sorted(self.captured, key=lambda item: item[0]):
            data = samples.link_header(samples.ETHERNET, 0x0800) + samples.ipv4(message, to_server, gateway_port=port)
            result.append((time_us, data, len(data)))
        return result
