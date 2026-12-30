#!/usr/bin/env python3
"""alarms.py - second implementation of the alarms, independent of the C program.

It writes the text that "downlinkscope -r FILE -a" must write (docs/spec/SPEC.md, section 12), then
the six lines that "-a" adds after the indicators of "-s". It uses the decoders of reader.py and the
orders of linker.py, and shares no code with the program. The transmit time is calculated in the
slow and simple way: one complete sum for each transmission.

Usage: alarms.py FILE.pcap [-R SECONDS] [-m MS] > FILE.alarms.txt
The lead time -m changes no alarm. The option exists because check.sh gives the same options to all programs.
"""

import argparse
import base64
import collections
import pathlib

import linker
import reader

DEVICES, FRAMES = 4096, 64  # size of the two lists
GATEWAYS, JOINS, WINDOW_US = 256, 10, 10_000_000
JOIN_REQUEST, UPLINKS = 0, (2, 4)
HOUR_US = 3_600_000_000
# Name, lowest and highest frequency in Hz, limit in seconds for one hour.
BANDS = [
    ("865.0-868.0", 865_000_000, 867_999_999, 36),
    ("868.0-868.6", 868_000_000, 868_600_000, 36),
    ("869.4-869.65", 869_400_000, 869_650_000, 360),
]


# --- Repeated frames and join requests ------------------------------------


def frames_of(message: bytes) -> list[bytes]:
    """The LoRaWAN frames of a PUSH_DATA message that the rules use."""
    name, _ = reader.message(message, collections.Counter())
    if name != "PUSH_DATA":
        return []
    found = []
    for item in reader.json_object(message[12:]).get("rxpk", []):
        errors = collections.Counter()
        text = reader.packet_text(item, False, errors)
        if " crc=bad" not in text and not any(errors[name] for name in reader.PACKET_ERRORS):
            data = item["data"].rstrip("=")
            found.append(base64.b64decode(data + "=" * (-len(data) % 4)))
    return found


class Signs:
    """What the program remembers. Each table has a limit: the entry that was not used for the longest time goes away."""

    def __init__(self) -> None:
        self.devices: collections.OrderedDict = collections.OrderedDict()  # address: {(counter, MIC): time of the first arrival}
        self.gateways: collections.OrderedDict = collections.OrderedDict()  # identifier: [times of the last joins, is there a burst]
        self.counts = collections.Counter()

    @staticmethod
    def entry(table: collections.OrderedDict, key, limit: int, empty):
        if key not in table:
            if len(table) == limit:
                table.popitem(last=False)
            table[key] = empty
        table.move_to_end(key)
        return table[key]

    def frame(self, now_us: int, gateway: bytes, frame: bytes) -> str | None:
        """The alarm of this frame, or None."""
        kind = frame[0] >> 5
        if kind == JOIN_REQUEST:
            return self.join_request(now_us, gateway)
        if kind in UPLINKS:
            return self.data_frame(now_us, gateway, frame)
        return None

    def join_request(self, now_us: int, gateway: bytes) -> str | None:
        state = self.entry(self.gateways, gateway, GATEWAYS, [collections.deque(maxlen=JOINS), False])
        times, was_burst = state
        times.append(now_us)
        state[1] = len(times) == JOINS and max(times) - min(times) < WINDOW_US  # the clock can go back
        if was_burst or not state[1]:
            return None
        self.counts["JOIN_BURST"] += 1
        return f"JOIN_BURST gw={gateway.hex()} joins={JOINS} window={WINDOW_US // 1_000_000}s"

    def data_frame(self, now_us: int, gateway: bytes, frame: bytes) -> str | None:
        address, counter = int.from_bytes(frame[1:5], "little"), int.from_bytes(frame[6:8], "little")
        seen = self.entry(self.devices, address, DEVICES, collections.OrderedDict())
        key = (counter, frame[-4:])
        if key not in seen:
            if len(seen) == FRAMES:
                seen.popitem(last=False)
            seen[key] = now_us
            return None
        newest = next(reversed(seen))
        if key == newest:
            return None
        self.counts["REPLAY"] += 1
        return f"REPLAY gw={gateway.hex()} addr={address:08x} fcnt={counter} first={reader.seconds(seen[key])} newest={newest[0]}"


