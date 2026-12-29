#!/usr/bin/env python3
"""campaign.py - measure all the runs of a list, check each one, and continue after a stop.

Usage: bench/run.sh campaign NAME [MAX_RUNS] (it calls this program)

  bench/campaigns/NAME.csv    list of the runs, from plan.py
  results/NAME/RUN/           files of a finished run
  results/NAME/runs.csv       one line for each finished run
  results/NAME/failed/RUN-N/  files of an attempt that failed, with reason.txt
  results/NAME/server-*.log   log of ChirpStack

Before a run, settings.py gives the server the settings of the list. At the end the server has
its default settings again, also if the campaign is stopped or if its terminal closes. A run is
finished when its line is in runs.csv, and it is not measured again. The folder of an attempt
that failed or that was stopped is moved, never deleted.
A campaign does not start before the publication of its predictions: until then, its section of
docs/spec/SPEC.md has the word DATE (SECTIONS).
Exit code: 0 all the asked runs are finished, 1 a run failed 3 times, 2 an error. If 3
runs one after the other failed 3 times, the campaign stops.
"""

import argparse
import csv
import json
import math
import os
import pathlib
import re
import signal
import statistics
import subprocess
import sys
import time
from collections.abc import Callable

import settings
from measures import number_columns, p2_samples_us, p_samples_us, read_csv, refusal_way_us, round_trips_us, to_us
from plan import FIELDS as PLAN_FIELDS
from plan import complete
from validate import check_run, expected_lines, read_commands

ROOT = pathlib.Path(__file__).resolve().parents[1]
MAX_TRIES = 3
MAX_FAILED_RUNS = 3  # one after the other: then the campaign stops, because nobody looks at night
MAX_CLOCK_SPREAD_US = 5000
MAX_EXTRA_ROUND_TRIP_US = 3000
# Fixed before e1, from 67 stored runs (bench/README.md): the largest wait was 3.5 ms.
MAX_GATEWAY_WAIT_US = 10_000
CLASSES = ("RX1", "RX2", "LOST", "NO_ORDER", "COPY")
# radio_busy: from the tool. The others: from the log of the gateway, and its comparison with the tool.
RADIO = ("radio_busy", "sent", "overwritten", "missed", "boundary", "not_received")
# Lead time of the gateway minus lead time of the tool. A large negative value: the program of the
# gateway was slow.
LEADS = ("lead_min_us", "lead_50_us")
FIELDS = [
    *PLAN_FIELDS, "date", *CLASSES, *RADIO,
    *(f"{name}_{part}_ms" for name in ("p", "p2", "rx1_margin", "rx2_margin") for part in ("min", "5", "50", "95", "max")),
    "round_trip_min_ms", "round_trip_avg_ms", "round_trip_max_ms", *LEADS, "load_average", "commit", "modified", "tries",
    # p comes from the orders of this window (0: of the only order of an uplink, for RX1 or for RX2). The other two: number of orders with each delay and data rate.
    "p_window", "seen_capture", "seen_mqtt", "second_round_trip_avg_ms",
]  # fmt: skip


# --- One run --------------------------------------------------------------


# Settings that are only in the text if the run uses them, so that the other runs have the same RUN.json as before.
OPTIONAL = {
    "second_delay_ms": int, "signal": str, "priority": str, "delay_down_ms": int, "jitter_ms": int, "bridge": str,
    "half_duplex": int, "stat": int, "repeat": int, "repeat_after_s": float, "fcnt_check": int, "first_f_cnt": int,
    "server": str, "gateway_eui": str,
}  # fmt: skip


def settings_text(run: dict) -> str:
    """The settings of a run that its command line does not have, as JSON: for run.sh, and for RUN.json."""
    content: dict = {name: int(run[name]) for name in ("devices", *settings.DEFAULTS) if name not in OPTIONAL}
    content["lead_time_ms"] = float(run["lead_time_ms"])
    content["duration_s"] = int(run["duration_s"]) if run["duration_s"] else None
    content["seed"] = int(run["repetition"]) if run["duration_s"] else None
    content |= {name: kind(run[name]) for name, kind in OPTIONAL.items() if run.get(name, "") != ""}
    return json.dumps(content)


