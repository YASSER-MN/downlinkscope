#!/usr/bin/env python3
"""test_diagnose_cases.py - tests of 'run.sh diagnose', the four real cases of the diagnosis, without the bench.

run.sh works in a copy of its folder. A false sudo writes the calls of the network and starts the programs here and not in
the network of the gateway. A false diagnose.py gives the answers. test_bench.py starts these tests too.
Usage: test_diagnose_cases.py (from the root of the repository)
"""

import csv
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = "bench/.venv/bin/python"

SUDO = """#!/bin/bash
shift # netns.sh
echo "$*" >>"${FAKE}/calls"
[[ $1 != exec ]] || exec "${@:2}"
"""
# The output and the exit code of a call are in answers.json. Its name: the last delay of the network, then the arguments.
DIAGNOSE = """import json, os, pathlib, re, sys
root = pathlib.Path(os.environ["FAKE"])
delay = re.findall(r"^set --delay ([0-9]+)", (root / "calls").read_text(), re.MULTILINE)[-1]
output, code = json.loads((root / "answers.json").read_text())[" ".join([delay, *sys.argv[1:]])]
print(output)
sys.exit(code)
"""
DNS = """import sys, time
print("small_dns: ready", flush=True)
time.sleep(30)
"""
GOOD = {
    "0 10.10.2.2": ("All is good: the answers of the server can arrive in time for RX1.", 0),
    "380 10.10.2.2": ("The answers of the server can arrive in time only for RX2.", 0),
    "0 10.10.2.2 --port 1701": ("The computer answers, but nothing listens on UDP port 1701.", 5),
    "0 nothere.example --dns 10.10.1.2:5353": ("The name does not exist (NXDOMAIN).", 3),
}
NAMES = ["1-good", "2-only-rx2", "3-closed-port", "4-unknown-name"]


