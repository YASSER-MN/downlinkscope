#!/usr/bin/env python3
"""recheck.py - calculate the table of each published run again, from its raw capture.

The captures are not in the repository. They are one file of the version 1.0.0 (11 MB):
https://github.com/YASSER-MN/downlinkscope/releases/tag/v1.0.0

For each line of data/EXPERIMENT/runs.csv, the program downlinkscope reads FOLDER/EXPERIMENT/RUN.pcap with the two
settings of the run, which its table names (columns m_ms and rx1_delay_s). The new table must be
data/EXPERIMENT/runs/RUN.tool.csv, byte for byte. A capture without a published run is an error too.

Only the standard library is necessary.
Usage: recheck.py FOLDER [--data data] [--tool build/downlinkscope]
Exit status: 0 if all the tables are equal, 1 if one is not.
"""

import argparse
import concurrent.futures
import csv
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read_csv(path: pathlib.Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def recheck(capture: pathlib.Path, table: pathlib.Path, tool: pathlib.Path) -> str:
    """What is wrong with this run, or an empty text."""
    if not capture.is_file():
        return "no capture"
    first = read_csv(table)[0]
    with tempfile.TemporaryDirectory() as folder:
        new = pathlib.Path(folder) / "table.csv"
        command = [tool, "-r", capture, "-o", new, "-m", first["m_ms"], "-R", first["rx1_delay_s"]]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if result.returncode:
            return f"downlinkscope ended with {result.returncode}: {result.stderr.strip()}"
        return "" if new.read_bytes() == table.read_bytes() else "another table than the published one"


def main() -> int:
    parser = argparse.ArgumentParser(description="Calculate the table of each published run again, from its raw capture.")
    parser.add_argument("folder", type=pathlib.Path, help="folder with EXPERIMENT/RUN.pcap")
    parser.add_argument("--data", type=pathlib.Path, default=ROOT / "data", help="folder with the published tables")
    parser.add_argument("--tool", type=pathlib.Path, default=ROOT / "build/downlinkscope", help="the program")
    args = parser.parse_args()
    if not args.tool.is_file():
        parser.error(f"{args.tool} is missing. Type: make")
    equal = total = 0
    wrong = []
    with concurrent.futures.ThreadPoolExecutor(os.cpu_count()) as pool:
        for path in sorted(args.data.glob("e*/runs.csv")):
            name = path.parent.name
            runs = [row["run"] for row in read_csv(path)]
            jobs = [
                pool.submit(recheck, args.folder / name / f"{run}.pcap", path.parent / "runs" / f"{run}.tool.csv", args.tool.resolve())
                for run in runs
            ]
            problems = [f"{name}/{run}: {job.result()}" for run, job in zip(runs, jobs, strict=True) if job.result()]
            print(f"  {name:<8} {len(runs) - len(problems):>4} of {len(runs):>4} tables are equal")
            equal, total, wrong = equal + len(runs) - len(problems), total + len(runs), wrong + problems
            wrong += [f"{name}/{file.stem}: a capture without a published run" for file in sorted((args.folder / name).glob("*.pcap")) if file.stem not in runs]
    for text in wrong:
        print(text, file=sys.stderr)
    print(f"recheck: {equal} of {total} tables are equal to the published ones")
    return 0 if total and not wrong else 1


if __name__ == "__main__":
    sys.exit(main())
