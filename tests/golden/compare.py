#!/usr/bin/env python3
"""compare.py - compare the C program with reader.py on a random capture.

It makes a capture with valid, rare and damaged datagrams, and reads it with
"PROGRAM -r FILE -v" and with reader.py. The two texts must be equal. One
exception: a datagram can have two errors, and then the name of the error can
differ, but the two programs must refuse the datagram.

Usage: compare.py PROGRAM [COUNT] [SEED]      (default: 2000 datagrams, seed 1)
A difference gives exit code 1. The capture stays beside PROGRAM: compare.pcap.
"""

import base64
import pathlib
import random
import re
import subprocess
import sys

import make_samples as samples

HERE = pathlib.Path(__file__).parent
WRONG_VALUES = [None, True, [], {}, "x", "12", -1, 0, 1.5, 256, 4294967296, 1e300]
WRONG_RATES = ["SF4BW125", "SF13BW125", "SF7", "SF7BW", "SF7BW0", "SF7BW1250", "SF7BW125 ", "sf7bw125", 7, ""]


def radio_packet(rng: random.Random, is_order: bool) -> dict:
    """A valid rxpk or txpk. The payload can be a LoRaWAN frame or random bytes."""
    size = rng.choice([0, 4, 5, 11, 12, 13, 21, 51, 222, 255])
    data = rng.randbytes(size)
    text = base64.b64encode(data).decode()
    packet = {"tmst": rng.choice([0, 1, 2**31 - 1, 2**31, 2**32 - 1, rng.randrange(2**32)]),
              "freq": rng.choice([868.1, 868.3, 869.525, 866.349812, 863.00981, 433.175, rng.randrange(1, 2**32) / 1e6]),
              "size": size, "data": text.rstrip("=") if rng.random() < 0.3 else text}
    if rng.random() < 0.8:
        packet |= {"modu": "LORA", "datr": f"SF{rng.randrange(5, 13)}BW{rng.choice([125, 250, 500])}",
                   "codr": rng.choice(["4/5", "4/6", "4/7", "4/8", "2/3", "1/2", "OFF", "?"])}
    else:
        packet |= {"modu": "FSK", "datr": rng.choice([1, 1200, 50000, 2**32 - 1])}
    if is_order:
        packet["imme"] = rng.random() < 0.2
        if rng.random() < 0.3:
            packet["ncrc"] = rng.random() < 0.5
        if rng.random() < 0.2:
            del packet["tmst"]
            packet["tmms"] = 1234567890123
    else:
        packet |= {"stat": rng.choice([-1, 0, 1]), "rssi": -rng.randrange(130), "lsnr": rng.randrange(-200, 150) / 10}
    fields = list(packet.items())
    rng.shuffle(fields)
    return dict(fields)


def damage(rng: random.Random, packet: dict) -> None:
    kind = rng.randrange(5)
    name = rng.choice(list(packet))
    if kind == 0:
        del packet[name]
    elif kind == 1:
        packet[name] = rng.choice(WRONG_VALUES)
    elif kind == 2:
        packet["datr"] = rng.choice(WRONG_RATES)
    elif kind == 3:
        packet["size"] = min(255, packet["size"] + 1)
    else:
        text = packet["data"]
        packet["data"] = rng.choice(["-" + text, text + "=", text + "A", "A", "AA=", "=AAA", text + "\n", "AA==AAAA"])


