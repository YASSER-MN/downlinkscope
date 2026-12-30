#!/usr/bin/env python3
"""plan.py - list of the runs of a campaign, in bench/campaigns/NAME.csv.

Usage: plan.py NAME (it writes the list on the standard output)

A campaign is a set of values for each parameter. Each combination is measured one
time in each repetition. The order inside a repetition is random, with a fixed
seed: a slow change of the computer cannot look like an effect of a parameter, and
a campaign that stops early has nearly the same number of runs for each setting.

  delay_ms, loss_pct           network
  rx1_delay_s, rx2_sf          device profile: R in s, spreading factor of RX2
  region_delay_s, dedup_ms, rx_window   files of the server
  lead_time_ms                 gateway: 42.5 (sx1302_hal) or 32.5 (packet_forwarder)
  devices, uplinks, gap_s      one uplink each gap_s seconds, from each device in turn
  duration_s                   not empty: random times in this duration, one uplink of each
                               device in each period of 20 s. The seed is the repetition.

The columns that came with several gateways are empty if a run does not use them:

  second_delay_ms              a second gateway receives the same frames, and this is the delay of its link
  signal                       "-1,8": signal-to-noise ratio at the two gateways in dB. Empty: 8 for both
  priority                     "100,1": weights of the two gateways, if both can answer. Empty: equal
  delay_down_ms                delay from the server to the gateway. delay_ms is then only the other direction
  jitter_ms                    random delays, with this standard deviation in each direction
  bridge                       "gateway": the Gateway Bridge runs on the gateway. Empty: next to the server
  half_duplex                  1: a gateway does not hear an uplink while it transmits
  stat                         1: the gateway sends its report each 30 s
  repeat, repeat_after_s       each device sends the same frame again, N times, each S seconds
  fcnt_check                   1: the server refuses a frame counter that it already saw
  server                       "tts": The Things Stack. "tts-full-rtt": the same without the division of the round trip by two. Empty: ChirpStack. All the runs of a list have the same one
"""

import csv
import itertools
import random
import re
import sys

FIRST_FIELDS = ["run", "delay_ms", "loss_pct", "rx1_delay_s", "devices", "uplinks", "gap_s", "repetition"]
# Added after e1. The name of the column in the name of a run, and the value of the older lists.
ADDED = {
    "region_delay_s": ("r", 1), "dedup_ms": ("u", 200), "rx2_sf": ("s", 12), "rx_window": ("w", 0),
    "lead_time_ms": ("m", 42.5), "duration_s": ("t", ""),
    "second_delay_ms": ("g", ""), "signal": ("e", ""), "priority": ("v", ""), "delay_down_ms": ("b", ""),
    "jitter_ms": ("j", ""), "bridge": ("i", ""), "half_duplex": ("h", ""), "stat": ("c", ""), "repeat": ("a", ""),
    "repeat_after_s": ("o", ""), "fcnt_check": ("f", ""), "server": ("k", ""),
}  # fmt: skip
FIELDS = [*FIRST_FIELDS, *ADDED]
SEED = 20261224
PERIOD_S = 20  # of refsim.py --duration

# With a gap of 2.2 s, no order can meet a busy radio: an acknowledgement in RX2 needs 1.155 s.
NORMAL = {"loss_pct": [0], "rx1_delay_s": [1], "devices": [8], "uplinks": [50], "gap_s": [2.2], "repetitions": 5}
# The second server. Its RX2 is at SF9, and the first 5 uplinks of a run do not count: 50 are left.
SECOND = NORMAL | {"server": ["tts"], "rx2_sf": [9], "uplinks": [55]}
CHANGED = SECOND | {"server": ["tts-full-rtt"]}
RANDOM = {"loss_pct": [0], "rx1_delay_s": [1], "duration_s": [300], "repetitions": 5}


def steps(*ranges: tuple[int, int, int]) -> list[int]:
    """Each range is (first, last, step). Sorted, each value one time."""
    return sorted({delay for first, last, step in ranges for delay in range(first, last + 1, step)})