class DiagnoseCases(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory()))
        for folder in ("bin", "bench/.venv/bin"):
            (self.root / folder).mkdir(parents=True)
        script = (ROOT / "bench/run.sh").read_text(encoding="utf-8")
        # With the real copy of netns.sh, the test would change the real network.
        self.assertGreaterEqual(script.count("/usr/local/sbin/dls-netns"), 2)
        self.write("bench/run.sh", script.replace("/usr/local/sbin/dls-netns", f"{self.root}/none"))
        shutil.copy(ROOT / "bench/data_sums.py", self.root / "bench")
        self.write("bin/sudo", SUDO)
        (self.root / "bin/sudo").chmod(0o755)
        self.write("bench/small_dns.py", DNS)
        self.write("bench/diagnose.py", DIAGNOSE)
        os.symlink(sys.executable, self.root / PYTHON)
        self.answers = dict(GOOD)
        self.command("git", "init", "--quiet")
        self.command("git", "-c", "user.name=a", "-c", "user.email=a@b", "commit", "--quiet", "--allow-empty", "-m", "a")

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")

    def command(self, *command, code=0):
        environment = {"PATH": f"{self.root}/bin:/usr/bin:/bin", "FAKE": str(self.root), "GIT_CONFIG_GLOBAL": "/dev/null"}
        result = subprocess.run(command, check=False, capture_output=True, text=True, cwd=self.root, env=environment, timeout=20)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def scenario(self, code=0):
        """The output, and the folder of the results."""
        self.write("answers.json", json.dumps(self.answers))
        self.write("calls", "")
        output = self.command("bash", "bench/run.sh", "diagnose", code=code)
        (folder,) = (self.root / "results").glob("*-diagnose")
        return output, folder

    def test_four_cases(self):
        output, folder = self.scenario()
        self.assertIn("diagnose: 4 cases, the expected conclusion and exit code in each one: PASS", output)
        with (folder / "cases.csv").open(encoding="ascii", newline="") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual([row["case"] for row in rows], NAMES)
        self.assertEqual([(row["delay_ms"], row["expected_code"], row["exit_code"]) for row in rows],
                         [("0", "0", "0"), ("380", "0", "0"), ("0", "5", "5"), ("0", "3", "3")])  # fmt: skip
        self.assertEqual([row["arguments"] for row in rows], [name.partition(" ")[2] for name in GOOD])
        for name, (text, _) in zip(NAMES, GOOD.values(), strict=True):
            self.assertEqual((folder / f"{name}.txt").read_text(encoding="utf-8"), text + "\n")
        self.assertEqual(set(json.loads((folder / "environment.json").read_text(encoding="utf-8"))),
                         {"commit", "date", "kernel", "load_average"})  # fmt: skip

    def test_network(self):
        """The delay of each case before its program, the DNS server only for the last one, and 0 ms at the end."""
        self.scenario()
        calls = (self.root / "calls").read_text(encoding="utf-8").replace(f"{self.root}/", "").splitlines()
        program = f"exec {PYTHON} bench/diagnose.py"
        self.assertEqual(calls, [
            "set --delay 0 --loss 0", f"{program} 10.10.2.2", "set --delay 380 --loss 0", f"{program} 10.10.2.2",
            "set --delay 0 --loss 0", f"{program} 10.10.2.2 --port 1701",
            f"exec {PYTHON} bench/small_dns.py 10.10.1.2:5353 chirpstack.bench=10.10.2.2",
            "set --delay 0 --loss 0", f"{program} nothere.example --dns 10.10.1.2:5353", "set --delay 0 --loss 0",
        ])  # fmt: skip

    def test_wrong_exit_code(self):
        """All the cases are measured, then the scenario fails. Each case can do it."""
        for name, (text, code) in GOOD.items():
            with self.subTest(name=name):
                self.answers = dict(GOOD) | {name: (text, code + 1)}
                shutil.rmtree(self.root / "results", ignore_errors=True)
                output, folder = self.scenario(code=1)
                self.assertNotIn("PASS", output)
                self.assertEqual(len((folder / "cases.csv").read_text(encoding="ascii").splitlines()), 5)
                self.assertTrue((self.root / "calls").read_text(encoding="utf-8").endswith("\nset --delay 0 --loss 0\n"))

    def test_wrong_conclusion(self):
        """At 380 ms the exit code is 0 for RX1 too, so the text decides."""
        self.answers["380 10.10.2.2"] = GOOD["0 10.10.2.2"]
        self.assertIn("2-only-rx2", self.scenario(code=1)[0])

    def test_dns_server_that_does_not_start(self):
        self.write("bench/small_dns.py", "raise SystemExit('address in use')\n")
        output, _ = self.scenario(code=1)
        self.assertIn("address in use", output)
        self.assertNotIn("nothere.example", (self.root / "calls").read_text(encoding="utf-8"))

    def test_store(self):
        _, folder = self.scenario()
        (self.root / "data").mkdir()
        self.command("bash", "bench/run.sh", "store", str(folder.relative_to(self.root)))
        names = {path.name for path in (self.root / "data/diagnose").iterdir()}
        self.assertEqual(names, {"cases.csv", "environment.json", *(f"{name}.txt" for name in NAMES)})
        self.assertIn("  data/diagnose/cases.csv", (self.root / "data/SHA256SUMS").read_text(encoding="ascii"))


class DnsProgram(unittest.TestCase):
    """The real small_dns.py as a program, and the real diagnose.py: the fourth case on 127.0.0.1."""

    def test_unknown_name(self):
        command = [sys.executable, "-B", ROOT / "bench/small_dns.py", "127.0.0.1:0", "chirpstack.bench=127.0.0.1"]
        with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as server:
            try:
                first = server.stdout.readline()
                self.assertRegex(first, r"^small_dns: 127\.0\.0\.1:[1-9]\d*, 1 names\n$")
                dns = first.split()[1].rstrip(",")
                command = [sys.executable, "-B", ROOT / "bench/diagnose.py", "nothere.example", "--dns", dns]
                result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=20)
            finally:
                server.terminate()
        self.assertEqual(result.returncode, 3, result.stdout + result.stderr)
        self.assertIn("does not exist (NXDOMAIN)", result.stdout)


if __name__ == "__main__":
    unittest.main()
