"""measures.py - times of one run, from the CSV file of the tool and the log of the gateway.

All the times are whole numbers of microseconds. Used by validate.py, model.py
and campaign.py. Only the standard library is necessary.
"""

import csv
import decimal
import itertools
import pathlib

GATEWAYS = ("d15c000000000001", "d15c000000000002")
FIRST_UPLINKS = 5  # of a run with the second server: they are not in p, and not in the rates of e17
# Of the network, in us. With two gateways: one value for each EUI.
RoundTrip = int | dict[str, int]


def to_us(text: str) -> int:
    """Milliseconds with up to 3 decimals."""
    try:
        value = decimal.Decimal(text) * 1000
        whole = int(value)
    except (decimal.InvalidOperation, ValueError, OverflowError) as exc:
        raise ValueError(f"not a number of milliseconds: '{text}'") from exc
    if whole != value:
        raise ValueError(f"more than 3 decimals: '{text}'")
    return whole


def read_csv(path: pathlib.Path) -> list[dict]:
    with path.open(newline="", encoding="ascii") as handle:
        rows = list(csv.DictReader(handle, restval=None))
    for number, row in enumerate(rows, 1):
        if None in row or None in row.values():
            raise ValueError(f"{path}: wrong number of columns in the data line {number}")
    return rows


def round_trips_us(env: dict) -> RoundTrip:
    """env: RUN.json. The round trip is the sum of the two directions of the network."""
    first = to_us(str(env["round_trip_ms"]["avg"]))
    if "second_round_trip_ms" not in env:
        return first
    return dict(zip(GATEWAYS, (first, to_us(str(env["second_round_trip_ms"]["avg"]))), strict=True))


def refusal_way_us(env: dict) -> RoundTrip:
    """The round trip between the gateway and the bridge, which sends the order for RX2 after a refusal."""
    return 0 if env.get("bridge") == "gateway" else round_trips_us(env)


def of_gateway(round_trip: RoundTrip, eui: str) -> int:
    return round_trip if isinstance(round_trip, int) else round_trip[eui]


def way_us(round_trip: RoundTrip, eui: str) -> int:
    """The time that the network needs before the first order arrives at this gateway. The server starts when the
    first copy of the frame arrives, so with two gateways: one direction of the fastest one, then one of this one."""
    if isinstance(round_trip, int):
        return round_trip
    return (min(round_trip.values()) + round_trip[eui]) // 2


def p_samples_us(tool: list[dict], round_trip_us: RoundTrip, window: int = 1) -> list[int]:
    """Time of the server, for each uplink with an order for RX1. window = 2: for RX2. This is correct
    only if the server sends no order for RX1 (rx_window = 2), so that the one for RX2 leaves directly.
    window = 0: for a server that sends one order for each uplink, for RX1 or for RX2 (The Things Stack). The first
    uplinks do not count, because this server does not know the round trip yet."""
    if window == 0:
        arrivals = [row["rx1_arrival_ms"] or row["rx2_arrival_ms"] for row in tool[FIRST_UPLINKS:]]
        return [to_us(arrival) - of_gateway(round_trip_us, "") for arrival in arrivals if arrival]
    name = f"rx{window}_arrival_ms"
    return [to_us(row[name]) - way_us(round_trip_us, row.get("gateway", "")) for row in tool if row[name]]


def p2_samples_us(tool: list[dict], round_trip_us: RoundTrip) -> list[int]:
    """Time of the bridge between a refusal and the order for RX2. round_trip_us: between the gateway and the
    bridge, so 0 if the bridge runs on the gateway."""
    return [
        to_us(row["rx2_arrival_ms"]) - to_us(row["rx1_arrival_ms"]) - of_gateway(round_trip_us, row.get("gateway", ""))
        for row in tool
        if row["rx1_arrival_ms"] and row["rx2_arrival_ms"]
    ]


def lead_differences_us(gateway: list[dict], tool: list[dict]) -> list[int]:
    """Lead time that the gateway calculated, minus the lead time from the capture."""
    differences = []
    for left, right in zip(gateway, tool, strict=False):
        for window in ("rx1", "rx2"):
            if left[f"lead_us_{window}"] and right[f"{window}_margin_ms"]:
                lead = to_us(right[f"{window}_margin_ms"]) + to_us(right["m_ms"])
                differences.append(int(left[f"lead_us_{window}"]) - lead)
    return differences


def clock_spread_us(tool: list[dict]) -> int:
    """Largest minus smallest value of (time of the capture - tmst). A jump of a clock shows here."""
    offsets = [0]
    for before, after in itertools.pairwise(tool):
        ticks = (int(after["tmst"]) - int(before["tmst"])) % 2**32
        time = to_us(after["time_s"] + "e3") - to_us(before["time_s"] + "e3")
        offsets.append(offsets[-1] + time - ticks)
    return max(offsets) - min(offsets)


def five_numbers(values: list[int]) -> list[int]:
    """Minimum, 5 %, 50 %, 95 % and maximum, with the rule of the tool (rank, rounded up)."""
    ordered = sorted(values)
    return [ordered[max(1, (percent * len(ordered) + 99) // 100) - 1] for percent in (0, 5, 50, 95, 100)]


def median(values: list[int]) -> int:
    return five_numbers(values)[2]


def number_columns(name: str, values: list[int]) -> dict[str, str]:
    texts = [f"{value / 1000:.3f}" for value in five_numbers(values)] if values else [""] * 5
    return {f"{name}_{part}_ms": text for part, text in zip(("min", "5", "50", "95", "max"), texts, strict=True)}
