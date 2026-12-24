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

# Time p of the server, without losses of the network.
CAMPAIGNS = {
    "e0": {
        "delay_ms": [0, 100, 200], "loss_pct": [0], "rx1_delay_s": [1], "devices": [8], "uplinks": [50],
        "gap_s": [2.2], "repetitions": 20,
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