def problems(run: dict, env: dict, line: dict, differences: dict[str, list[str]], n_open: int) -> list[str]:
    """Reasons why a run is not good. run: line of the list. line, differences: from validate.check_run()."""
    found = [f"{name}: {len(texts)} differences, first: {texts[0]}" for name, texts in differences.items() if texts]
    if env["modified"]:
        found.append("the code had changes that are not committed")
    content = json.loads(settings_text(run))
    for name in ("delay_ms", "loss_pct", "uplinks", "gap_s"):
        if float(env[name]) != float(run[name]):
            found.append(f"{name}: {env[name]}, and the list has {run[name]}")
    for name, value in content.items():
        if env[name] != value:
            found.append(f"{name}: {env[name]}, and the list has {value}")
    uplinks = expected_lines(content | {"uplinks": int(run["uplinks"])}) - line.get("not_received", 0)
    if line["uplinks"] != uplinks:
        found.append(f"the tool has {line['uplinks']} uplinks, and the list {uplinks}")
    if n_open > 0:
        found.append(f"{n_open} open uplinks")
    # delay_ms and one more delay: of the other direction, which is the same without delay_down_ms
    links = {"round_trip_ms": int(run["delay_ms"]) + content.get("delay_down_ms", int(run["delay_ms"]))}
    if "second_delay_ms" in content:
        links["second_round_trip_ms"] = 2 * content["second_delay_ms"]
    for name, delays_ms in links.items():
        extra = to_us(str(env[name]["avg"])) - 1000 * delays_ms
        if not 0 <= extra <= MAX_EXTRA_ROUND_TRIP_US:
            found.append(f"{name.removesuffix('_ms').replace('_', ' ')}: {extra} us more than two delays")
    if line["malformed"] != 0:
        found.append(f"{line['malformed']} malformed datagrams or packets")
    for name in ("overwritten", "missed"):
        if line[name] != 0:
            found.append(f"{line[name]} orders with the end {name.upper()}")
    if line["clock_spread_us"] >= MAX_CLOCK_SPREAD_US:
        found.append(f"the clocks moved by {line['clock_spread_us']} us")
    if line["lead_min_us"] != "" and line["lead_min_us"] < -MAX_GATEWAY_WAIT_US:
        found.append(f"the program of the gateway was slow: a lead time is {line['lead_min_us']} us from that of the capture")
    return found


def wrong_parameters(run: dict, tool: list[dict]) -> list[str]:
    """RUN.json repeats the values of the list. The lines of the tool show the m and the R that it really used. run.sh
    gives the same two values to the gateway. With random times, the uplinks fill the duration."""
    found = []
    used = sorted({(float(row["m_ms"]), int(row["rx1_delay_s"])) for row in tool})
    if used != [(float(run["lead_time_ms"]), int(run["rx1_delay_s"]))]:
        texts = [f"m = {m:g} ms and R = {r} s" for m, r in used]
        found.append(f"the tool used {', '.join(texts) or 'nothing'}, and the list has {run['lead_time_ms']} ms and {run['rx1_delay_s']} s")
    times = [float(row["time_s"]) for row in tool]
    if run["duration_s"] and times and max(times) - min(times) < int(run["duration_s"]) / 4:
        found.append(f"the uplinks have only {max(times) - min(times):.0f} s, and the list has {run['duration_s']} s")
    return found


