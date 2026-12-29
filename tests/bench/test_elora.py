#!/usr/bin/env python3
"""test_elora.py - tests of bench/elora/: the relay with a delay, the checks of a run and its table.

No emulator, no server and no root rights are necessary. Only the standard library.
Usage: test_elora.py (from the root of the repository)
"""

import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "bench/elora"), str(ROOT / "bench")]
sys.dont_write_bytecode = True

import experiment  # noqa: E402
import link  # noqa: E402

LAST = "downlinkscope: 90 datagrams, 0 malformed; 38 packets, 0 malformed; 0 dropped by the kernel\n"
SUMMARY = """Gateway 0065000000000001: 19 uplinks, 19 with a round trip, 19 with an order
                           min        5 %       50 %       95 %        max
  Round trip in ms     700.749    700.749    700.927    701.784    701.784
  Server in ms         412.615    412.615    433.016    474.308    474.308
"""


def row(name: str, rx1: str = "", rx1_answer: str = "", rx2: str = "", rx2_answer: str = "", complete: str = "1", wait_ms: int = 0) -> dict:
    """A line of the table of the tool. rx1, rx2: the margins. wait_ms: the wait of the uplink in the gateway."""
    return {"time_s": f"7.{wait_ms:03}000", "tmst": "7000000", "class": name, "complete": complete, "rx1_margin_ms": rx1, "rx1_answer": rx1_answer,
            "rx2_margin_ms": rx2, "rx2_answer": rx2_answer, "rx2_arrival_ms": "1.000" if rx2 else ""}  # fmt: skip


class Relay(unittest.TestCase):
    def setUp(self) -> None:
        self.server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.server.bind(("127.0.0.1", 0))
        link.UDP_PORT = self.server.getsockname()[1]
        self.near = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.near.bind(("127.0.0.1", 0))
        tcp = socket.create_server(("127.0.0.1", 0))
        self.runs = True
        self.thread = threading.Thread(target=link.relay, args=(self.near, tcp, "127.0.0.1", 0.05, lambda: self.runs))
        self.thread.start()
        self.addCleanup(self.stop, tcp)

    def stop(self, tcp: socket.socket) -> None:
        self.runs = False
        self.thread.join()
        for each in (self.server, self.near, tcp):
            each.close()

    def test_each_direction_has_the_delay_and_each_client_gets_its_answer(self) -> None:
        clients = [socket.socket(socket.AF_INET, socket.SOCK_DGRAM) for _ in range(2)]
        begin = time.monotonic()
        for number, client in enumerate(clients):
            client.settimeout(2)
            client.sendto(b"up %d" % number, self.near.getsockname())
        self.server.settimeout(2)
        seen = {}
        for _ in clients:
            data, address = self.server.recvfrom(100)
            self.assertGreaterEqual(time.monotonic() - begin, 0.05)
            seen[data] = address
        self.assertEqual(len(set(seen.values())), 2)  # one socket for each address of the emulator
        for data, address in seen.items():
            self.server.sendto(b"answer to " + data, address)
        for number, client in enumerate(clients):
            self.assertEqual(client.recv(100), b"answer to up %d" % number)
            client.close()
        self.assertGreaterEqual(time.monotonic() - begin, 0.1)

    def test_the_order_of_the_datagrams_stays(self) -> None:
        client = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        for number in range(50):
            client.sendto(b"%d" % number, self.near.getsockname())
        self.server.settimeout(2)
        self.assertEqual([int(self.server.recv(100)) for _ in range(50)], list(range(50)))
        client.close()


class Emulator(unittest.TestCase):
    def test_no_key_in_the_log(self) -> None:
        """The emulator gets the key of the server, and nobody knows what it writes in its log."""
        folder = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        log, key_file = folder / "emulator.txt", folder / "key"
        key_file.write_text("NNSXS.ABC.DEF\n")
        for before, after in (("a NNSXS.ABC.DEF b\nNNSXS.ABC.DEF\n", "a (key) b\n(key)\n"), ("nothing\n", "nothing\n")):
            log.write_text(before)
            link.hide_key(log, key_file)
            self.assertEqual(log.read_text(), after)


