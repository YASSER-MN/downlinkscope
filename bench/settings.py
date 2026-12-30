"""settings.py - the settings of the server that a run needs: change them, and check them in the run.

Two of them are values of the device profile (provision.py --update), and one of the devices, the check of the
frame counter. The priority belongs to the gateways. The others are in the configuration files of ChirpStack
(environment variables of docker-compose.yml, bench.sh up).
The file results/server.json has the last settings that were applied. It is only a note, and it can be
wrong if somebody starts the server again: a campaign applies all the settings at its start, and after a
run that shows a wrong one. Each run shows the real settings in its capture, in the orders that ChirpStack
gave to MQTT, and in the time p. Used by campaign.py. Only the standard library is necessary.
The class SecondServer does the same for The Things Stack (bench/tts.sh).
"""

import collections
import datetime
import itertools
import json
import math
import os
import pathlib
import subprocess
from collections.abc import Callable, Iterable

from measures import GATEWAYS

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULTS = {"rx1_delay_s": "1", "region_delay_s": "1", "dedup_ms": "200", "rx2_sf": "12", "rx_window": "0",
            "fcnt_check": "", "priority": ""}  # fmt: skip
# fcnt_check: "1", or empty. Without the check, a device can start each run at the counter 0, and a repeated
# frame gets a second answer (F21). priority: "100,1" for the two gateways, or empty for a run with one gateway.
# In a file of the server: the variable, and the form of the value.
IN_FILES = {
    "region_delay_s": ("DLS_REGION_RX1_DELAY", "{}"),
    "dedup_ms": ("DLS_DEDUP_DELAY", "{}ms"),
    "rx_window": ("DLS_RX_WINDOW", "{}"),
}
DEVICES = 50  # the largest number of devices of an experiment: all of them get each new profile
RX1_SF = 7
# With the check of the counter, each attempt starts this much later: more than one device sends in a run.
COUNTER_STEP = 100
# The bridge of the container keeps a gateway for 60 s without PULL_DATA, and looks each 60 s (registry.go, backend.go
# of the Gateway Bridge 4.1.2). Until then it also gets the orders, and sends them over the link.
FORGET_S = 125
# The median of p of a run with the default settings. The runs of e0 and e1: 325.8 to 355.3 ms.
P_RANGE_MS = (300, 400)
# The second server. What a run needs in these columns, because no program changes these settings there.
# Its names in a list, and the command of bench/tts.sh that starts it. The second one does not divide the round trip by two.
SECOND = {"tts": "up", "tts-full-rtt": "up-full-rtt"}
SECOND_SETTINGS = {"region_delay_s": "1", "dedup_ms": "200", "rx2_sf": "9", "rx_window": "0", "fcnt_check": "", "priority": "",
                   "second_delay_ms": "", "bridge": ""}  # fmt: skip
SECOND_DEVICES = 8
SECOND_P_RANGE_MS = (390, 530)
FIRST_EUI = 0xD15C000000000101

Step = tuple[dict[str, str], list[str]]  # variables, command


def commands(needed: dict[str, str], last: dict[str, str] | None) -> list[Step]:
    """The commands that change the settings from last to needed. last is None if it is not known."""
    changed = {name for name in DEFAULTS if last is None or needed[name] != last.get(name)}
    steps: list[Step] = []
    if changed & IN_FILES.keys():  # first: provision.py needs the server
        steps.append((variables_of(needed), ["bench/bench.sh", "up"]))
    provision = ["bench/.venv/bin/python", "bench/provision.py"]
    if changed - IN_FILES.keys() - {"priority"}:
        steps.append(({}, [
            *provision, "--update", "--devices", str(DEVICES),
            "--rx1-delay", needed["rx1_delay_s"], "--rx2-dr", str(12 - int(needed["rx2_sf"])),
            *(["--fcnt-check"] if needed["fcnt_check"] == "1" else []),
        ]))  # fmt: skip
    if "priority" in changed and needed["priority"]:  # it has no effect in a run with one gateway
        for gateway, priority in zip(GATEWAYS, needed["priority"].split(","), strict=True):
            steps.append(({}, [*provision, "--devices", "0", "--gateway-eui", gateway, "--priority", priority]))
    return steps


def variables_of(needed: dict[str, str]) -> dict[str, str]:
    """For docker-compose.yml of ChirpStack."""
    return {variable: form.format(needed[name]) for name, (variable, form) in IN_FILES.items()}