def result_line(run: dict, env: dict, line: dict, tool: list[dict], tries: int, seen: dict[str, str]) -> dict:
    round_trip = round_trips_us(env)
    p_window = 0 if run["server"] in settings.SECOND else 2 if run["rx_window"] == "2" else 1

    def margins(window: str) -> list[int]:
        return [to_us(row[f"{window}_margin_ms"]) for row in tool if row[f"{window}_margin_ms"]]

    return {
        **{name: run[name] for name in PLAN_FIELDS},
        "date": env["date"],
        **{name: line[name] for name in (*CLASSES, *RADIO)},
        **number_columns("p", p_samples_us(tool, round_trip, p_window)),
        **number_columns("p2", p2_samples_us(tool, refusal_way_us(env))),
        **number_columns("rx1_margin", margins("rx1")),
        **number_columns("rx2_margin", margins("rx2")),
        **{f"round_trip_{part}_ms": env["round_trip_ms"][part] for part in ("min", "avg", "max")},
        **{name: line[name] for name in LEADS},
        "load_average": env["load_average"], "commit": env["commit"], "modified": env["modified"], "tries": tries,
        "p_window": p_window, **seen,
        "second_round_trip_avg_ms": env.get("second_round_trip_ms", {}).get("avg", ""),
    }  # fmt: skip


def summary(rows: list[dict], part: int = 20) -> list[str]:
    """Does p change with the delay, or with the time? The values are the medians of the
    runs. The standard error is the standard deviation divided by the root of the number, so
    a comparison needs two runs or more in each group."""
    rows = sorted(rows, key=lambda row: row["date"])
    values = [float(row["p_50_ms"]) for row in rows]
    if len(values) == 1:
        return [f"medians of p in ms: 1 runs, {values[0]:.3f}"]
    lines = [
        f"medians of p in ms: {len(values)} runs, lowest {min(values):.3f}, highest {max(values):.3f}, "
        f"mean {statistics.mean(values):.3f}, standard deviation {statistics.stdev(values):.3f}"
    ]

    def compare(groups: list[tuple[str, list[float]]], difference: str) -> None:
        results = []
        for name, group in groups:
            results.append((statistics.mean(group), statistics.stdev(group) / math.sqrt(len(group))))
            mean, error = results[-1]
            lines.append(f"{name}: {f'{len(group)} runs, ' if 'delay' in name else ''}mean {mean:.3f}, standard error {error:.3f}")
        error = math.hypot(results[0][1], results[-1][1])
        lines.append(f"{difference}: {results[-1][0] - results[0][0]:.3f}, standard error {error:.3f}")

    delays = sorted({int(row["delay_ms"]) for row in rows})
    by_delay = {delay: [float(row["p_50_ms"]) for row in rows if int(row["delay_ms"]) == delay] for delay in delays}
    if min(len(group) for group in by_delay.values()) > 1:
        compare(
            [(f"delay {delay} ms", group) for delay, group in by_delay.items()], f"{delays[-1]} ms minus {delays[0]} ms"
        )
    if len(values) >= 2 * part:
        compare([(f"first {part} runs", values[:part]), (f"last {part} runs", values[-part:])], "last minus first")
    return lines


def measure(run: dict, folder: pathlib.Path) -> None:
    """Measure with run.sh. Its messages go to RUN.log."""
    names = ("run", "delay_ms", "loss_pct", "uplinks", "gap_s", "devices")
    command = ["bench/run.sh", "one", os.path.relpath(folder, ROOT), *(run[name] for name in names), settings_text(run)]
    settings.execute(command, folder / f"{run['run']}.log")


def server_time(run: dict, result: dict) -> str:
    """The time p that shows the settings of the server: the median of the run. If the bridge is on the gateway and the link
    loses packets, an order can wait for a repair of TCP. In one run of E22, this was more than half of the orders, and this
    check refused the run although it was good. So there, the lowest 5 % show the time of the server."""
    return result["p_5_ms" if run.get("bridge") == "gateway" and float(run["loss_pct"]) else "p_50_ms"]