CAMPAIGNS = {
    # Time p of the server, without losses of the network.
    "e0": NORMAL | {"delay_ms": [0, 100, 200], "repetitions": 20},
    # A short test of all the steps before e1. It is not a result.
    "pilot": NORMAL | {"delay_ms": [0, 300, 350, 400, 450], "uplinks": [10], "repetitions": 1},
    # Experiment E1. The fine steps are near the two predicted limits. All the delays are in one random
    # order, so the coarse and the fine steps have the same conditions.
    "e1": NORMAL | {"delay_ms": steps((0, 1000, 50), (290, 320, 2), (392, 412, 2))},
    # The delays of the other experiments are those of data/prediction-*.csv.
    "e2": NORMAL | {"delay_ms": [100, 380], "loss_pct": [0, 1, 5, 10]},
    "e3": RANDOM | {"delay_ms": [100, 380], "devices": [1, 10, 50]},
    "e4": NORMAL | {
        "delay_ms": steps((0, 1000, 50), (2200, 2250, 50), (2285, 2330, 5), (2400, 2400, 1)),
        "rx1_delay_s": [5], "region_delay_s": [5],
    },
    # The server is faster since 26 December 2026 (section 19 of the specification): p is 315 ms, and it was 342 ms. So the
    # fine steps of e5, e7, e9, e10 and e13 are at other delays than in section 7. They contain the limits of both, and those of
    # the second computer, where p is 311 ms (section 20).
    "e5": NORMAL | {"delay_ms": steps((306, 332, 2), (402, 418, 2)), "lead_time_ms": [32.5]},
    # E1 again on a second machine, shorter. Its server can have another p, so the fine steps are correct for 300 to 400 ms.
    "e6": NORMAL | {"delay_ms": steps((0, 200, 200), (265, 340, 5), (380, 420, 5), (500, 500, 1)), "repetitions": 3},
    "e7": NORMAL | {"delay_ms": steps((0, 1000, 100), (802, 828, 2)), "rx_window": [2]},
    "e8": RANDOM | {"devices": [10, 50], "groups": [
        {"delay_ms": [100], "rx_window": [1]}, {"delay_ms": [100, 380], "rx2_sf": [9]},
    ]},
    "e9": NORMAL | {
        "delay_ms": steps((250, 250, 1), (303, 330, 3), (350, 350, 1), (399, 417, 3), (500, 500, 1)), "rx1_delay_s": [5],
    },
    "e10": NORMAL | {"delay_ms": steps((376, 402, 2), (436, 452, 2)), "dedup_ms": [50]},
    # Two gateways. The slow one has the better signal (-1,8), or both have the same one. The last group has only
    # the fast one.
    "e11": NORMAL | {"groups": [
        {"delay_ms": [50], "second_delay_ms": [150, 240, 260], "signal": ["-1,8"]},
        {"delay_ms": [250], "second_delay_ms": [350, 380, 440, 460], "signal": ["-1,8"]},
        {"delay_ms": [290], "second_delay_ms": [330, 400, 430, 440, 455, 480, 500], "signal": ["-1,8"]},
        {"delay_ms": [290], "second_delay_ms": [470], "priority": ["", "100,1"]},
        {"delay_ms": [290]},
    ]},
    # The same round trip with other directions: 646 ms, near the limit of RX1 on the second computer (section 20).
    "e12": NORMAL | {"groups": [{"delay_ms": [up], "delay_down_ms": [646 - up]} for up in (100, 323, 546)]},
    "e13": NORMAL | {
        "delay_ms": steps((0, 0, 1), (200, 400, 100), (600, 600, 1), (780, 780, 1), (802, 829, 3)), "bridge": ["gateway"],
    },
    "e14": NORMAL | {"groups": [{"delay_ms": [300, 343, 400], "jitter_ms": [40]}, {"delay_ms": [343]}]},
    "e15": RANDOM | {"delay_ms": [100, 380], "devices": [10, 50], "rx2_sf": [12, 9], "half_duplex": [1], "stat": [1]},
    "e16": NORMAL | {
        "delay_ms": [100, 500], "uplinks": [20], "repeat": [1], "repeat_after_s": [3], "fcnt_check": [1], "repetitions": 2,
    },
    # Time p of the second server. It is the source of the prediction of e17.
    "e0-tts": SECOND | {"delay_ms": [0, 100], "repetitions": 3},
    "e17": SECOND | {"delay_ms": sorted({*steps((0, 1000, 50)), 225, 275, 475, 525, 575, 725, 775})},
    # E1 again, near its two limits: the same settings, but the server is faster (section 19 of the specification).
    "e20": NORMAL | {"delay_ms": steps((312, 328, 2), (404, 416, 2))},
    # The same list on the second computer. The other experiments of section 20 are there too, so this is their reference.
    "e21": NORMAL | {"delay_ms": steps((312, 328, 2), (404, 416, 2))},
    # One run for each case of the second server that has a loss or another R. It is not a result.
    "pilot3": SECOND | {"repetitions": 1, "groups": [{"delay_ms": [350, 650]}, {"delay_ms": [350], "rx1_delay_s": [5]}]},
    # The bridge on the gateway, as in e13, and a link that loses packets: TCP sends them again (section 21 of the specification).
    "e22": NORMAL | {"delay_ms": [100, 380, 600], "loss_pct": [1, 5, 10], "bridge": ["gateway"]},
    # One short run with its hardest setting, before it. It is not a result.
    "pilot7": NORMAL | {"delay_ms": [600], "loss_pct": [10], "bridge": ["gateway"], "uplinks": [10], "repetitions": 1},
    # The same server without the division of the round trip by two (bench/tts/full-rtt.patch). First one run that is not a result.
    "pilot5": CHANGED | {"delay_ms": [350], "repetitions": 1},
    "e19": CHANGED | {"delay_ms": [*range(200, 501, 50), 600, 700]},
    # One short run for each mechanism of e11 to e16, before their first night. It is not a result.
    "pilot2": NORMAL | {"uplinks": [10], "repetitions": 1, "groups": [
        {"delay_ms": [290], "second_delay_ms": [400, 500], "signal": ["-1,8"]},
        {"delay_ms": [600], "bridge": ["gateway"]},
        {"delay_ms": [100], "repeat": [1], "repeat_after_s": [3], "fcnt_check": ["", 1]},
    ]},
    # One short run for each setting that no other trial had on the bench. It is not a result.
    "pilot6": NORMAL | {"uplinks": [10], "repetitions": 1, "groups": [
        {"delay_ms": [100], "loss_pct": [5]},
        {"delay_ms": [50], "second_delay_ms": [150], "signal": ["-1,8"]},
        {"delay_ms": [250], "second_delay_ms": [460], "signal": ["-1,8"]},
        {"delay_ms": [290], "second_delay_ms": [470], "priority": ["", "100,1"]},
        {"delay_ms": [100], "delay_down_ms": [510]},
        {"delay_ms": [510], "delay_down_ms": [100]},
        {"delay_ms": [400], "jitter_ms": [40]},
        {"delay_ms": [500], "repeat": [1], "repeat_after_s": [3], "fcnt_check": [1]},
        {"delay_ms": [100], "devices": [10], "duration_s": [60], "rx_window": [1]},
        {"delay_ms": [380], "devices": [50], "duration_s": [60], "half_duplex": [1], "stat": [1]},
        {"delay_ms": [100], "devices": [50], "duration_s": [60], "rx2_sf": [9], "half_duplex": [1], "stat": [1]},
    ]},
    # One short run for each new setting, before the first night. It is not a result.
    "trial": NORMAL | {"uplinks": [10], "repetitions": 1, "groups": [
        {"delay_ms": [500, 2250, 2400], "rx1_delay_s": [5], "region_delay_s": [5]},
        {"delay_ms": [500], "rx1_delay_s": [5]},
        {"delay_ms": [350], "dedup_ms": [50]},
        {"delay_ms": [500], "rx_window": [2]},
        {"delay_ms": [380], "rx2_sf": [9]},
        {"delay_ms": [311], "lead_time_ms": [32.5]},
        {"delay_ms": [100], "devices": [10], "duration_s": [60]},
        {"delay_ms": [380], "devices": [50], "duration_s": [60]},
    ]},
    # Two short runs with two settings, after a change of the campaign program. It is not a result.
    "check": NORMAL | {"uplinks": [10], "repetitions": 1, "delay_ms": [500], "groups": [
        {"rx1_delay_s": [5], "region_delay_s": [5]}, {"rx_window": [2]},
    ]},
}  # fmt: skip