def execute(command: list[str], log: pathlib.Path, variables: dict[str, str] | None = None) -> None:
    """If this program is stopped, the command gets SIGTERM and time to put the network back."""
    with log.open("a", encoding="utf-8") as handle:
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=handle, stderr=subprocess.STDOUT,
                                   cwd=ROOT, env=os.environ | (variables or {}))  # fmt: skip
        try:
            code = process.wait()
        except BaseException:
            process.terminate()
            process.wait(30)
            raise
    if code != 0:
        raise subprocess.CalledProcessError(code, command)


def run_step(step: Step, log: pathlib.Path) -> None:
    variables, command = step
    with log.open("a", encoding="utf-8") as handle:
        handle.write(f"--- {' '.join([*(f'{name}={value}' for name, value in variables.items()), *command])}\n")
    execute(command, log, variables)


class Server:
    """execute is a parameter, so that the tests need no bench. log_folder: for the log of ChirpStack, as a
    path from the root of the repository. None: the log is not stored."""

    def __init__(self, path: pathlib.Path, execute: Callable[[Step], None] | None = None, log_folder: str | None = None) -> None:
        self.path = path
        self.log_folder = log_folder
        self.since = ""  # start of the log that belongs to the campaign
        self.execute = execute or (lambda step: run_step(step, path.with_name("server.log")))
        self.is_used = False
        self.is_warm = False
        self.attempts = 0  # since the last activation of the devices, which sets their counters to 0
        self.is_known = False  # the bridge of the container knows the gateway

    def last(self) -> dict[str, str] | None:
        try:
            content = json.loads(self.path.read_text(encoding="ascii"))
        except (OSError, ValueError):
            return None
        return content if isinstance(content, dict) and content.keys() == DEFAULTS.keys() else None

    def forget(self) -> None:
        """The settings are not known: the next run applies all of them."""
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text("{}\n", encoding="ascii")

    def save_log(self) -> None:
        """The log disappears with its container. It helps to explain a run, but it is not a result: an error
        (its text is in server.log) does not stop the campaign."""
        if self.log_folder is None or not self.since:
            return
        name = f"server-{datetime.datetime.now(datetime.UTC):%Y%m%dT%H%M%SZ}.log"
        try:
            self.execute(({}, ["bench/bench.sh", "log", f"{self.log_folder}/{name}", self.since]))
        except (OSError, subprocess.CalledProcessError):
            pass

    def apply(self, needed: dict[str, str]) -> None:
        steps = commands(needed, self.last())
        if not steps:
            return
        if any(command == ["bench/bench.sh", "up"] for _, command in steps):  # it can replace the container
            self.save_log()
        self.is_warm = False
        self.forget()  # also if a command fails or is stopped
        for step in steps:
            self.execute(step)
            if "--update" in step[1]:
                self.attempts = 0
        self.path.write_text(json.dumps(needed) + "\n", encoding="ascii")

    def first_counter(self) -> int:
        """The first frame counter of the next attempt, if the server checks the counters."""
        value = COUNTER_STEP * self.attempts
        self.attempts += 1
        return value

    def prepare(self, run: dict) -> int:
        """Before a run. After a change, and at the start of a campaign (the server can be new), 10
        uplinks that do not count: the first uplinks of a cold server can have another time p.
        The result: the first frame counter of the run."""
        if not self.is_used:
            self.forget()
        self.is_used = True
        needed = {name: str(run[name]) for name in DEFAULTS}
        if run.get("second_delay_ms", "") != "" and not needed["priority"]:
            needed["priority"] = "1,1"  # the run before can have other weights, and the server must know the second gateway
        has_check = needed["fcnt_check"] == "1"
        if has_check and int(run["uplinks"]) > COUNTER_STEP * int(run["devices"]):
            raise ValueError(f"more than {COUNTER_STEP} uplinks of one device: the counters of two runs would be the same")
        self.apply(needed)
        self.since = self.since or f"{datetime.datetime.now(datetime.UTC):%Y-%m-%dT%H:%M:%SZ}"
        if not self.is_warm:
            counter = [str(self.first_counter())] if has_check else []
            self.execute(({}, ["bench/run.sh", "warm-up", needed["rx1_delay_s"], *counter]))
            self.is_warm = self.is_known = True
        if run.get("bridge", "") != "gateway":
            self.is_known = True
        elif self.is_known:
            self.execute(({}, ["sleep", str(FORGET_S)]))
            self.is_known = False
        return self.first_counter() if has_check else 0

    def restore(self) -> None:
        if self.is_used:
            self.save_log()
            self.since = ""
            self.apply(DEFAULTS)


