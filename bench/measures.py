"""measures.py - times of one run, from the CSV file of the tool and the log of the gateway.

All the times are whole numbers of microseconds. Used by validate.py, model.py
and campaign.py. Only the standard library is necessary.
"""

import csv
import decimal
import itertools
import pathlib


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


def p_samples_us(tool: list[dict], round_trip_us: int, window: int = 1) -> list[int]:
    """Time of the server, for each uplink with an order for RX1. window = 2: for RX2. This is correct
    only if the server sends no order for RX1 (rx_window = 2), so that the one for RX2 leaves directly."""
    name = f"rx{window}_arrival_ms"
    return [to_us(row[name]) - round_trip_us for row in tool if row[name]]


def p2_samples_us(tool: list[dict], round_trip_us: int) -> list[int]:
    """Time of the bridge between a refusal and the order for RX2."""
    return [
        to_us(row["rx2_arrival_ms"]) - to_us(row["rx1_arrival_ms"]) - round_trip_us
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
