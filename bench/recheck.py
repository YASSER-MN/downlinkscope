#!/usr/bin/env python3
"""recheck.py - calculate the table of each published run again, from its raw capture.

The captures are not in the repository. They are one file of the version 1.0.0 (11 MB):
https://github.com/YASSER-MN/downlinkscope/releases/tag/v1.0.0

For each line of data/EXPERIMENT/runs.csv, the program downlinkscope reads FOLDER/EXPERIMENT/RUN.pcap with the two
settings of the run, which its table names (columns m_ms and rx1_delay_s). The new table must be
data/EXPERIMENT/runs/RUN.tool.csv, byte for byte. A capture without a published run is an error too.

The captures of E2 give one more table, data/link-loss.csv: the loss that the link really had. The program of the server
answers each PUSH_DATA with a PUSH_ACK, so an uplink without its round trip shows a loss in one of the two directions.

Only the standard library is necessary.
Usage: recheck.py FOLDER [--data data] [--tool build/downlinkscope] [--write-loss]
  --write-loss  write link-loss.csv, and do not compare it
Exit status: 0 if all the tables are equal, 1 if one is not.
"""

import argparse
import concurrent.futures
import csv
import os
import pathlib
import re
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


def link_loss(captures: pathlib.Path, runs: list[dict[str, str]], tool: pathlib.Path) -> str:
    """The table link-loss.csv. With the loss q in each direction, (1 - q)^2 of the uplinks have their round trip."""
    counts: dict[tuple[int, int], list[int]] = {}
    for run in runs:
        command = [tool, "-r", captures / f"{run['run']}.pcap", "-d"]
        text = subprocess.run(command, capture_output=True, text=True, check=False).stdout
        found = re.search(r": (\d+) uplinks, (\d+) with a round trip", text)
        count = counts.setdefault((int(run["delay_ms"]), int(run["loss_pct"])), [0, 0])
        for i in (0, 1):
            count[i] += int(found[i + 1]) if found else 0
    lines = ["delay_ms,loss_pct,uplinks,round_trips,measured_loss_pct"]
    for (delay, loss), (uplinks, answered) in sorted(counts.items()):
        lines.append(f"{delay},{loss},{uplinks},{answered},{100 * (1 - (answered / max(uplinks, 1)) ** 0.5):.2f}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Calculate the table of each published run again, from its raw capture.")
    parser.add_argument("folder", type=pathlib.Path, help="folder with EXPERIMENT/RUN.pcap")
    parser.add_argument("--data", type=pathlib.Path, default=ROOT / "data", help="folder with the published tables")
    parser.add_argument("--tool", type=pathlib.Path, default=ROOT / "build/downlinkscope", help="the program")
    parser.add_argument("--write-loss", action="store_true", help="write link-loss.csv, and do not compare it")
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
    if (args.data / "e2/runs.csv").is_file():
        table, path = link_loss(args.folder / "e2", read_csv(args.data / "e2/runs.csv"), args.tool.resolve()), args.data / "link-loss.csv"
        if args.write_loss:
            path.write_text(table, encoding="ascii")
        elif not path.is_file() or path.read_text(encoding="ascii") != table:
            wrong.append("link-loss.csv: another table than the published one")
    for text in wrong:
        print(text, file=sys.stderr)
    print(f"recheck: {equal} of {total} tables are equal to the published ones")
    return 0 if total and not wrong else 1


if __name__ == "__main__":
    sys.exit(main())