# Ubuntu 24.04 does not permit it to a normal user. elora.sh gives the command that changes this.
HAS_NAMESPACE = subprocess.run(["unshare", "--map-root-user", "--net", "true"], check=False, capture_output=True).returncode == 0


@unittest.skipUnless(HAS_NAMESPACE, "this computer permits no private network namespace to a normal user")
class Stop(unittest.TestCase):
    """SIGTERM only for one program: the emulator, the capture and link.py stop too. The namespace is a real one, and three
    small programs take the place of ip (no TAP device), of the emulator and of the tool."""

    PROGRAM = """#!/usr/bin/env python3
import os, pathlib, signal, sys, time
signal.signal(signal.SIGINT, signal.default_int_handler)  # as downlinkscope does it. A shell starts a program in the background without this signal
path = pathlib.Path(sys.argv[0]).resolve()
path.with_name(path.name + ".new").write_text(str(os.getpid()))
path.with_name(path.name + ".new").rename(path.with_name(path.name + ".pid"))
try:
    time.sleep(60)
except KeyboardInterrupt:
    pass
"""

    def setUp(self) -> None:
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.emulator = self.root / "build/contrib/elora/examples/emulator"
        self.emulator.parent.mkdir(parents=True)
        (self.root / "bin").mkdir()
        (self.root / "key").write_text("NNSXS.ABC.DEF\n")
        for path, text in ((self.emulator, self.PROGRAM), (self.root / "tool", self.PROGRAM), (self.root / "bin/ip", "#!/bin/sh\n")):
            path.write_text(text)
            path.chmod(0o755)
        self.arguments = ["--delay-ms", "0", "--minutes", "1", "--number", "1", "--server", "127.0.0.1", "--tool", self.root / "tool",
                          "--emulator", self.emulator, "--key-file", self.root / "key"]  # fmt: skip
        self.addCleanup(self.kill_all)

    def kill_all(self) -> None:
        for path in self.root.rglob("*.pid"):
            if pathlib.Path("/proc", path.read_text()).exists():
                os.kill(int(path.read_text()), signal.SIGKILL)

    def check(self, *command) -> None:
        """Start the command, wait for the two programs, send SIGTERM to the command only."""
        environment = os.environ | {"PATH": f"{self.root}/bin:{os.environ['PATH']}"}
        with open(self.root / "output", "w") as output:
            process = subprocess.Popen([sys.executable, "-B", *command], env=environment, stdout=output, stderr=subprocess.STDOUT)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        files = [self.emulator.with_name("emulator.pid"), self.root / "tool.pid"]
        end = time.monotonic() + 15
        while not all(path.exists() for path in files) and time.monotonic() < end:
            time.sleep(0.05)
        self.assertTrue(all(path.exists() for path in files), (self.root / "output").read_text())
        process.terminate()
        self.assertNotEqual(process.wait(15), 0)
        self.assertEqual([path.name for path in files if pathlib.Path("/proc", path.read_text()).exists()], [])

    def test_link(self) -> None:
        self.check(ROOT / "bench/elora/link.py", *self.arguments, self.root / "run")

    def test_experiment(self) -> None:
        """The signal goes to experiment.py, two programs above the emulator. elora.sh becomes experiment.py with 'exec'."""
        text = (f"import sys, pathlib\nsys.path.insert(0, {str(ROOT / 'bench/elora')!r})\nimport experiment\n"
                f"experiment.ROOT = pathlib.Path({str(self.root)!r})\nexperiment.git = lambda *_: 'commit'\n"
                f"experiment.waits_for_publication = lambda *_: False\nexperiment.EXTRA = {[str(each) for each in self.arguments[6:]]!r}\n"
                "sys.argv = ['experiment.py', 'pilot4']\nmeasure = experiment.measure\n"
                "experiment.measure = lambda run, folder, number, server: measure(run, folder, number, experiment.EXTRA)\n"
                "sys.exit(experiment.main())\n")  # fmt: skip
        (self.root / "start.py").write_text(text)
        self.check(self.root / "start.py")