class SecondServer:
    """The Things Stack, with the same functions as Server. It listens on the address of ChirpStack, so only one of
    the two can run. It keeps the last 20 round trips of a gateway for 30 minutes, also those of the run before,
    and it chooses the window with them. So each attempt has a new gateway. name: one of SECOND."""

    def __init__(self, path: pathlib.Path, name: str, execute: Callable[[Step], None] | None = None) -> None:
        self.path = path  # the note about the settings of ChirpStack
        self.name = name
        self.execute = execute or (lambda step: run_step(step, path.with_name("server.log")))
        self.is_used = False
        self.is_ready = False
        self.attempts = 0  # since the start of the server, with the warm-up
        self.gateway_eui = ""  # of the last attempt

    def new_gateway(self, rx1_delay: str) -> None:
        self.gateway_eui = f"{FIRST_EUI + self.attempts:016x}"
        self.attempts += 1
        self.execute(({}, ["python3", "bench/tts/provision.py", "--devices", str(SECOND_DEVICES),
                           "--gateway-eui", self.gateway_eui, "--rx1-delay", rx1_delay]))  # fmt: skip

    def start(self, rx1_delay: str) -> None:
        """A new process, which knows no gateway, then 10 uplinks that do not count."""
        self.path.parent.mkdir(exist_ok=True)
        self.path.write_text("{}\n", encoding="ascii")  # ChirpStack stops: its settings are not known
        for command in (["bench/tts.sh", "down"], ["bench/bench.sh", "down"], ["bench/tts.sh", SECOND[self.name]]):
            self.execute(({}, command))
        self.attempts = 0
        self.new_gateway(rx1_delay)
        self.execute(({}, ["bench/run.sh", "warm-up", rx1_delay, "0", self.gateway_eui]))
        self.is_ready = True

    def prepare(self, run: dict) -> int:
        """Before each attempt. The result: the first frame counter, always 0."""
        self.is_used = True
        if not self.is_ready:
            self.start(str(run["rx1_delay_s"]))
        self.new_gateway(str(run["rx1_delay_s"]))
        return 0

    def forget(self) -> None:
        """The next attempt starts the server again."""
        self.is_ready = False

    def restore(self) -> None:
        """ChirpStack comes back, also if the other server does not stop correctly."""
        if self.is_used:
            self.is_ready = False
            try:
                self.execute(({}, ["bench/tts.sh", "down"]))
            finally:
                self.execute((variables_of(DEFAULTS), ["bench/bench.sh", "up"]))


def server_of(runs: list[dict]) -> str:
    """The server of a list: one of SECOND, or empty for ChirpStack. A wrong list is an error before the first run."""
    names = {run["server"] for run in runs}
    if len(names) != 1:
        raise ValueError(f"one server for all the runs of a list, and not {len(names)}")
    name = names.pop()
    if name and name not in SECOND:
        raise ValueError(f"unknown server: {name}")
    for run in runs if name else []:
        for column, value in SECOND_SETTINGS.items():
            if run[column] != value:
                raise ValueError(f"{run['run']}: {column} is '{run[column]}', and this server only has '{value}'")
        if int(run["devices"]) > SECOND_DEVICES:
            raise ValueError(f"{run['run']}: more than {SECOND_DEVICES} devices")
    return name


# --- The settings that a run shows ----------------------------------------

Order = tuple[float, int]  # seconds after the uplink, spreading factor


def orders_of_uplinks(packets: list[dict]) -> list[list[Order]]:
    """The orders of each uplink. packets: from validate.read_verbose(). An order belongs to the last uplink of the same
    device at the same gateway."""
    uplinks: dict[tuple[str, str], int] = {}
    last: dict[tuple[str, str], list[Order]] = {}
    found = []
    for packet in packets:
        fields = packet["fields"]
        device = packet["gateway"], fields.get("addr", "")
        if packet["type"] == "PUSH_DATA" and "addr" in fields:
            uplinks[device] = int(fields["tmst"])
            last[device] = []
            found.append(last[device])
        elif packet["type"] == "PULL_RESP" and device in uplinks:
            ticks = (int(fields["tmst"]) - uplinks[device]) % 2**32
            last[device].append((ticks / 10**6, int(fields["datr"].removeprefix("SF").split("BW")[0])))
    return found