def message(rng: random.Random) -> bytes:
    kind = rng.choices([samples.PUSH_DATA, samples.PULL_RESP, samples.TX_ACK, samples.PUSH_ACK, samples.PULL_DATA, samples.PULL_ACK, 6],
                       [40, 30, 16, 4, 4, 4, 2])[0]
    body: bytes | dict = b""
    if kind == samples.PUSH_DATA:
        packets = [radio_packet(rng, False) for _ in range(rng.choice([0, 1, 1, 1, 2, 8]))]
        if packets and rng.random() < 0.3:
            damage(rng, rng.choice(packets))
        body = rng.choice([{"stat": {"rxnb": 2}}, {}, {"rxpk": {}}, {"rxpk": [5]}]) if rng.random() < 0.05 else {"rxpk": packets}
    elif kind == samples.PULL_RESP:
        order = radio_packet(rng, True)
        if rng.random() < 0.3:
            damage(rng, order)
        body = {"txpk": order}
    elif kind == samples.TX_ACK:
        code = rng.choice(["TOO_LATE", "TOO_EARLY", "COLLISION_PACKET", "COLLISION_BEACON", "TX_FREQ", "TX_POWER",
                           "GPS_UNLOCKED", "NONE", "", "too_late", "X" * 40, "a\tb\\\"\x7f\u00e9", 5])
        body = rng.choice([b"", b"\0", b" \n", {}, {"txpk_ack": 1}, {"txpk_ack": {}}, {"txpk_ack": {"warn": code}},
                           {"txpk_ack": {"error": code}}, {"txpk_ack": {"error": code}}, {"txpk_ack": {"error": code, "warn": "TX_POWER"}}])
    data = samples.semtech(kind, body, token=rng.randrange(65536), version=rng.choices([2, 1, 3], [98, 1, 1])[0])
    place = rng.random()
    if place < 0.05:
        data = data[:rng.randrange(len(data) + 1)]
    elif place < 0.08:
        data += rng.choice([b" ", b"\r\n", b"x", b"{}", b"\0"])
    elif place < 0.12:  # an escape, a control byte, a text that is not UTF-8, or a part of a number, at a random position
        at = rng.randrange(len(data) + 1)
        data = data[:at] + rng.choice([rb"\u0000", rb"\u005f", rb"\uZZZZ", rb"\ud83d", rb"\ud83d\ude00", b"\x01", b"\x1f", b"\t", b"\xe9", b"0", b"."]) + data[at:]
    return data


def frame(rng: random.Random) -> tuple[bytes, int]:
    """One Ethernet frame. Some have damaged network headers, options, or padding."""
    content, to_server = message(rng), rng.random() < 0.5
    if len(content) > 60000:
        content = b""
    if rng.random() < 0.1:
        data = samples.link_header(samples.ETHERNET, 0x86DD) + samples.ipv6(content, to_server)
    else:
        choice = rng.random()
        data = samples.link_header(samples.ETHERNET, 0x0800) + samples.ipv4(
            content, to_server, flags=rng.choice([0x2000, 1, 0x2010]) if choice < 0.02 else 0x4000,
            options=bytes(4 * rng.randrange(1, 11)) if 0.02 <= choice < 0.05 else b"",
            udp_size=rng.choice([0, 7, len(content) + 9]) if 0.05 <= choice < 0.07 else None,
            too_long=rng.choice([1, 100]) if 0.07 <= choice < 0.09 else 0)
    data += bytes(max(0, 60 - len(data)))
    return (data[:rng.randrange(42, len(data))], len(data)) if rng.random() < 0.02 else (data, len(data))


def main() -> int:
    program = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 2000
    seed = int(sys.argv[3]) if len(sys.argv) > 3 else 1
    rng = random.Random(seed)
    capture = pathlib.Path(program).with_name("compare.pcap")
    samples.write(capture, samples.ETHERNET, [frame(rng) for _ in range(count)])
    run = subprocess.run([program, "-r", str(capture), "-v"], capture_output=True, text=True, check=False)
    second = subprocess.run([sys.executable, str(HERE / "reader.py"), str(capture)], capture_output=True, text=True, check=True)
    first_lines, second_lines = run.stdout.splitlines(), second.stdout.splitlines()[:-1]
    same_error = re.compile(r"(MALFORMED .*)error=\w+ ")
    for ours, expected in zip(first_lines, second_lines):
        if ours != expected and same_error.sub(r"\1", ours) != same_error.sub(r"\1", expected):
            print(f"compare: seed {seed}: different line\n  program: {ours}\n  reader:  {expected}")
            return 1
    if run.returncode != 0 or len(first_lines) != len(second_lines):
        print(f"compare: seed {seed}: exit code {run.returncode}, {len(first_lines)} lines, the reader has {len(second_lines)}\n{run.stderr}")
        return 1
    exact = sum(a == b for a, b in zip(first_lines, second_lines))
    refused = sum(" MALFORMED " in line for line in second_lines)
    print(f"compare: seed {seed}: {count} datagrams, {len(second_lines)} lines, {refused} refused datagrams, "
          f"0 differences ({len(second_lines) - exact} with another name of the error)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
