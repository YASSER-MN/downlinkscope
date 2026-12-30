#!/usr/bin/env python3
"""compare_alarms.py - compare the alarms of the C program on random traffic.

Two types of captures, and each output of the program must be equal to alarms.py:

- Many devices. Some repeat their newest frame, which is normal. For some of them, older frames come
  again: the generator knows which ones, so the number of alarms is also compared with the truth. Some
  gateways receive many join requests. The last capture has more addresses than the lists can hold.
- Three gateways during two hours, with all bands, spreading factors, sizes and answers.

Usage: compare_alarms.py PROGRAM [RUNS] [SEED]      (default: 10 captures of each type, seed 1)
A difference gives exit code 1. The capture stays beside PROGRAM: compare_alarms.pcap.
"""

import pathlib
import random
import subprocess
import sys

import alarms
import make_samples as samples

MS, SECOND = 1000, 1_000_000
ANSWERS = ["NONE"] * 12 + ["TOO_LATE", "COLLISION_PACKET", None, b'{"txpk_ack":{"warn":"TX_POWER","value":27}}']
FREQUENCIES = [865.0, 867.1, 867.999999, 868.0, 868.1, 868.6, 868.600001, 869.399999, 869.4, 869.525, 869.65, 869.7]


def data_frame(address: int, counter: int, content: bytes, mic: int, kind: int = 0x80) -> dict:
    head = bytes([kind]) + address.to_bytes(4, "little") + b"\0" + counter.to_bytes(2, "little") + b"\1"
    return samples.payload((head + content + mic.to_bytes(4, "big")).hex())


def join_request(rng: random.Random) -> dict:
    return samples.payload((b"\0" + rng.randbytes(22)).hex())


