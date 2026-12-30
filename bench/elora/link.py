#!/usr/bin/env python3
"""link.py - one run of the emulator ELoRa behind a link with a delay, without root rights.

ELoRa simulates LoRaWAN devices, the radio channel and gateways, and sends the traffic of its
gateways to a real network server through a TAP device. A TAP device needs root rights, so this
program starts the emulator in a private network namespace, where a normal user has them.
Nothing connects this namespace with the computer, except the relay of this program:

    namespace:  ELoRa  <-- TAP device elora0 -->  sockets of the namespace
    computer:   relay: each datagram waits the delay, then goes to the server (UDP 1700)
                TCP, only for the registration of the devices: no delay

The program downlinkscope captures on elora0, on the side of the gateway, as on the bench.

Usage: bench/elora/link.py --delay-ms D --minutes M --number N FOLDER
N gives the random numbers and the EUI of the gateway: use each number one time only, because
the server keeps the round trips of a gateway for 30 minutes.
Files in FOLDER: capture.pcap, table.csv, summary.txt, last.txt, emulator.txt, run.json
"""

import argparse
import heapq
import json
import os
import pathlib
import select
import signal
import socket
import subprocess
import sys
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVER = "10.10.4.10"
UDP_PORT, HTTP_PORT = 1700, 1885
TAP = "elora0"
LEAD_TIME_MS = 32.5  # ELoRa has the queue of packet_forwarder, with a delay of 30 ms and not 40 ms
DEVICES, RANGE_M = 60, 300


# --- The relay, in the network of the computer ----------------------------


def copy(source: socket.socket, target: socket.socket) -> None:
    """One direction of a TCP connection, until its end."""
    try:
        while data := source.recv(65536):
            target.sendall(data)
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass  # the other side closed the connection


def connect(client: socket.socket, server: tuple[str, int]) -> None:
    with client, socket.create_connection(server, timeout=10) as far:
        far.settimeout(None)
        back = threading.Thread(target=copy, args=(far, client))
        back.start()
        copy(client, far)
        back.join()


def relay(udp: socket.socket, tcp: socket.socket, server: str, delay_s: float, is_running) -> None:
    """udp and tcp are sockets of the namespace. Each address of the emulator gets its own socket to the
    server, because a gateway has one for the uplinks and one for the orders."""
    waiting: list = []  # (time, number, socket, address or None, data)
    number = 0
    far: dict[tuple, socket.socket] = {}
    clients: dict[socket.socket, tuple] = {}
    while is_running():
        left = 0.2
        if waiting:
            left = min(left, max(0.0, waiting[0][0] - time.monotonic()))
        for ready in select.select([udp, tcp, *clients], [], [], left)[0]:
            if ready is tcp:
                client = tcp.accept()[0]
                threading.Thread(target=connect, args=(client, (server, HTTP_PORT)), daemon=True).start()
                continue
            try:
                data, address = ready.recvfrom(65535)
            except ConnectionRefusedError:
                continue  # the server does not listen: the capture shows it as datagrams without an answer
            due = time.monotonic() + delay_s
            number += 1
            if ready is udp:
                if address not in far:
                    far[address] = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    far[address].connect((server, UDP_PORT))
                    clients[far[address]] = address
                heapq.heappush(waiting, (due, number, far[address], None, data))
            else:
                heapq.heappush(waiting, (due, number, udp, clients[ready], data))
        while waiting and waiting[0][0] <= time.monotonic():
            _, _, target, address, data = heapq.heappop(waiting)
            try:
                target.sendto(data, address) if address else target.send(data)
            except OSError:
                pass  # the emulator or the server is gone
    for each in clients:
        each.close()


# --- The emulator and the capture, in the namespace -----------------------


def stop(number: int, _frame) -> None:
    """For SIGTERM: leave the program through each 'finally'. A second signal does not disturb the end."""
    signal.signal(number, signal.SIG_IGN)
    raise SystemExit(128 + number)


def is_ready(process: subprocess.Popen) -> bool:
    """downlinkscope catches SIGINT when its capture is open."""
    for _ in range(200):
        text = pathlib.Path(f"/proc/{process.pid}/status").read_text()
        caught = next(line.split()[1] for line in text.splitlines() if line.startswith("SigCgt"))
        if int(caught, 16) >> (signal.SIGINT - 1) & 1:
            return True
        if process.poll() is not None:
            return False
        time.sleep(0.05)
    return False


def hide_key(log: pathlib.Path, key_file: pathlib.Path) -> None:
    """The emulator gets the API key of the server, and it is not our program: its log must not contain the key."""
    key, text = key_file.read_bytes().strip(), log.read_bytes()
    if key and key in text:
        log.write_bytes(text.replace(key, b"(key)"))