class Script(unittest.TestCase):
    """elora.sh with two small repositories in the place of ns-3 and of ELoRa."""

    def setUp(self) -> None:
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.ns3 = self.root / "bench/elora/.build/ns-3"
        self.elora = self.ns3 / "contrib/elora"

    def git(self, folder: pathlib.Path, *arguments: str) -> str:
        names = {f"GIT_{person}_{part}": "nobody" for person in ("AUTHOR", "COMMITTER") for part in ("NAME", "EMAIL")}
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": "/dev/null"} | names
        return subprocess.run(["git", "-C", folder, *arguments], check=True, capture_output=True, text=True, env=env).stdout.strip()

    def script(self, *arguments: str, code: int = 0, path: str = "") -> str:
        """path: a folder with programs that come before the real ones."""
        env = os.environ | {"PATH": f"{path}:{os.environ['PATH']}" if path else os.environ["PATH"]}
        result = subprocess.run(["bash", self.root / "bench/elora.sh", *arguments], check=False, capture_output=True, text=True, env=env)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def build(self) -> None:
        text = (ROOT / "bench/elora.sh").read_text(encoding="utf-8")
        for folder, name, version in ((self.ns3, "NS3", "3.49"), (self.elora, "ELORA", "0.3.0")):
            folder.mkdir(parents=True)
            (folder / "VERSION").write_text(version + "\n", encoding="ascii")
            self.git(folder, "init", "--quiet")
            self.git(folder, "add", "VERSION")
            self.git(folder, "commit", "--quiet", "--message", version)
            line = next(line for line in text.splitlines() if line.startswith(f"readonly {name}_COMMIT="))
            text = text.replace(line, f'readonly {name}_COMMIT="{self.git(folder, "rev-parse", "HEAD")}"')
        (self.root / "bench/elora.sh").write_text(text, encoding="utf-8")

    def test_versions(self) -> None:
        self.build()
        self.assertRegex(self.script("versions"), r"\Ans-3 3\.49 [0-9a-f]{40}\nELoRa 0\.3\.0 [0-9a-f]{40}\n\Z")

    def test_other_files(self) -> None:
        """A changed file, a new file and another commit are not the emulator of the other team."""
        self.build()
        for name, text in (("VERSION", "are modified"), ("new.cc", "new files")):
            before = (self.elora / name).read_bytes() if (self.elora / name).exists() else None
            (self.elora / name).write_text("0.3.0 or not\n", encoding="ascii")
            self.assertIn(text, self.script("versions", code=1))
            (self.elora / name).write_bytes(before) if before else (self.elora / name).unlink()
        self.git(self.elora, "commit", "--quiet", "--allow-empty", "--message", "other")
        self.assertIn("ELoRa is not at its commit", self.script("versions", code=1))

    def test_build_that_was_interrupted(self) -> None:
        """Without its own repository, git answers for the folder above."""
        self.build()
        (self.elora / ".git").rename(self.elora / "git")
        self.assertIn("ELoRa is not at its commit", self.script("versions", code=1))

    def test_no_namespace(self) -> None:
        """Ubuntu 24.04: before, each run failed three times, and the only reason was a missing table.csv."""
        self.build()
        (self.root / "bin").mkdir()
        unshare = self.root / "bin/unshare"
        for code in (1, 0):
            unshare.write_text(f"#!/bin/sh\nexit {code}\n", encoding="ascii")
            unshare.chmod(0o755)
            output = self.script("pilot4", code=1, path=str(self.root / "bin"))
            self.assertEqual("sudo sysctl kernel.apparmor_restrict_unprivileged_userns=0" in output, code == 1, output)
        self.assertIn("downlinkscope is old or missing", output)  # the next check
        unshare.write_text("#!/bin/sh\nexit 1\n", encoding="ascii")
        self.assertIn("private network namespace", self.script("build", code=1, path=str(self.root / "bin")))

    def test_usage(self) -> None:
        (self.root / "bench").mkdir()
        (self.root / "bench/elora.sh").write_bytes((ROOT / "bench/elora.sh").read_bytes())
        self.assertIn("Usage: bench/elora.sh", self.script(code=2))
        self.assertIn("elora.sh build", self.script("versions", code=1))


