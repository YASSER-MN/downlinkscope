#!/usr/bin/env python3
"""tcp_link.py - the prediction of E22: the bridge on the gateway, and a link that loses packets.

With the bridge on the gateway, the slow link carries the MQTT connection of the bridge: TCP, and not UDP. TCP sends a lost
segment again, after a time that it calculates from the round trip. So the answer is late, and it is lost only if it is too
late. The equations of the specification (section 2) do not have this time. This program measures it with the TCP of Linux,
without the bench:

  - two network namespaces with one TUN device each. This program is the link between them: each packet arrives after the
    time d, or it is lost with the probability q. The two directions are independent, as with netem in the bench;
  - one TCP connection for each run. The gateway side connects and subscribes, and waits as run.sh. Then it sends 50 uplinks,
    one each 2.2 s. The other side answers each one after the time p, a measured value of a run in FOLDER. The gateway
    side reports the result at once, as the bridge does;
  - the order arrives at the time t after its uplink. RX1 if t + k + m < R, else RX2 if t + p2 + k + m < R + 1 s, else LOST.

The output is a table: the rate of each result, and the range that contains the rate of five runs in 95 % of the cases. The
rates are a matter of chance, and the TCP is the one of this computer. So a second start gives nearly the same rates and
not the same file, and 'make predictions' does not make this file again.

Usage: tcp_link.py FOLDER [--delays 100 380 600] [--losses 1 5 10] [--runs 200] [--uplinks 50]
Needs Linux, the program ip and the right to make user namespaces, but no root rights. Time: 2.5 minutes for each setting.
Only the standard library is necessary.
"""

import argparse
import asyncio
import contextlib
import csv
import fcntl
import heapq
import itertools
import os
import pathlib
import random
import select
import signal
import socket
import struct
import subprocess
import sys
import time

from measures import median
from model import measured_runs

ADDRESSES = ("10.10.1.2", "10.10.2.2")  # the gateway, and the side of the server, as in the bench
PORT = 21883
CONGESTION_CONTROL = pathlib.Path("/proc/sys/net/ipv4/tcp_congestion_control")
TUNSETIFF, IFF_TUN, IFF_NO_PI = 0x400454CA, 0x0001, 0x1000
R_S, M_S = 1.0, 0.0425
GAP_S = 2.2
AFTER_S = 15.0  # after the last uplink: a segment that is lost several times in a row arrives late
UP, DOWN, REPORT, SMALL = 250, 200, 130, 40  # bytes: always less than one segment
RESULTS = ("rx1", "rx2", "lost")
RUNS_OF_CAMPAIGN, CAMPAIGNS, SEED = 5, 10_000, 20261229


def pause_s(delay_s: float) -> float:
    """From the connection to the first uplink, as in bench/run.sh: the subscription crosses the link, perhaps several times."""
    return 6 * delay_s + 16


# --- The two ends ---------------------------------------------------------


def enter_namespace(side: int, link: socket.socket) -> None:
    """A network with only this side of the link. The other process gets the TUN device."""
    user, group = os.getuid(), os.getgid()
    os.unshare(os.CLONE_NEWUSER | os.CLONE_NEWNET)
    pathlib.Path("/proc/self/setgroups").write_text("deny", encoding="ascii")
    pathlib.Path("/proc/self/uid_map").write_text(f"0 {user} 1", encoding="ascii")
    pathlib.Path("/proc/self/gid_map").write_text(f"0 {group} 1", encoding="ascii")
    device = os.open("/dev/net/tun", os.O_RDWR | os.O_NONBLOCK)
    fcntl.ioctl(device, TUNSETIFF, struct.pack("16sH", b"tun0", IFF_TUN | IFF_NO_PI))
    for command in (f"addr add {ADDRESSES[side]} peer {ADDRESSES[1 - side]} dev tun0", "link set tun0 up", "link set lo up"):
        subprocess.run(["ip", *command.split()], check=True)
    if CONGESTION_CONTROL.read_text(encoding="ascii").strip() != "cubic":  # the default of Linux, and of the computers of the bench
        CONGESTION_CONTROL.write_text("cubic", encoding="ascii")
    socket.send_fds(link, [b"tun"], [device])