def orders_of_capture(packets: list[dict]) -> collections.Counter:
    return collections.Counter(itertools.chain.from_iterable(orders_of_uplinks(packets)))


def text_of(orders: Iterable[Order]) -> str:
    return " + ".join(f"{delay:g} s SF{factor}" for delay, factor in orders)


def seen(packets: list[dict], commands_of_server: list[tuple[Order, ...]] | None) -> dict[str, str]:
    """Two columns of runs.csv: number of orders with each form. commands_of_server is None if there is no MQTT."""
    captured = {(order,): count for order, count in orders_of_capture(packets).items()}
    counts = {"seen_capture": captured, "seen_mqtt": collections.Counter(commands_of_server or [])}
    without = {"seen_mqtt": "none"} if commands_of_server is None else {}
    return {name: "; ".join(f"{count} x {text_of(key)}" for key, count in sorted(found.items())) for name, found in counts.items()} | without


def p_range_ms(run: dict) -> tuple[int, int]:
    """The server waits 1 s more for each second that the device has more than the region (F14). With random delays, p
    also contains those of the uplink and of the order, so the range is 3 standard errors of the median wider."""
    shift = 1000 * max(0, int(run["rx1_delay_s"]) - int(run["region_delay_s"])) + int(run["dedup_ms"]) - 200
    wider = 0
    if run.get("jitter_ms"):
        # Median of n values with a normal distribution: its standard error is sqrt(pi / 2) of the one of the mean.
        wider = math.ceil(3 * math.sqrt(math.pi / 2) * math.sqrt(2) * int(run["jitter_ms"]) / math.sqrt(int(run["uplinks"])))
    return P_RANGE_MS[0] + shift - wider, P_RANGE_MS[1] + shift + wider


def wrong_p(p_ms: str, low: int, high: int) -> list[str]:
    if p_ms and low <= float(p_ms) <= high:
        return []
    return [f"setting: median of p: {p_ms or 'none'} ms, expected {low} to {high} ms"]


def wrong_orders(captured: collections.Counter, expected: tuple[Order, ...]) -> list[str]:
    others = [order for order in captured if order not in expected]
    if captured and not others:
        return []
    return [f"setting: orders of the capture: {text_of(sorted(others)) or 'none'}, expected {text_of(expected)}"]


def wrong_settings(run: dict, packets: list[dict], commands_of_server: list[tuple[Order, ...]] | None, p_ms: str) -> list[str]:
    """The settings of the run that are not those of the server. At a small delay no order goes to RX2, so
    the capture alone cannot show each setting: ChirpStack gives all the windows to MQTT at once. The second
    server has no MQTT here, and it chooses one window for each uplink."""
    rx1, rx2 = (int(run["rx1_delay_s"]), RX1_SF), (int(run["rx1_delay_s"]) + 1, int(run["rx2_sf"]))
    if run.get("server", "") in SECOND:
        several = sum(len(orders) > 1 for orders in orders_of_uplinks(packets))
        found = wrong_orders(orders_of_capture(packets), (rx1, rx2))
        found += [f"setting: uplinks with two orders or more: {several}"] if several else []
        return found + wrong_p(p_ms, *SECOND_P_RANGE_MS)
    commands_of_server = commands_of_server or []
    expected = {"0": (rx1, rx2), "1": (rx1,), "2": (rx2,)}[str(run["rx_window"])]
    captured = orders_of_capture(packets)
    found = wrong_orders(captured, expected)
    if expected == (rx1, rx2) and captured[rx2] > captured[rx1]:
        # Also with losses: the bridge sends the order for RX2 only after the refusal of the one for RX1.
        found.append(f"setting: orders for RX2 alone: {captured[rx2]}, and {captured[rx1]} for RX1")
    others = sorted({command for command in commands_of_server if command != expected})
    if others or not commands_of_server:
        texts = [text_of(command) for command in others]
        found.append(f"setting: orders of the server: {', '.join(texts) or 'none'}, expected {text_of(expected)}")
    return found + wrong_p(p_ms, *p_range_ms(run))