def complete(run: dict) -> dict:
    """A line of a list, also of one that is older than the added columns."""
    return run | {name: run.get(name, str(value)) for name, (_, value) in ADDED.items()}


def settings(campaign: dict) -> list[dict]:
    """Each combination of the values, for each group."""
    names = [*FIRST_FIELDS[1:-1], *ADDED]
    normal = {"uplinks": [0], "gap_s": [0]} | {name: [value] for name, (_, value) in ADDED.items()}
    found = []
    for group in campaign.get("groups", [{}]):
        values = normal | campaign | group
        found += [dict(zip(names, line, strict=True)) for line in itertools.product(*(values[name] for name in names))]
    for setting in found:
        if setting["duration_s"] != "":
            setting |= {"uplinks": setting["devices"] * (setting["duration_s"] // PERIOD_S), "gap_s": 0}
    return found


def name_part(value: object) -> str:
    """A value in the name of a run, which is also the name of a folder: 32.5 is 32, "-1,8" is m1x8."""
    return re.sub(r"-(?=\d)", "m", value).replace(",", "x") if isinstance(value, str) else str(int(value))


def plan(campaign: dict, seed: int = SEED) -> list[dict]:
    every = settings(campaign)
    generator = random.Random(seed)
    runs = []
    for repetition in range(1, campaign["repetitions"] + 1):
        for setting in generator.sample(every, len(every)):
            name = "d{delay_ms}-l{loss_pct}-R{rx1_delay_s}-n{devices}".format(**setting)
            name += "".join(f"-{letter}{name_part(setting[column])}" for column, (letter, value) in ADDED.items() if setting[column] != value)
            first = {column: setting[column] for column in FIRST_FIELDS[1:-1]}
            added = {column: setting[column] for column in ADDED}
            runs.append({"run": f"{name}-{repetition:02}", **first, "repetition": repetition, **added})
    if len({run["server"] for run in runs}) != 1:
        raise ValueError("one server for all the runs of a list")
    if len({run["run"] for run in runs}) != len(runs):
        raise ValueError("two runs with the same name: put the uplinks and the gap in the name")
    return runs


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in CAMPAIGNS:
        print(f"usage: plan.py {'|'.join(CAMPAIGNS)}", file=sys.stderr)
        return 2
    writer = csv.DictWriter(sys.stdout, FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(plan(CAMPAIGNS[sys.argv[1]]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