async def messages(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, quick: bool):
    """The first word and the number of each line. quick: acknowledge at once, as bench/relay.py."""
    sock = writer.get_extra_info("socket")
    with contextlib.suppress(OSError):  # the other side is gone
        while line := await reader.readline():
            if quick:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_QUICKACK, 1)
            word, number, _ = line.split(b" ", 2)
            yield word, int(number)


def message(word: bytes, number: int, size: int) -> bytes:
    return b"%s %d " % (word, number) + b"." * size + b"\n"


async def server_side(p_of_runs: list[list[int]]) -> None:
    generator = random.Random(SEED)

    async def answer(writer: asyncio.StreamWriter, number: int, p_us: int) -> None:
        await asyncio.sleep(p_us / 10**6)
        writer.write(message(b"down", number, DOWN))

    async def connection(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        values, tasks = generator.choice(p_of_runs), set()
        async for word, number in messages(reader, writer, quick=True):
            if word == b"up":
                tasks.add(asyncio.create_task(answer(writer, number, values[number % len(values)])))
            elif word in (b"connect", b"subscribe"):
                writer.write(message(b"yes", number, SMALL))
        for task in tasks:
            task.cancel()
        writer.close()

    server = await asyncio.start_server(connection, ADDRESSES[1], PORT, backlog=1000)
    async with server:
        await server.serve_forever()


async def gateway_side(delay_s: float, runs: int, uplinks: int) -> list[list[float | None]]:
    """For each run: the time from each uplink to its order in s, or None if it did not arrive."""

    async def one_run(index: int) -> list[float | None]:
        await asyncio.sleep(index * GAP_S / runs)  # the uplinks of the runs have different moments
        reader, writer = await asyncio.open_connection(ADDRESSES[1], PORT)
        sent, arrived = [0.0] * uplinks, [None] * uplinks
        connected = asyncio.Event()

        async def read() -> None:
            async for word, number in messages(reader, writer, quick=False):
                if word == b"down":
                    arrived[number] = time.monotonic() - sent[number]
                    writer.write(message(b"report", number, REPORT))
                elif not connected.is_set():
                    connected.set()
                    writer.write(message(b"subscribe", 0, SMALL))

        task = asyncio.create_task(read())
        writer.write(message(b"connect", 0, SMALL))
        await connected.wait()
        start = time.monotonic() + pause_s(delay_s)
        for number in range(uplinks):
            await asyncio.sleep(start + number * GAP_S - time.monotonic())
            sent[number] = time.monotonic()
            writer.write(message(b"up", number, UP))
        await asyncio.sleep(AFTER_S)
        task.cancel()
        writer.transport.abort()  # at once: a normal end waits for the segments that are still lost
        with contextlib.suppress(OSError):
            await writer.wait_closed()
        return arrived

    return await asyncio.gather(*(one_run(index) for index in range(runs)))


# --- The link -------------------------------------------------------------


def forward(devices: list[int], delay_s: float, loss: float, generator: random.Random, stop: int) -> float:
    """Move the packets until there is something to read in stop. The result: how late the latest packet was, in s."""
    poll = select.epoll()
    for file in (*devices, stop):
        poll.register(file, select.EPOLLIN)
    waiting: list[tuple[float, int, int, bytes]] = []
    numbers, latest = itertools.count(), 0.0
    while True:
        ready = [file for file, _ in poll.poll(max(0.0, waiting[0][0] - time.monotonic()) if waiting else None)]
        if stop in ready:
            return latest
        for file in ready:
            with contextlib.suppress(BlockingIOError):
                while True:
                    packet = os.read(file, 2000)
                    if generator.random() >= loss:
                        heapq.heappush(waiting, (time.monotonic() + delay_s, next(numbers), 1 - devices.index(file), packet))
        now = time.monotonic()
        while waiting and waiting[0][0] <= now:
            due, _, side, packet = heapq.heappop(waiting)
            latest = max(latest, now - due)
            os.write(devices[side], packet)


def child(work, *arguments) -> tuple[int, socket.socket]:
    """A process with its own namespace. The result: its number, and the socket that gets the TUN device, then the output."""
    here, there = socket.socketpair()
    pid = os.fork()
    if pid:
        there.close()
        return pid, here
    status = 1
    try:
        here.close()
        work(there, *arguments)
        status = 0
    except (OSError, subprocess.CalledProcessError) as exc:
        print(f"tcp_link.py: error: {exc}", file=sys.stderr, flush=True)
    finally:
        os._exit(status)


def run_gateway(link: socket.socket, delay_s: float, runs: int, uplinks: int) -> None:
    enter_namespace(0, link)
    link.recv(1)  # the other side is ready
    result = asyncio.run(gateway_side(delay_s, runs, uplinks))
    text = "\n".join(" ".join("-" if value is None else f"{value:.6f}" for value in run) for run in result)
    link.sendall(text.encode("ascii"))


def run_server(link: socket.socket, p_of_runs: list[list[int]]) -> None:
    enter_namespace(1, link)
    asyncio.run(server_side(p_of_runs))


def arrivals(delay_ms: int, loss_pct: float, runs: int, uplinks: int, p_of_runs: list[list[int]]) -> tuple[list[list[float | None]], float]:
    """All the runs of one setting at the same time, each with its own connection."""
    gateway, first = child(run_gateway, delay_ms / 1000, runs, uplinks)
    server, second = child(run_server, p_of_runs)
    try:
        devices = [socket.recv_fds(link, 10, 1)[1][0] for link in (first, second)]
        time.sleep(1)  # the server listens
        first.send(b".")
        latest = forward(devices, delay_ms / 1000, loss_pct / 100, random.Random(f"{SEED} {delay_ms} {loss_pct}"), first.fileno())
        text = b""
        while part := first.recv(65536):
            text += part
    finally:
        for pid in (gateway, server):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
            os.waitpid(pid, 0)
    return [[None if value == "-" else float(value) for value in line.split()] for line in text.decode("ascii").splitlines()], latest


# --- The table ------------------------------------------------------------


def result_of(arrival_s: float | None, k_s: float, p2_s: float) -> str:
    if arrival_s is not None and arrival_s + k_s + M_S < R_S:
        return "rx1"
    if arrival_s is not None and arrival_s + p2_s + k_s + M_S < R_S + 1:
        return "rx2"
    return "lost"


def range_of_campaign(rates: list[float], generator: random.Random) -> tuple[float, float]:
    means = sorted(sum(generator.choices(rates, k=RUNS_OF_CAMPAIGN)) / RUNS_OF_CAMPAIGN for _ in range(CAMPAIGNS))
    return means[round(0.025 * (CAMPAIGNS - 1))], means[round(0.975 * (CAMPAIGNS - 1))]


def table_line(delay_ms: int, loss_pct: float, runs: list[list[float | None]], k_s: float, p2_s: float) -> dict[str, str]:
    generator = random.Random(SEED)
    line = {"delay_ms": f"{delay_ms}", "loss_pct": f"{loss_pct:g}"}
    results = [[result_of(value, k_s, p2_s) for value in run] for run in runs]
    for name in RESULTS:
        rates = [100 * run.count(name) / len(run) for run in results]
        values = (sum(rates) / len(rates), *range_of_campaign(rates, generator))
        line |= {f"{name}{part}_pct": f"{value:.1f}" for part, value in zip(("", "_low", "_high"), values, strict=True)}
    return line


def main() -> int:
    parser = argparse.ArgumentParser(description="Prediction of E22: the TCP of Linux on a link that loses packets")
    parser.add_argument("folder", type=pathlib.Path, help="runs with the time p of the server, for example data/e20/runs")
    parser.add_argument("--delays", type=int, nargs="+", default=[100, 380, 600], metavar="MS")
    parser.add_argument("--losses", type=float, nargs="+", default=[1, 5, 10], metavar="PCT")
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--uplinks", type=int, default=50)
    args = parser.parse_args()
    measured = measured_runs([args.folder])
    k_s, p2_s = (median(values) / 10**6 for values in (measured.k, measured.p2))
    writer = None
    for delay_ms, loss_pct in itertools.product(args.delays, args.losses):
        runs, latest = arrivals(delay_ms, loss_pct, args.runs, args.uplinks, measured.p)
        if len(runs) != args.runs:
            print("tcp_link.py: error: the gateway side stopped before its end", file=sys.stderr)
            return 1
        line = table_line(delay_ms, loss_pct, runs, k_s, p2_s)
        if writer is None:
            writer = csv.DictWriter(sys.stdout, list(line), lineterminator="\n")
            writer.writeheader()
        writer.writerow(line)
        sys.stdout.flush()
        print(f"{delay_ms} ms, {loss_pct:g} %: {args.runs * args.uplinks} uplinks, no packet of the link later than {latest * 1000:.1f} ms", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
