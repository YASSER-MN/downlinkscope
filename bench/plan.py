#!/usr/bin/env python3
"""plan.py - list of the runs of a campaign, in bench/campaigns/NAME.csv.

Usage: plan.py NAME (it writes the list on the standard output)

A campaign is a set of values for each parameter. Each combination is measured one
time in each repetition. The order inside a repetition is random, with a fixed
seed: a slow change of the computer cannot look like an effect of a parameter, and
a campaign that stops early has nearly the same number of runs for each setting.
"""

import csv
import itertools
import random
import sys

FIELDS = ["run", "delay_ms", "loss_pct", "rx1_delay_s", "devices", "uplinks", "gap_s", "repetition"]
SEED = 20261224

# With a gap of 2.2 s, no order can meet a busy radio: an acknowledgement in RX2 needs 1.155 s.
CAMPAIGNS = {
    # Time p of the server, without losses of the network.
    "e0": {
        "delay_ms": [0, 100, 200], "loss_pct": [0], "rx1_delay_s": [1], "devices": [8], "uplinks": [50],
        "gap_s": [2.2], "repetitions": 20,
    },
    # A short test of all the steps before e1. It is not a result.
    "pilot": {
        "delay_ms": [0, 300, 350, 400, 450], "loss_pct": [0], "rx1_delay_s": [1], "devices": [8], "uplinks": [10],
        "gap_s": [2.2], "repetitions": 1,
    },
    # Experiment E1. The fine steps are near the two predicted limits. All the delays are in one random
    # order, so the coarse and the fine steps have the same conditions.
    "e1": {
        "delay_ms": sorted({*range(0, 1001, 50), *range(290, 321, 2), *range(392, 413, 2)}),
        "loss_pct": [0], "rx1_delay_s": [1], "devices": [8], "uplinks": [50], "gap_s": [2.2], "repetitions": 5,
    },
}  # fmt: skip


def plan(campaign: dict, seed: int = SEED) -> list[dict]:
    names = FIELDS[1:-1]
    settings = [dict(zip(names, values, strict=True)) for values in itertools.product(*(campaign[name] for name in names))]
    generator = random.Random(seed)
    runs = []
    for repetition in range(1, campaign["repetitions"] + 1):
        for setting in generator.sample(settings, len(settings)):
            name = "d{delay_ms}-l{loss_pct}-R{rx1_delay_s}-n{devices}".format(**setting)
            runs.append({"run": f"{name}-{repetition:02}", **setting, "repetition": repetition})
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