class Publication(unittest.TestCase):
    def test_no_run_before_the_publication(self) -> None:
        """The question comes first: no run, no folder, and no other reason."""
        run = mock.Mock(side_effect=AssertionError("a run started"))
        for name, waits in (("e18", True), ("pilot4", False)):
            self.assertEqual(bool(experiment.waits_for_publication(name, pathlib.Path("/dev/null"))), waits)
        with mock.patch.multiple(experiment, waits_for_publication=lambda *_: True, measure=run, git=run):
            with self.assertRaisesRegex(SystemExit, "section 16"):
                experiment.campaign("e18", [])


class Table(unittest.TestCase):
    def test_count(self) -> None:
        table = [
            row("RX1", "490.000", "NONE"),
            row("RX2", "", "", "310.000", "warn:TX_POWER"),
            row("LOST", "-200.000", "TOO_EARLY"),  # RX2 was possible 1 s later
            row("LOST", "-1200.000", "TOO_EARLY"),  # it was not
            row("LOST", "3.000", "TOO_LATE"),  # the sign of the margin is wrong
            row("NO_ORDER"),
            row("RX1", "490.000", "NO_TX_ACK"),
            row("RX2", "", "", "310.000", "NONE", complete="0"),  # open at the end: does not count
        ]
        self.assertEqual(experiment.count(experiment.closed_uplinks(table)), {"uplinks": 7, "RX1": 2, "RX2": 1, "LOST": 3, "NO_ORDER": 1, "lost_rx2_possible": 2, "orders": 5, "sign_right": 4})

    def test_the_wait_comes_from_the_two_clocks(self) -> None:
        table = [row("RX1") | {"time_s": time, "tmst": tmst} for time, tmst in (("10.004000", "5000000"), ("11.000500", "6000000"), ("12.100500", "7000000"))]
        self.assertEqual([line["wait_us"] for line in experiment.add_waits(table)], [3500, 0, 100000])
        self.assertEqual(experiment.add_waits([]), [])

    def test_the_counter_of_the_gateway_returns_to_zero(self) -> None:
        """tmst has 32 bits: it returns to 0 after 71.6 minutes, and a real gateway can start at any value."""
        table = [row("RX1") | {"time_s": time, "tmst": tmst} for time, tmst in (("10.000000", str(2**32 - 1000)), ("10.004000", "1000"), ("9.999500", str(2**32 - 1500)))]
        self.assertEqual([line["wait_us"] for line in experiment.add_waits(table)], [0, 2000, 0])

    def test_the_edge_is_on_the_scale_margin_minus_wait(self) -> None:
        # The order with a margin of 47 ms is refused, because its uplink waited 42 ms in the gateway.
        table = [row("LOST", "47.000", "TOO_LATE", wait_ms=42), row("LOST", "9.000", "TOO_LATE", wait_ms=5), row("RX1", "7.500", "NONE", wait_ms=1), row("RX1", "30.000", "NONE")]
        found = experiment.times(experiment.closed_uplinks(table))
        self.assertEqual((found["largest_refused_margin_ms"], found["largest_refused_ms"], found["smallest_accepted_ms"], found["wait_max_ms"]),
                         ("47.000", "5.000", "6.500", "42.000"))  # fmt: skip

    def test_a_refused_order_for_both_windows_had_no_more_time(self) -> None:
        self.assertFalse(experiment.rx2_was_possible(row("LOST", "-200.000", "TOO_EARLY", "-10.000", "TOO_EARLY")))

    def test_problems(self) -> None:
        run = {"delay_ms": 350, "minutes": 1}
        table = [row("LOST", "-200.000", "TOO_EARLY")] * 15
        self.assertEqual(experiment.problems(run, 0, table, SUMMARY, LAST), [])
        for change, text in (
            ((run, 1, table, SUMMARY, LAST), "exit code"),
            ((run, 0, table, SUMMARY, LAST.replace("0 dropped", "3 dropped")), "last line"),
            ((run, 0, table, SUMMARY, LAST.replace("0 malformed;", "1 malformed;", 1)), "last line"),
            ((run, 0, table, "", LAST), "no round trip"),
            ((run | {"delay_ms": 0}, 0, table, SUMMARY, LAST), "round trip"),
            ((run | {"delay_ms": 351}, 0, table, SUMMARY, LAST), "round trip"),
            ((run, 0, table[:3], SUMMARY, LAST), "only 3 uplinks"),
            ((run, 0, table[:9] + [row("RX1", wait_ms=5)] * 9, SUMMARY, LAST), "clocks"),
        ):
            found = experiment.problems(*change)
            self.assertEqual(len(found), 1, found)
            self.assertIn(text, found[0])

    def test_plan(self) -> None:
        runs = experiment.plan("e18")
        self.assertEqual(len(runs), 12)
        self.assertEqual(len({run["run"] for run in runs}), 12)
        self.assertEqual(runs, experiment.plan("e18"))
        for repetition in (1, 2, 3):
            self.assertEqual({run["delay_ms"] for run in runs if run["repetition"] == repetition}, {0, 250, 350, 600})

    def test_each_attempt_has_its_own_gateway(self) -> None:
        """Also if the experiment starts directly after the trial: the server keeps the round trips for 3 minutes."""
        numbers = [first + tries for name, first in experiment.FIRST_NUMBERS.items() for tries in range(len(experiment.plan(name)) * experiment.MAX_TRIES)]
        self.assertEqual(len(set(numbers)), len(numbers))
        self.assertTrue(1 <= min(numbers) and max(numbers) <= 126)

    def test_points(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = pathlib.Path(name)
            (folder / "runs").mkdir()
            near = [row("RX1", "12.000", "NONE"), row("LOST", "8.000", "TOO_LATE")]  # one sign of two is right
            for delay, lines in ((0, [row("RX1", "490.000", "NONE")]), (250, near), (350, [row("LOST", "-200.000", "TOO_EARLY")]), (600, [row("NO_ORDER")])):
                for repetition in (1, 2):
                    experiment.write_csv(folder / f"runs/d{delay:03}-r{repetition}.tool.csv", lines * 5)
            points = experiment.points(folder)
        self.assertEqual([(p["delay_ms"], p["runs"], p["uplinks"]) for p in points], [(0, 2, 10), (250, 2, 20), (350, 2, 10), (600, 2, 10)])
        self.assertEqual([(p["RX1_pct"], p["LOST_pct"], p["NO_ORDER_pct"], p["lost_rx2_possible_pct"]) for p in points],
                         [("100.0", "0.0", "0.0", "0.0"), ("50.0", "50.0", "0.0", "50.0"), ("0.0", "100.0", "0.0", "100.0"), ("0.0", "0.0", "100.0", "0.0")])  # fmt: skip
        self.assertEqual([(p["orders"], p["sign_right"], p["largest_refused_ms"], p["smallest_accepted_ms"]) for p in points],
                         [(10, 10, "", "490.000"), (20, 10, "8.000", "12.000"), (10, 10, "-200.000", ""), (0, 0, "", "")])  # fmt: skip


if __name__ == "__main__":
    unittest.main()
