#!/usr/bin/env python3
"""clock.py - record the clock and the speed of the computer during a campaign.

Usage: clock.py CLOCK.csv SPEED.csv [--interval 15] [--awake]

A round trip on the bench is calculated with the clock of the day. If a time service or the host of a virtual machine changes this
clock, a delay is wrong. This program looks at it every 15 s and adds one line to each file, until SIGINT or SIGTERM:

  CLOCK.csv  time, step_s: how far the clock of the day jumped since the last line, against the clock of the timers;
             speed_ppm: the speed of the clock of the timers against that of the processor, in millionths
  SPEED.csv  time, first_us and shortest_us: the time of a fixed calculation, directly after the pause and the shortest of five.
             A processor that rests between two uplinks needs more time. load: the load of the system. loop: 1 with --awake

--awake keeps the processor awake with bench/background.py (one endless loop with the lowest priority). The laptop had this
setting during its campaigns since 27 December 2026, 23:43 UTC (data/README.md).
Only the standard library is necessary.
"""

import argparse
import datetime
import os
import pathlib
import signal
import subprocess
import sys
import threading
import time
import typing

BENCH = pathlib.Path(__file__).resolve().parent


class Clocks(typing.NamedTuple):
    """Three clocks at one moment, in seconds."""

    day: float  # a program can set it
    timers: float  # a program can only change its speed
    processor: float  # nothing changes it


def clocks() -> Clocks:
    """The shortest of five readings, so that a pause of this program between two clocks has no effect."""
    tries = []
    for _ in range(5):
        before, day, raw, after = time.monotonic_ns(), time.time_ns(), time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW), time.monotonic_ns()
        tries.append((after - before, day, (before + after) // 2, raw))
    return Clocks(*(value / 1e9 for value in min(tries)[1:]))


def change(old: Clocks, new: Clocks) -> tuple[float, float]:
    """The jump of the clock of the day in s, and the speed of the clock of the timers in millionths."""
    step = (new.day - old.day) - (new.timers - old.timers)
    passed = new.processor - old.processor
    return step, 1e6 * ((new.timers - old.timers) / passed - 1) if passed > 1 else 0


def calculation() -> tuple[float, float]:
    """The time of a fixed calculation in µs: the first one after a pause, and the shortest of five."""
    times_us = []
    for _ in range(5):
        began = time.perf_counter_ns()
        sum(range(20_000))
        times_us.append((time.perf_counter_ns() - began) / 1000)
    return times_us[0], min(times_us)


def add(path: pathlib.Path, head: str, line: str) -> None:
    with path.open("a", encoding="ascii") as handle:
        handle.write(("" if handle.tell() else head + "\n") + line + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Record the clock and the speed of the computer during a campaign")
    parser.add_argument("clock", type=pathlib.Path, metavar="CLOCK.csv")
    parser.add_argument("speed", type=pathlib.Path, metavar="SPEED.csv")
    parser.add_argument("--interval", type=float, default=15, metavar="S", help="time between two lines (default: 15)")
    parser.add_argument("--awake", action="store_true", help="keep the processor awake with background.py")
    args = parser.parse_args()
    stop = threading.Event()
    for number in (signal.SIGINT, signal.SIGTERM):
        signal.signal(number, lambda *_: stop.set())
    loop = subprocess.Popen([sys.executable, BENCH / "background.py", "processor"], stdout=subprocess.DEVNULL) if args.awake else None
    old = clocks()
    while not stop.wait(args.interval):
        new = clocks()
        step, speed = change(old, new)
        old = new
        moment = f"{datetime.datetime.now():%Y-%m-%dT%H:%M:%S}"
        add(args.clock, "time,step_s,speed_ppm", f"{moment},{step:.6f},{speed:.1f}")
        first, shortest = calculation()
        add(args.speed, "time,first_us,shortest_us,load,loop", f"{moment},{first:.1f},{shortest:.1f},{os.getloadavg()[0]:.2f},{int(loop is not None)}")
    if loop:
        loop.terminate()
        loop.wait()
    return 0


if __name__ == "__main__":
    sys.exit(main())