def check(run: dict, folder: pathlib.Path, tries: int) -> tuple[dict, list[str]]:
    """The line of runs.csv, and the reasons why the run is not good."""
    base = folder / run["run"]
    env = json.loads(base.with_name(base.name + ".json").read_text(encoding="utf-8"))
    line, differences, details = check_run(base, ROOT / "build/downlinkscope")
    tool = read_csv(base.with_name(base.name + ".tool.csv"))
    n_open = sum(row["complete"] != "1" for row in tool)
    orders = None if details["events"] is None else read_commands(details["events"])
    seen = settings.seen(details["packets"], orders)
    result = result_line(run, env, line, tool, tries, seen)
    found = problems(run, env, line, differences, n_open) + wrong_parameters(run, tool)
    found += settings.wrong_settings(run, details["packets"], orders, server_time(run, result))
    if details["token_case"]:  # it replaces nothing: the run stays refused, with a clear first reason
        found.insert(0, details["token_case"])
    return result, found


# --- All the runs ---------------------------------------------------------


class Campaign:
    """measure and check are parameters, so that the tests need no bench."""

    def __init__(self, runs: list[dict], folder: pathlib.Path, measure: Callable, check: Callable) -> None:
        self.runs = runs
        self.folder = folder
        self.measure = measure
        self.check = check

    def finished(self) -> set[str]:
        path = self.folder / "runs.csv"
        return {row["run"] for row in read_csv(path)} if path.exists() else set()

    def failed_folders(self, name: str) -> list[pathlib.Path]:
        paths = (self.folder / "failed").glob(f"{name}-*")
        return [path for path in paths if path.name.removeprefix(f"{name}-").isdigit()]

    def put_aside(self, name: str, reason: str) -> None:
        """Move the folder of an attempt to failed/, with the reason."""
        number = max([int(path.name.rsplit("-", 1)[1]) for path in self.failed_folders(name)], default=0) + 1
        target = self.folder / "failed" / f"{name}-{number}"
        target.parent.mkdir(exist_ok=True)
        (self.folder / name).rename(target)
        (target / "reason.txt").write_text(reason + "\n", encoding="utf-8")

    def store(self, line: dict) -> None:
        path = self.folder / "runs.csv"
        is_new = not path.exists()
        if not is_new and path.read_text(encoding="ascii").splitlines()[0] != ",".join(FIELDS):
            raise ValueError(f"{path} has other columns: it belongs to an older version")
        with path.open("a", newline="", encoding="ascii") as handle:
            writer = csv.DictWriter(handle, FIELDS, lineterminator="\n")
            if is_new:
                writer.writeheader()
            writer.writerow(line)
            handle.flush()
            os.fsync(handle.fileno())

    def attempt(self, run: dict) -> tuple[dict | None, str]:
        """The line of the finished run, or None and the reason."""
        folder = self.folder / run["run"]
        folder.mkdir(parents=True)
        tries = len(self.failed_folders(run["run"])) + 1
        try:
            self.measure(run, folder)
            line, found = self.check(run, folder, tries)
        except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
            found = [f"{type(exc).__name__}: {exc}"]
        if found:
            self.put_aside(run["run"], "\n".join(found))
            return None, found[0]
        self.store(line)
        return line, ""

    def work(self, max_runs: int | None = None) -> list[str]:
        """Measure the runs that are not finished. The result: the names of those that failed."""
        finished = self.finished()
        for run in self.runs:
            if run["run"] not in finished and (self.folder / run["run"]).exists():
                self.put_aside(run["run"], "stopped before its end")
        todo = [run for run in self.runs if run["run"] not in finished][:max_runs]
        failed = []
        in_a_row = 0
        start = time.monotonic()
        for number, run in enumerate(todo, 1):
            for attempt in range(1, MAX_TRIES + 1):
                line, reason = self.attempt(run)
                if line is not None:
                    break
                print(f"{run['run']}: attempt {attempt} failed: {reason}", flush=True)
            else:
                failed.append(run["run"])
            left = (time.monotonic() - start) / number * (len(todo) - number) / 60
            result = f"p {line['p_50_ms']} ms" if line is not None else "FAILED"
            print(f"{number}/{len(todo)} {run['run']}: {result}, about {left:.0f} min left", flush=True)
            in_a_row = in_a_row + 1 if line is None else 0
            if in_a_row == MAX_FAILED_RUNS:
                print(f"stop: {in_a_row} runs one after the other failed all their attempts", flush=True)
                break
        return failed