def signs(content: bytes) -> tuple[list[str], collections.Counter]:
    """The lines of the first two rules for a capture file, and their numbers."""
    state = Signs()
    lines = []
    start_us = None
    for link, time_us, frame, length in reader.frames(content):
        packet = reader.ip_packet(link, frame)
        if not reader.filter_accepts(packet):
            continue
        start_us = time_us if start_us is None else start_us
        try:
            _, message = reader.datagram(packet, len(frame) < length)
            found = frames_of(message)
        except reader.Malformed:
            continue
        for one in found:
            text = state.frame(time_us - start_us, message[4:12], one)
            if text:
                lines.append(f"{reader.seconds(time_us - start_us):>11} ALARM {text}")
    return lines, state.counts


# --- Transmit time --------------------------------------------------------


def band_of(line: linker.Line) -> int | None:
    whole, _, part = line["freq"].partition(".")
    hz = int(whole) * 1_000_000 + int((part + "000000")[:6])
    return next((number for number, (_, low, high, _) in enumerate(BANDS) if low <= hz <= high), None)


def transmissions(capture: linker.Capture) -> dict[tuple[str, int], list[tuple[int, int]]]:
    """Start and time on air of each order that a gateway transmits, for each gateway and band, in the order of the starts."""
    found = collections.defaultdict(list)
    orders = [order for window in ("RX1", "RX2") for order in capture.counting_orders(window)]
    for order in sorted(orders, key=lambda order: (capture.start_us(order), order.number)):
        band = band_of(order.line)
        if order.is_accepted and not order.radio_busy and band is not None:
            found[order.uplink.line["gw"], band].append((capture.start_us(order), linker.time_on_air_us(order.line)))
    return found


def seconds_text(time_us: int) -> str:
    """Three decimals, a half is rounded up."""
    ms = (time_us + 500) // 1000
    return f"{ms // 1000}.{ms % 1000:03}"


def transmit_time(capture: linker.Capture) -> tuple[list[str], list[str]]:
    """The lines TX_TIME, and the highest value of each band for the indicators."""
    alarms = []
    highest_us = [0] * len(BANDS)
    for (gateway, band), items in transmissions(capture).items():
        name, _, _, limit_s = BANDS[band]
        was_above = False
        for place, (start_us, air_us) in enumerate(items):
            end_us = start_us + air_us
            used_us = sum(air for start, air in items[: place + 1] if end_us - start < HOUR_US)
            highest_us[band] = max(highest_us[band], used_us)
            is_above = used_us > limit_s * 1_000_000
            if is_above and not was_above:
                alarms.append((end_us, gateway, band, f"TX_TIME gw={gateway} band={name} used={seconds_text(used_us)}s limit={limit_s}s"))
            was_above = is_above
    lines = [f"{reader.seconds(end_us):>11} ALARM {text}" for end_us, _, _, text in sorted(alarms)]
    return lines, [f"  {name + ' MHz':<16}{seconds_text(us):>10} s of {limit_s:3} s" for us, (name, _, _, limit_s) in zip(highest_us, BANDS)]


# --- The text -------------------------------------------------------------


def report(path: str, delay_s: int = 1) -> tuple[list[str], list[str], collections.Counter]:
    """The output of "-a", the lines that "-a" adds after the indicators, and the number of alarms of each type."""
    first, counts = signs(pathlib.Path(path).read_bytes())
    last, bands = transmit_time(linker.Capture(linker.read_lines(path), delay_s * 1_000_000))
    counts["TX_TIME"] = len(last)
    numbers = ", ".join(f"{name} {counts[name]}" for name in ("REPLAY", "JOIN_BURST", "TX_TIME"))
    return first + last, ["", f"Alarms: {numbers}", "Highest transmit time in one hour", *bands], counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("capture")
    parser.add_argument("-R", type=int, default=1, help="delay of RX1 in seconds")
    parser.add_argument("-m", help="lead time of the gateway in milliseconds, not used")
    args = parser.parse_args()
    alarms, end, _ = report(args.capture, args.R)
    print("\n".join(alarms + end))


if __name__ == "__main__":
    main()
