#!/usr/bin/env python3
"""test_stops.py - after a stop or an error, bench/run.sh leaves no program and no delay behind. Without the bench.

run.sh works in a copy of its folder, and the path of this folder has characters with a meaning in a regular expression. A
false sudo writes the calls of the network and starts the programs here. test_bench.py starts these tests too.
Usage: test_stops.py (from the root of the repository)
"""

import os
import pathlib
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
PYTHON = "bench/.venv/bin/python"

SUDO = """#!/bin/bash
shift # netns.sh
echo "$*" >>"${FAKE}/calls"
[[ $1 != exec ]] || exec "${@:2}"
"""
# A program that never ends alone. It writes its number to the file NAME.pid.
ENDLESS = """import os, pathlib, sys, time
print("small_dns: ready", flush=True)
path = pathlib.Path(os.environ["FAKE"], pathlib.Path(__file__).stem)
path.with_suffix(".new").write_text(str(os.getpid()))
path.with_suffix(".new").rename(path.with_suffix(".pid"))
time.sleep(60)
"""
# The client of the events: the first line shows that it is ready.
BENCH = """#!/bin/bash
echo $$ >"${FAKE}/events.pid"
echo ready >"$2"
exec sleep 60
"""


def is_running(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class Stops(unittest.TestCase):
    def setUp(self):
        self.root = pathlib.Path(self.enterContext(tempfile.TemporaryDirectory())) / "c++ (1) [a]"
        for folder in ("bin", "build", "bench/.venv/bin"):
            (self.root / folder).mkdir(parents=True)
        script = (ROOT / "bench/run.sh").read_text(encoding="utf-8")
        # With the real copy of netns.sh, the test would change the real network.
        self.assertGreaterEqual(script.count("/usr/local/sbin/dls-netns"), 2)
        self.assertTrue(script.endswith('\nmain "$@"\n'))
        self.functions = script.replace("/usr/local/sbin/dls-netns", "/nothing/here").removesuffix('main "$@"\n')
        self.write("bin/sudo", SUDO)
        self.write("bench/bench.sh", BENCH)
        for name in ("small_dns.py", "refsim.py"):
            self.write(f"bench/{name}", ENDLESS)
        os.symlink(sys.executable, self.root / PYTHON)
        self.environment = {"PATH": f"{self.root}/bin:/usr/bin:/bin", "FAKE": str(self.root), "GIT_CONFIG_GLOBAL": "/dev/null"}
        for command in (("init", "--quiet"), ("-c", "user.name=a", "-c", "user.email=a@b", "commit", "--quiet", "--allow-empty", "-m", "a")):
            subprocess.run(["git", *command], check=True, cwd=self.root, env=self.environment)
        self.addCleanup(self.kill_all)

    def kill_all(self):
        """Also after a test that fails."""
        for path in self.root.glob("*.pid"):
            if is_running(int(path.read_text(encoding="ascii"))):
                os.kill(int(path.read_text(encoding="ascii")), signal.SIGKILL)

    def write(self, name, text):
        (self.root / name).write_text(text, encoding="utf-8")
        (self.root / name).chmod(0o755)

    def start(self, commands):
        """run.sh with these commands in the place of its last line."""
        self.write("bench/run.sh", self.functions + commands)
        with (self.root / "output").open("w", encoding="utf-8") as output:
            process = subprocess.Popen(["bash", "bench/run.sh"], stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT, cwd=self.root, env=self.environment)  # fmt: skip
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def output(self):
        return (self.root / "output").read_text(encoding="utf-8")

    def wait_for(self, condition):
        end = time.monotonic() + 10
        while not condition() and time.monotonic() < end:
            time.sleep(0.02)
        self.assertTrue(condition(), self.output())

    def pid(self, name):
        self.wait_for((self.root / f"{name}.pid").exists)
        return int((self.root / f"{name}.pid").read_text(encoding="ascii"))

    def last_call(self):
        return (self.root / "calls").read_text(encoding="utf-8").splitlines()[-1]

    def test_special_characters_in_the_path(self):
        """The path is not a regular expression. Before, the script waited for a program that it did not stop."""
        process = self.start("start_dns dns.log\nstop_dns\necho after\n")
        self.assertEqual(process.wait(15), 0, self.output())
        self.assertIn("after", self.output())
        self.assertFalse(is_running(self.pid("small_dns")))

    def test_program_that_is_not_started_yet(self):
        """sudo needs some time before it starts the program. A stop at this moment must also work."""
        process = self.start(f'(sleep 1; exec "${{PWD}}/{PYTHON}" "${{PWD}}/bench/small_dns.py" a) &\n'
                             f'stop_program $! "${{PWD}}/{PYTHON} ${{PWD}}/bench/small_dns.py a"\necho after\n')  # fmt: skip
        self.assertEqual(process.wait(15), 0, self.output())
        self.assertIn("after", self.output())
        self.assertNotIn("warning", self.output())

    def test_program_that_does_not_stop(self):
        """A warning, and the script goes on."""
        process = self.start('sleep 60 &\necho $! >"${FAKE}/sleep.pid"\nstop_program $! "another program"\necho after\n')
        self.assertEqual(process.wait(15), 0, self.output())
        self.assertRegex(self.output(), r"warning: .*another program(.|\n)*after")

    def test_gateway_after_sigterm(self):
        """campaign.py sends SIGTERM only to run.sh. The simulated gateway must not go on alone."""
        process = self.start('trap leave_network EXIT\n"${NETNS[@]}" exec "${PWD}/${PYTHON}" "${PWD}/bench/refsim.py" --count 9\n')
        gateway = self.pid("refsim")
        process.send_signal(signal.SIGTERM)
        self.assertNotEqual(process.wait(15), 0)
        self.wait_for(lambda: not is_running(gateway))
        self.assertEqual(self.last_call(), "set --delay 0 --loss 0")

    def test_smoke_after_an_error(self):
        """The second part has 380 ms, and this delay must not stay."""
        self.write("bench/refsim.py", "import os, pathlib, sys\ncalls = pathlib.Path(os.environ['FAKE'], 'calls').read_text()\n"
                                      "sys.exit('set --delay 380' in calls)\n")  # fmt: skip
        process = self.start("main smoke\n")
        self.assertEqual(process.wait(15), 1, self.output())
        self.assertIn("set --delay 380", (self.root / "calls").read_text(encoding="utf-8"))
        self.assertEqual(self.last_call(), "set --delay 0 --loss 0")

    def test_first_client_of_refused(self):
        """Each run has its own client of the events. After an error in a run, the one of the scenario stops too."""
        process = self.start('require_build() { :; }\nvalidate_run() { EVENTS_PID=""; die "the run failed"; }\nmkdir a\nscenario_refused a\n')
        self.assertEqual(process.wait(15), 1, self.output())
        self.assertIn("the run failed", self.output())
        client = self.pid("events")
        self.wait_for(lambda: not is_running(client))


if __name__ == "__main__":
    unittest.main()