class Uplinks:
    """Messages PUSH_DATA with a time. The gateways have two bytes, for the capture with 300 of them."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng
        self.messages: list[tuple[int, int, list[dict]]] = []  # time, gateway, packets
        self.truth: list[tuple[int, int]] = []  # address and counter of each older frame that comes again

    def devices(self, count: int, frames: int) -> None:
        for number in range(count):
            address, counter = self.rng.getrandbits(32), self.rng.choice([0, 3, 65_530])
            sent: list[tuple[int, dict]] = []
            time_us = self.rng.randrange(20 * SECOND)
            for _ in range(frames):
                content = self.rng.randbytes(self.rng.randrange(1, 30))
                packet = data_frame(address, counter, content, self.rng.getrandbits(32), self.rng.choice([0x80, 0x40]))
                for repetition in range(self.rng.choice([1, 1, 1, 2, 3])):
                    self.messages.append((time_us + repetition * 2_500 * MS, 1 + number % 2, [packet]))
                sent.append((counter, packet))
                time_us += self.rng.randrange(8_000, 30_000) * MS
                counter = (counter + 1) % 65_536
            known = list(range(len(sent)))[-alarms.FRAMES:]  # the frames that a program must remember, the newest one at the end
            for _ in range(self.rng.choice([0, 0, 1, 3])):
                place = self.rng.randrange(len(sent))
                self.messages.append((time_us, 9, [sent[place][1]]))
                time_us += self.rng.randrange(1, 5_000) * MS
                if place not in known:  # a forgotten frame looks new, and it is the newest one from now on
                    known = [*known[1:], place]
                elif place != known[-1]:
                    self.truth.append((address, sent[place][0]))

    def join_requests(self) -> None:
        for gateway in range(20, 26):
            time_us = self.rng.randrange(60 * SECOND)
            for _ in range(self.rng.randrange(5, 60)):
                self.messages.append((time_us, gateway, [join_request(self.rng) for _ in range(self.rng.choice([1, 1, 1, 4]))]))
                time_us += self.rng.choice([100, 900, 1_111, 3_000]) * MS + self.rng.randrange(1000)

    def full_lists(self) -> None:
        """More devices and gateways than the lists can hold. For each list: the oldest entry that is still there, and the newest one that is not."""
        frame = lambda number, counter: data_frame(0x26000000 + number, counter, b"\1", 0x1000 + counter)
        time_us = 0

        def send(gateway: int, packets: list[dict]) -> None:
            nonlocal time_us
            time_us += 20 * MS
            self.messages.append((time_us, gateway, packets))

        def devices(numbers) -> None:
            numbers = list(numbers)
            for block in range(0, len(numbers), 85):
                send(1, [frame(number, counter) for number in numbers[block : block + 85] for counter in (1, 2)])

        size = alarms.DEVICES
        devices(range(size))  # the list is full, without a loss
        send(1, [frame(0, 1)])  # the oldest device is there: an alarm, and it is now the last one that was used
        devices([size])  # it takes the place of device 1
        send(1, [frame(0, 1)])  # an alarm
        send(1, [frame(1, 1)])  # new again: no alarm. It takes the place of device 2
        send(1, [frame(3, 1)])  # an alarm
        devices(range(10_000, 10_000 + size - 1))  # all the others go away, but not device 3
        send(1, [frame(3, 1)])  # an alarm
        send(1, [frame(size, 1)])  # no alarm

        size = alarms.GATEWAYS
        joins = lambda count: [join_request(self.rng) for _ in range(count)]
        for number in range(size):
            send(1_000 + number, joins(9))
        send(1_000, joins(1))  # the oldest gateway is there: its tenth join request, an alarm
        send(1_000 + size, joins(9))  # it takes the place of the second one
        send(1_001, joins(1))  # no alarm: its nine are lost. It takes the place of the third one
        send(1_003, joins(1))  # an alarm
        send(1_002, joins(1))  # no alarm

    def write(self, path: pathlib.Path) -> None:
        frames, times = [], []
        for number, (time_us, gateway, packets) in enumerate(sorted(self.messages, key=lambda message: message[0])):
            items = [samples.changed(samples.UPLINK, tmst=(number * 1000 + i) % 2**32, **packet) for i, packet in enumerate(packets)]
            message = samples.semtech(samples.PUSH_DATA, {"rxpk": items}, token=number % 65_536)
            message = message[:10] + gateway.to_bytes(2, "big") + message[12:]
            frame = samples.link_header(samples.ETHERNET, 0x0800) + samples.ipv4(message)
            frames.append((frame, len(frame)))
            times.append(time_us)
        samples.write(path, samples.ETHERNET, frames, times)


def two_hours(rng: random.Random) -> samples.Traffic:
    traffic = samples.Traffic(counter=rng.getrandbits(32), delay_us=SECOND)
    number = 0
    for gateway in (1, 2, 3):
        time_us, load = rng.randrange(30 * SECOND), rng.choice([8, 20, 60])
        while time_us < 7_500 * SECOND:
            number += 1
            window = rng.choice([1, 1, 2])
            freq = 869.525 if window == 2 and rng.random() < 0.8 else rng.choice(FREQUENCIES)
            traffic.uplink(time_us, number % 256, gateway=gateway, confirmed=rng.random() < 0.9)
            traffic.order(time_us, number % 256, rng.randrange(300, 900), rng.choice(ANSWERS), window=window, token=number % 65_536,
                          port=42_000 + gateway, freq=freq, datr=f"SF{rng.choice([7, 9, 12, 12])}BW125", size=rng.randrange(12, 255))
            time_us += rng.randrange(2 * load * SECOND)
    return traffic


def output(program: str, capture: pathlib.Path, *options: str) -> list[str]:
    result = subprocess.run([program, "-r", str(capture), *options], capture_output=True, text=True, check=True)
    return result.stdout.splitlines()


def main() -> int:
    program = sys.argv[1]
    runs = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    first = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    capture = pathlib.Path(program).with_name("compare_alarms.pcap")
    totals = dict.fromkeys(("REPLAY", "JOIN_BURST", "TX_TIME"), 0)
    kinds = ["devices"] * runs + ["full lists"] + ["two hours"] * runs
    for number, kind in enumerate(kinds):
        seed = first + number
        rng = random.Random(seed)
        uplinks = Uplinks(rng)
        if kind == "devices":
            uplinks.devices(12, 90 if number % 5 == 0 else 15)
            uplinks.join_requests()
        elif kind == "full lists":
            uplinks.full_lists()
        (two_hours(rng) if kind == "two hours" else uplinks).write(capture)

        lines, end, counts = alarms.report(str(capture))
        if kind == "devices":
            shown = sorted((int(line.split(" addr=")[1][:8], 16), int(line.split(" fcnt=")[1].split()[0])) for line in lines if " REPLAY " in line)
            if shown != sorted(uplinks.truth):
                print(f"compare_alarms: seed {seed}: {len(shown)} older frames in alarms.py, and the truth is {len(uplinks.truth)}")
                return 1
        summary = output(program, capture, "-s")
        for options, expected in ((["-a"], lines), (["-a", "-s"], lines + summary + end)):
            found = output(program, capture, *options)
            if found != expected:
                pairs = zip([*found, "(end)"], [*expected, "(end)"])
                place = next(((i, ours, theirs) for i, (ours, theirs) in enumerate(pairs, 1) if ours != theirs), None)
                print(f"compare_alarms: seed {seed}, {' '.join(options)}: first difference (line, program, alarms.py) {place}")
                return 1
        for name in totals:
            totals[name] += counts[name]
    print(f"compare_alarms: {len(kinds)} captures ({', '.join(f'{name} {value}' for name, value in totals.items())}): equal to alarms.py; the replays of the devices are also equal to the truth")
    return 0


if __name__ == "__main__":
    sys.exit(main())
