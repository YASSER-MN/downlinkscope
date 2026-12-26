#!/usr/bin/env python3
"""background.py - a small constant load of the computer, for 'run.sh server-load'.

Usage: background.py processor    one endless loop with the lowest priority (nice 19)
       background.py disk FILE    one small write to FILE each 20 ms, and fsync: the system writes it to the disk at once

The question of the scenario: does the server need more time on a quiet computer, because the processor or the disk
sleeps between two uplinks? This program keeps one of them awake.
The first line on the standard output shows that the program is ready. SIGTERM stops it. It also stops if the program
that started it is gone, so that it cannot disturb a later measurement.
Only the standard library is necessary.
"""

import argparse
import itertools
import os
import pathlib
import time

PERIOD_S = 0.02
SIZE = 512


def ready(kind: str) -> int:
    """Print the first line. The result: the process that started this one."""
    parent = os.getppid()
    print(f"background: {kind}", flush=True)
    return parent


def processor() -> None:
    os.nice(19)
    parent = ready("processor")
    while os.getppid() == parent:
        for _ in range(1_000_000):
            pass


def disk(path: pathlib.Path) -> None:
    file = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    parent = ready("disk")
    for number in itertools.count():
        if os.getppid() != parent:
            return
        # Always the same place, so the file does not grow. Other bytes each time.
        os.pwrite(file, f"{number:<{SIZE}}".encode("ascii"), 0)
        os.fsync(file)
        time.sleep(PERIOD_S)


def main() -> None:
    parser = argparse.ArgumentParser(description="A small constant load of the processor or of the disk")
    kinds = parser.add_subparsers(dest="kind", required=True)
    kinds.add_parser("processor")
    kinds.add_parser("disk").add_argument("file", type=pathlib.Path)
    args = parser.parse_args()
    if args.kind == "processor":
        processor()
    else:
        disk(args.file)


if __name__ == "__main__":
    main()