def inside(args: argparse.Namespace) -> int:
    for command in ("link set lo up", f"tuntap add dev {TAP} mode tap", f"link set {TAP} up"):
        subprocess.run(["ip", *command.split()], check=True)
    udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    udp.bind(("0.0.0.0", UDP_PORT))
    tcp = socket.create_server(("127.0.0.1", HTTP_PORT))
    with socket.socket(fileno=args.inside) as channel:
        socket.send_fds(channel, [str(os.getpid()).encode()], [udp.fileno(), tcp.fileno()])
    udp.close()
    tcp.close()

    folder = args.folder
    command = [args.tool, "-i", TAP, "-w", folder / "capture.pcap", "-o", folder / "table.csv", "-s", "-d", "-m", str(LEAD_TIME_MS), "-R", "1"]
    with open(folder / "summary.txt", "w") as out, open(folder / "last.txt", "w") as last:
        tool = subprocess.Popen(command, stdout=out, stderr=last)
    if not is_ready(tool):
        tool.kill()  # nobody else stops it
        tool.wait()
        print(f"link.py: error: the capture did not start: {(folder / 'last.txt').read_text()}", file=sys.stderr)
        return 1
    build = args.emulator.parents[3]  # build/contrib/elora/examples/PROGRAM
    env = os.environ | {"THE_THINGS_STACK_API_TOKEN_FILE": str(args.key_file), "LD_LIBRARY_PATH": str(build / "lib")}
    command = [args.emulator, "--apiAddr=127.0.0.1", f"--apiPort={HTTP_PORT}", f"--destPort={UDP_PORT}", f"--tapName={TAP}", f"--devices={args.devices}",
               f"--range={args.range}", f"--periods={args.minutes / 60}", "--real=true", f"--RngRun={args.number}"]  # fmt: skip
    try:
        with open(folder / "emulator.txt", "w") as log:
            state = subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=60 * args.minutes + 120).returncode
    finally:  # also after Ctrl-C, SIGTERM or a timeout: the capture must not stay alone
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        tool.send_signal(signal.SIGINT)
        hide_key(folder / "emulator.txt", args.key_file)
        result = tool.wait(timeout=20)
    return 2 * result + (state != 0)


# --------------------------------------------------------------------------


def parse() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("folder", type=pathlib.Path)
    parser.add_argument("--delay-ms", type=float, required=True, help="delay in each direction")
    parser.add_argument("--minutes", type=float, default=5)
    parser.add_argument("--number", type=int, required=True, help="1 to 126, a new one for each run")
    parser.add_argument("--devices", type=int, default=DEVICES)
    parser.add_argument("--range", type=int, default=RANGE_M, help="radius of the disk with the devices, in metres")
    parser.add_argument("--server", default=SERVER)
    parser.add_argument("--emulator", type=pathlib.Path, default=ROOT / "bench/elora/.build/ns-3/build/contrib/elora/examples/ns3.49-elora-tts-example-optimized")
    parser.add_argument("--tool", type=pathlib.Path, default=ROOT / "build/downlinkscope")
    parser.add_argument("--key-file", type=pathlib.Path, default=ROOT / "bench/tts/.api_key")
    parser.add_argument("--inside", type=int, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.number <= 126:
        parser.error("--number must be from 1 to 126")  # it is also the first byte of the EUI and of the addresses
    return args


def main() -> int:
    args = parse()
    signal.signal(signal.SIGTERM, stop)
    if args.inside is not None:
        return inside(args)
    args.folder.mkdir(parents=True, exist_ok=True)
    here, there = socket.socketpair()
    command = ["unshare", "--map-root-user", "--net", "--kill-child", "--fork", sys.executable, __file__, *sys.argv[1:], "--inside", str(there.fileno())]
    begin = time.time()
    with subprocess.Popen(command, pass_fds=[there.fileno()]) as process:
        there.close()
        here.settimeout(20)
        child = b""
        try:
            try:
                child, numbers, _, _ = socket.recv_fds(here, 64, 2)
            except TimeoutError:
                numbers = []
            if len(numbers) == 2:
                udp, tcp = (socket.socket(fileno=number) for number in numbers)
                relay(udp, tcp, args.server, args.delay_ms / 1000, lambda: process.poll() is None)
            state = process.wait()
        except BaseException:  # the program in the namespace stops the emulator and the capture, and 'with' waits for it
            if process.poll() is None:
                os.kill(int(child), signal.SIGTERM) if child else process.kill()
            raise
    run = {"delay_ms": args.delay_ms, "minutes": args.minutes, "number": args.number, "devices": args.devices, "range_m": args.range,
           "lead_time_ms": LEAD_TIME_MS, "begin": int(begin), "seconds": round(time.time() - begin), "exit": state}  # fmt: skip
    (args.folder / "run.json").write_text(json.dumps(run, indent=1) + "\n")
    return state


if __name__ == "__main__":
    sys.exit(main())
