#!/usr/bin/env python3
"""trial.py - put the runs of trials in the folders of their experiments, for a test of the analysis programs.

Usage: trial.py TARGET FOLDER...     (trial.py results/check-pilot6 results/pilot2 results/pilot6)

A trial has one short run for each setting of several experiments. For each run, this program finds the first
experiment e1 to e19 of plan.py with the same setting. The number of uplinks and the duration can be different. It
copies the run to TARGET/EXPERIMENT, in the form of data/EXPERIMENT, and the predictions to TARGET. Then:

  analyse.py e11 --data TARGET
  causes.py TARGET/e11

shows that these programs can read real files of each setting. It is not a result: a run is short, and there is only one.
TARGET must be a new folder in results/. The files of the trials do not change.
Exit code: 0, or 2 for an error. Only the standard library is necessary.
"""

import collections
import csv
import pathlib
import shutil
import sys

from campaign import FIELDS
from measures import read_csv
from plan import ADDED, CAMPAIGNS, FIRST_FIELDS, complete, settings

ROOT = pathlib.Path(__file__).resolve().parents[1]
# Not a part of the setting: a trial is shorter.
SHORTER = ("run", "uplinks", "gap_s", "repetition", "duration_s")
COLUMNS = [name for name in (*FIRST_FIELDS, *ADDED) if name not in SHORTER]
FILES = (".json", ".tool.csv", ".gateway.csv")  # the same files as "run.sh store"


def experiment_of(run: dict) -> str | None:
    """run: a line of runs.csv, with text values."""
    wanted = [run[name] for name in COLUMNS]
    for name, campaign in CAMPAIGNS.items():
        if name != "e0" and name[1:].isdigit() and any([str(one[column]) for column in COLUMNS] == wanted for one in settings(campaign)):
            return name
    return None


def sort_runs(target: pathlib.Path, folders: list[pathlib.Path], data: pathlib.Path) -> dict[str, list[str]]:
    """The names of the runs of each experiment. The key "" has the runs without an experiment: they are not copied."""
    groups = collections.defaultdict(list)
    for folder in folders:
        for run in read_csv(folder / "runs.csv"):
            groups[experiment_of(complete(run)) or ""].append((folder, run))
    names = {name: [run["run"] for _, run in runs] for name, runs in groups.items()}
    for name, runs in names.items():
        if len(set(runs)) != len(runs):
            raise ValueError(f"{name}: two runs with the same name")
    target.mkdir(parents=True)
    for path in (*data.glob("prediction-*.csv"), *data.glob("p-*/prediction-*.csv")):  # the two sets of predictions
        (target / path.relative_to(data)).parent.mkdir(exist_ok=True)
        shutil.copy(path, target / path.relative_to(data))
    for name, runs in groups.items():
        if not name:
            continue
        (target / name / "runs").mkdir(parents=True)
        with (target / name / "runs.csv").open("w", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(run for _, run in runs)
        for folder, run in runs:
            for ending in FILES:
                shutil.copy(folder / run["run"] / f"{run['run']}{ending}", target / name / "runs")
    return names


def main() -> int:
    if len(sys.argv) < 3:
        print("usage: trial.py TARGET FOLDER...", file=sys.stderr)
        return 2
    target, *folders = (pathlib.Path(name) for name in sys.argv[1:])
    try:
        if target.resolve().parent != ROOT / "results":
            raise ValueError(f"{target} is not a folder in results/")
        names = sort_runs(target, folders, ROOT / "data")
    except (OSError, ValueError, KeyError) as exc:
        print(f"trial.py: error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2
    for name, runs in names.items():
        print(f"{name or 'no experiment'}: {' '.join(runs)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