# The sections of the specification with the prediction of a campaign, for those that wait for its publication.
# Section 19 has the second set, for the faster server, section 20 the third one, for the second computer, and section 21 e22.
SECTIONS = {
    **dict.fromkeys(("e5", "e7", "e9", "e10"), (19, 20)), **dict.fromkeys(("e11", "e12", "e13", "e14", "e15"), (14, 19, 20)),
    "e16": (14,), "e17": (15,), "e18": (16,), "e19": (17,), "e20": (19,), "e21": (20,), "e22": (21,),
}  # fmt: skip


def waits_for_publication(name: str, specification: pathlib.Path) -> int:
    """The number of a section that is missing, or that has the word DATE in the place of its date. 0: all are published. For
    the campaigns without a section, the file is not read."""
    if name not in SECTIONS:
        return 0
    text = specification.read_text(encoding="utf-8")
    for number in SECTIONS[name]:
        section = re.search(rf"^## {number}\. .*?(?=^## |\Z)", text, re.MULTILINE | re.DOTALL)
        if section is None or re.search(r"\bDATE\b", section[0]):
            return number
    return 0


def stop(number: int, _: object) -> None:
    raise KeyboardInterrupt(f"signal {number}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure the runs of a campaign")
    parser.add_argument("name")
    parser.add_argument("max_runs", type=int, nargs="?", help="stop after this number of runs")
    args = parser.parse_args()
    try:
        runs = [complete(run) for run in read_csv(ROOT / "bench/campaigns" / f"{args.name}.csv")]
        if not runs or list(runs[0]) != PLAN_FIELDS or len({run["run"] for run in runs}) != len(runs):
            raise ValueError("wrong list of runs")
        if section := waits_for_publication(args.name, ROOT / "docs/spec/SPEC.md"):
            raise ValueError(f"the predictions of this campaign are not published: section {section} of docs/spec/SPEC.md has no date")
        note = ROOT / "results/server.json"
        second = settings.server_of(runs)
        server = settings.SecondServer(note, second) if second else settings.Server(note, log_folder=f"results/{args.name}")

        def prepare_and_measure(run: dict, folder: pathlib.Path) -> None:
            first = server.prepare(run)
            added = {"gateway_eui": server.gateway_eui} if second else {"first_f_cnt": first} if first else {}
            measure(run | added, folder)

        def check_and_forget(run: dict, folder: pathlib.Path, tries: int) -> tuple[dict, list[str]]:
            try:
                line, found = check(run, folder, tries)
            except ValueError:  # an order with a wrong R stops the comparison
                server.forget()
                raise
            if any(reason.startswith("setting:") for reason in found):
                server.forget()
            return line, found

        campaign = Campaign(runs, ROOT / "results" / args.name, prepare_and_measure, check_and_forget)
        for number in (signal.SIGTERM, signal.SIGHUP):
            if signal.getsignal(number) != signal.SIG_IGN:  # nohup: go on when the terminal closes
                signal.signal(number, stop)
        try:
            failed = campaign.work(args.max_runs)
        finally:  # also after an error, Ctrl-C or SIGTERM
            server.restore()
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"campaign.py: error: {exc}", file=sys.stderr)
        return 2
    print(f"{len(campaign.finished())} of {len(runs)} runs finished")
    if len(campaign.finished()) == len(runs):
        print("\n".join(summary(read_csv(campaign.folder / "runs.csv"))))
    if failed:
        print(f"not measured, {MAX_TRIES} attempts failed: {' '.join(failed)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
